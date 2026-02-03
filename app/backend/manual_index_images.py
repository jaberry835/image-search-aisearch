"""
Manual Image Indexing Pipeline

This script manually:
1. Reads images from blob storage
2. Calls Computer Vision API to get captions/tags
3. Calls Azure OpenAI to generate text embeddings
4. Uploads documents directly to the search index

This approach is more portable than using AI Search skills and works
with any Computer Vision / Azure OpenAI deployment.
"""

import subprocess
import json
import os
import sys
import logging
import argparse
import base64
import time
from io import BytesIO
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

from dotenv import load_dotenv
from azure.identity import AzureDeveloperCliCredential
from azure.storage.blob import BlobServiceClient
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    AzureOpenAIVectorizer,
    AzureOpenAIVectorizerParameters,
    SearchField,
    SearchFieldDataType,
    HnswAlgorithmConfiguration,
    VectorSearch,
    VectorSearchProfile,
    SearchIndex,
    SearchableField,
    SimpleField,
    LexicalAnalyzerName,
)
from azure.core.credentials import AzureKeyCredential

import urllib.request
import urllib.error

logger = logging.getLogger(__name__)

# Constants
SAMPLE_CONTAINER_NAME = "image-embedding-sample-data"


def load_azd_env():
    """Load environment variables from azd env file."""
    result = subprocess.run(
        "azd env list -o json", shell=True, capture_output=True, text=True
    )
    if result.returncode != 0:
        raise Exception("Error loading azd env")
    env_json = json.loads(result.stdout)
    env_file_path = None
    for entry in env_json:
        if entry["IsDefault"]:
            env_file_path = entry["DotEnvPath"]
    if not env_file_path:
        raise Exception("No default azd env file found")
    load_dotenv(env_file_path, override=True)


def analyze_image_with_vision(
    image_data: bytes,
    vision_endpoint: str,
    credential
) -> dict:
    """
    Call Computer Vision API to analyze an image and get description/tags.
    
    Returns dict with 'caption' and 'tags' keys.
    """
    endpoint = vision_endpoint.rstrip('/')
    api_url = f"{endpoint}/computervision/imageanalysis:analyze?api-version=2024-02-01&features=caption,tags"
    
    # Get auth token
    token = credential.get_token("https://cognitiveservices.azure.com/.default")
    
    headers = {
        'Content-Type': 'application/octet-stream',
        'Authorization': f'Bearer {token.token}'
    }
    
    req = urllib.request.Request(api_url, data=image_data, headers=headers, method='POST')
    
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            result = json.loads(response.read().decode('utf-8'))
            
            caption = ""
            tags = []
            
            if 'captionResult' in result:
                caption = result['captionResult'].get('text', '')
            
            if 'tagsResult' in result and 'values' in result['tagsResult']:
                tags = [tag['name'] for tag in result['tagsResult']['values'] if tag.get('confidence', 0) > 0.5]
            
            return {
                'caption': caption,
                'tags': tags,
                'raw': result
            }
            
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8') if e.fp else ''
        logger.error(f"Vision API error {e.code}: {error_body}")
        raise
    except Exception as e:
        logger.error(f"Vision API error: {e}")
        raise


def generate_embedding(
    text: str,
    aoai_endpoint: str,
    deployment_name: str,
    credential
) -> list:
    """
    Call Azure OpenAI to generate text embedding.
    
    Returns list of floats (the embedding vector).
    """
    endpoint = aoai_endpoint.rstrip('/')
    api_url = f"{endpoint}/openai/deployments/{deployment_name}/embeddings?api-version=2024-02-01"
    
    # Get auth token
    token = credential.get_token("https://cognitiveservices.azure.com/.default")
    
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token.token}'
    }
    
    body = json.dumps({
        "input": text,
    }).encode('utf-8')
    
    req = urllib.request.Request(api_url, data=body, headers=headers, method='POST')
    
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            result = json.loads(response.read().decode('utf-8'))
            return result['data'][0]['embedding']
            
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8') if e.fp else ''
        logger.error(f"OpenAI API error {e.code}: {error_body}")
        raise
    except Exception as e:
        logger.error(f"OpenAI API error: {e}")
        raise


def create_description(caption: str, tags: list) -> str:
    """Combine caption and tags into a searchable description."""
    description = caption
    if tags:
        description += " Tags: " + ", ".join(tags)
    return description


def create_search_index(
    search_index_client: SearchIndexClient,
    index_name: str,
    aoai_endpoint: str,
    aoai_deployment: str,
    embedding_dimensions: int
):
    """Create the search index with vector search configuration."""
    
    fields = [
        SearchableField(
            name="id",
            type=SearchFieldDataType.String,
            key=True,
            filterable=True,
            analyzer_name=LexicalAnalyzerName.KEYWORD,
        ),
        # Text description from image analysis (caption + tags)
        SearchableField(
            name="description",
            type=SearchFieldDataType.String,
            searchable=True,
            filterable=False,
        ),
        # Original caption
        SimpleField(
            name="caption",
            type=SearchFieldDataType.String,
            filterable=False,
        ),
        # Vector embedding of the description
        SearchField(
            name="embedding",
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            stored=False,
            vector_search_dimensions=embedding_dimensions,
            vector_search_profile_name="images_search_profile",
        ),
        # Path to the blob
        SimpleField(
            name="metadata_storage_path",
            type=SearchFieldDataType.String,
            filterable=True,
        ),
        # Blob name for easier reference
        SimpleField(
            name="blob_name",
            type=SearchFieldDataType.String,
            filterable=True,
        ),
    ]

    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="images_hnsw_config")],
        profiles=[
            VectorSearchProfile(
                name="images_search_profile",
                algorithm_configuration_name="images_hnsw_config",
                vectorizer_name="text-embedding-vectorizer",
            )
        ],
        vectorizers=[
            AzureOpenAIVectorizer(
                vectorizer_name="text-embedding-vectorizer",
                parameters=AzureOpenAIVectorizerParameters(
                    resource_url=aoai_endpoint,
                    deployment_name=aoai_deployment,
                    model_name=aoai_deployment,
                ),
            )
        ],
    )

    index = SearchIndex(
        name=index_name, fields=fields, vector_search=vector_search
    )
    search_index_client.create_or_update_index(index)
    print(f"Created/updated index: {index_name}")


def process_single_image(
    blob_name: str,
    blob_url: str,
    image_data: bytes,
    vision_endpoint: str,
    aoai_endpoint: str,
    aoai_deployment: str,
    credential
) -> dict:
    """Process a single image: analyze with Vision, embed with OpenAI."""
    
    # Step 1: Analyze image with Computer Vision
    analysis = analyze_image_with_vision(image_data, vision_endpoint, credential)
    
    # Step 2: Create description from caption + tags
    description = create_description(analysis['caption'], analysis['tags'])
    
    # Step 3: Generate embedding from description
    embedding = generate_embedding(description, aoai_endpoint, aoai_deployment, credential)
    
    # Create document for search index
    doc_id = base64.urlsafe_b64encode(blob_name.encode()).decode().rstrip('=')
    
    return {
        'id': doc_id,
        'description': description,
        'caption': analysis['caption'],
        'embedding': embedding,
        'metadata_storage_path': blob_url,
        'blob_name': blob_name,
    }


def main():
    parser = argparse.ArgumentParser(description="Manual image indexing pipeline")
    parser.add_argument(
        "--index-suffix",
        default="-twostage",
        help="Suffix to add to index name (default: -twostage)"
    )
    parser.add_argument(
        "--max-images",
        type=int,
        default=None,
        help="Maximum number of images to process (for testing)"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of parallel workers (default: 4)"
    )
    args = parser.parse_args()
    
    print(f"\n{'='*60}")
    print("Manual Image Indexing Pipeline")
    print(f"{'='*60}\n")
    
    # Load environment
    load_azd_env()
    credential = AzureDeveloperCliCredential(tenant_id=os.environ["AZURE_TENANT_ID"])
    
    # Get configuration
    search_service_name = os.environ["AZURE_SEARCH_SERVICE"]
    base_index_name = os.environ["AZURE_SEARCH_INDEX"]
    vision_endpoint = os.environ["AZURE_COMPUTERVISION_ACCOUNT_URL"]
    storage_url = os.environ["AZURE_STORAGE_ACCOUNT_BLOB_URL"]
    
    aoai_endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
    aoai_deployment = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-ada-002")
    aoai_dimensions = int(os.environ.get("AZURE_OPENAI_EMBEDDING_DIMENSIONS", "1536"))
    
    if not aoai_endpoint:
        print("ERROR: AZURE_OPENAI_ENDPOINT is required")
        print("Set it with: azd env set AZURE_OPENAI_ENDPOINT <your-endpoint>")
        sys.exit(1)
    
    index_name = base_index_name + args.index_suffix
    search_url = f"https://{search_service_name}.search.windows.net"
    
    print(f"Search Service: {search_service_name}")
    print(f"Index Name: {index_name}")
    print(f"Vision Endpoint: {vision_endpoint}")
    print(f"OpenAI Endpoint: {aoai_endpoint}")
    print(f"Storage URL: {storage_url}")
    print()
    
    # Create search clients
    search_index_client = SearchIndexClient(endpoint=search_url, credential=credential)
    
    # Step 1: Create/update the search index
    print("Creating search index...")
    create_search_index(
        search_index_client, index_name, aoai_endpoint, aoai_deployment, aoai_dimensions
    )
    
    # Create search client for uploading documents
    search_client = SearchClient(endpoint=search_url, index_name=index_name, credential=credential)
    
    # Step 2: List blobs in the container
    print(f"\nListing images in container '{SAMPLE_CONTAINER_NAME}'...")
    blob_service_client = BlobServiceClient(account_url=storage_url, credential=credential)
    container_client = blob_service_client.get_container_client(SAMPLE_CONTAINER_NAME)
    
    blobs = list(container_client.list_blobs())
    total_blobs = len(blobs)
    
    if args.max_images:
        blobs = blobs[:args.max_images]
    
    print(f"Found {total_blobs} images, processing {len(blobs)}...\n")
    
    # Step 3: Process each image
    documents = []
    errors = []
    
    for i, blob in enumerate(blobs):
        blob_name = blob.name
        blob_url = f"{storage_url}/{SAMPLE_CONTAINER_NAME}/{blob_name}"
        
        print(f"[{i+1}/{len(blobs)}] Processing: {blob_name}...", end=" ", flush=True)
        
        try:
            # Download blob
            blob_client = container_client.get_blob_client(blob_name)
            image_data = blob_client.download_blob().readall()
            
            # Process image
            doc = process_single_image(
                blob_name, blob_url, image_data,
                vision_endpoint, aoai_endpoint, aoai_deployment,
                credential
            )
            documents.append(doc)
            print(f"✓ Caption: {doc['caption'][:50]}...")
            
            # Upload in batches of 100
            if len(documents) >= 100:
                print(f"  Uploading batch of {len(documents)} documents...")
                search_client.upload_documents(documents)
                documents = []
            
            # Small delay to avoid rate limiting
            time.sleep(0.1)
            
        except Exception as e:
            print(f"✗ Error: {e}")
            errors.append({'blob': blob_name, 'error': str(e)})
    
    # Upload remaining documents
    if documents:
        print(f"\nUploading final batch of {len(documents)} documents...")
        search_client.upload_documents(documents)
    
    # Summary
    print(f"\n{'='*60}")
    print("Summary")
    print(f"{'='*60}")
    print(f"Total images: {len(blobs)}")
    print(f"Successfully processed: {len(blobs) - len(errors)}")
    print(f"Errors: {len(errors)}")
    
    if errors:
        print("\nErrors:")
        for err in errors[:10]:  # Show first 10 errors
            print(f"  - {err['blob']}: {err['error']}")
        if len(errors) > 10:
            print(f"  ... and {len(errors) - 10} more")
    
    print(f"\nIndex '{index_name}' is ready for searching!")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
