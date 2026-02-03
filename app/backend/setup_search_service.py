import subprocess
import json
from dotenv import load_dotenv
import os
import logging
import argparse

from azure.identity import AzureDeveloperCliCredential
from azure.mgmt.storage import StorageManagementClient
from azure.storage.blob import BlobServiceClient
from azure.search.documents.indexes import SearchIndexClient, SearchIndexerClient
from azure.search.documents.indexes.models import (
    AIServicesVisionVectorizer,
    AIServicesVisionParameters,
    AzureOpenAIVectorizer,
    AzureOpenAIVectorizerParameters,
    SearchField,
    AIServicesAccountIdentity,
    SearchFieldDataType,
    HnswAlgorithmConfiguration,
    VectorSearch,
    VectorSearchProfile,
    SearchIndex,
    SearchIndexerDataSourceConnection,
    SearchIndexerDataContainer,
    SearchIndexer,
    VisionVectorizeSkill,
    ImageAnalysisSkill,
    AzureOpenAIEmbeddingSkill,
    MergeSkill,
    InputFieldMappingEntry,
    OutputFieldMappingEntry,
    SearchableField,
    SimpleField,
    LexicalAnalyzerName,
    SearchIndexerIndexProjection,
    SearchIndexerIndexProjectionSelector,
    SearchIndexerIndexProjectionsParameters,
    IndexProjectionMode,
    IndexingParameters,
    IndexingParametersConfiguration,
    BlobIndexerImageAction,
)

from azure.search.documents.indexes._generated.models import SearchIndexerSkillset

logger = logging.getLogger(__name__)

# Constants
sample_container_name = "image-embedding-sample-data"
sample_datasource_name = "image-embedding-datasource"

# Pipeline mode constants
PIPELINE_NATIVE = "native"  # Uses Florence multimodal embeddings (requires special regions)
PIPELINE_TWOSTAGE = "twostage"  # Uses Image Analysis + Text Embeddings (air-gap compatible)


def get_pipeline_names(mode: str) -> dict:
    """Get resource names based on pipeline mode."""
    suffix = "-native" if mode == PIPELINE_NATIVE else "-twostage"
    return {
        "indexer": f"image-embedding-indexer{suffix}",
        "skillset": f"image-embedding-skillset{suffix}",
        "index_suffix": suffix,
    }


def main():
    parser = argparse.ArgumentParser(description="Setup Azure AI Search for image search")
    parser.add_argument(
        "--mode",
        choices=[PIPELINE_NATIVE, PIPELINE_TWOSTAGE],
        default=os.environ.get("IMAGE_SEARCH_PIPELINE_MODE", PIPELINE_TWOSTAGE),
        help=f"Pipeline mode: '{PIPELINE_NATIVE}' uses Florence multimodal embeddings (limited regions), "
             f"'{PIPELINE_TWOSTAGE}' uses Image Analysis + Text Embeddings (air-gap compatible). "
             f"Default: {PIPELINE_TWOSTAGE}"
    )
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="Skip uploading sample data (useful for re-running setup)"
    )
    args = parser.parse_args()
    
    pipeline_mode = args.mode
    print(f"\n{'='*60}")
    print(f"Image Search Pipeline Setup - Mode: {pipeline_mode.upper()}")
    print(f"{'='*60}\n")
    
    load_azd_env()
    credential = AzureDeveloperCliCredential(tenant_id=os.environ["AZURE_TENANT_ID"])
    
    search_service_name = os.environ["AZURE_SEARCH_SERVICE"]
    base_index_name = os.environ["AZURE_SEARCH_INDEX"]
    vision_endpoint = os.environ["AZURE_COMPUTERVISION_ACCOUNT_URL"]
    
    # Get pipeline-specific names
    names = get_pipeline_names(pipeline_mode)
    search_index_name = base_index_name + names["index_suffix"]
    
    search_url = f"https://{search_service_name}.search.windows.net"
    search_index_client = SearchIndexClient(endpoint=search_url, credential=credential)
    search_indexer_client = SearchIndexerClient(endpoint=search_url, credential=credential)

    if not args.skip_upload:
        print("Uploading sample data...")
        upload_sample_data(credential)
    else:
        print("Skipping sample data upload...")

    print(f"Create or update index '{search_index_name}'...")
    if pipeline_mode == PIPELINE_NATIVE:
        create_index_native(search_index_client, search_index_name, vision_endpoint)
    else:
        create_index_twostage(search_index_client, search_index_name)

    print(f"Create or update data source '{sample_datasource_name}'...")
    create_or_update_datasource(search_indexer_client, credential)

    print(f"Create or update skillset '{names['skillset']}'...")
    if pipeline_mode == PIPELINE_NATIVE:
        create_skillset_native(search_indexer_client, names["skillset"], vision_endpoint, search_index_name)
    else:
        create_skillset_twostage(search_indexer_client, names["skillset"], vision_endpoint, search_index_name)

    print(f"Create or update indexer '{names['indexer']}'...")
    create_or_update_indexer(search_indexer_client, names["indexer"], names["skillset"], search_index_name)
    
    print(f"\n{'='*60}")
    print(f"Setup complete!")
    print(f"Index: {search_index_name}")
    print(f"Mode: {pipeline_mode}")
    print(f"{'='*60}\n")


def load_azd_env():
    """Get path to current azd env file and load file using python-dotenv"""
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
    logger.info(f"Loading azd env from {env_file_path}")
    load_dotenv(env_file_path, override=True)


def get_blob_connection_string(credential) -> str:
    subscription_id = os.environ["AZURE_SUBSCRIPTION_ID"]
    client = StorageManagementClient(
        credential=credential, subscription_id=subscription_id
    )
    resource_group = os.environ["AZURE_STORAGE_ACCOUNT_RESOURCE_GROUP"]
    storage_account_name = os.environ["AZURE_STORAGE_ACCOUNT"]
    storage_account_keys = client.storage_accounts.list_keys(
        resource_group, storage_account_name
    )
    return f"DefaultEndpointsProtocol=https;AccountName={storage_account_name};AccountKey={storage_account_keys.keys[0].value};EndpointSuffix=core.windows.net"


def upload_sample_data(credential):
    """Upload sample images to blob storage."""
    account_url = os.environ["AZURE_STORAGE_ACCOUNT_BLOB_URL"]
    blob_service_client = BlobServiceClient(
        account_url=account_url, credential=credential
    )
    container_client = blob_service_client.get_container_client(sample_container_name)
    if not container_client.exists():
        container_client.create_container()

    sample_data_directory_name = os.path.join("pictures", "nature")
    sample_data_directory = os.path.join(os.getcwd(), sample_data_directory_name)
    for filename in os.listdir(sample_data_directory):
        with open(os.path.join(sample_data_directory, filename), "rb") as f:
            blob_client = container_client.get_blob_client(filename)
            if not blob_client.exists():
                print(f"Uploading {filename}...")
                blob_client.upload_blob(data=f)


def create_or_update_datasource(search_indexer_client: SearchIndexerClient, credential):
    """Create or update the blob data source connection."""
    connection_string = get_blob_connection_string(credential)
    data_source = SearchIndexerDataSourceConnection(
        name=sample_datasource_name,
        type="azureblob",
        connection_string=connection_string,
        container=SearchIndexerDataContainer(name=sample_container_name),
    )
    search_indexer_client.create_or_update_data_source_connection(data_source)


def create_or_update_indexer(
    search_indexer_client: SearchIndexerClient,
    indexer_name: str,
    skillset_name: str,
    index_name: str
):
    """Create or update the indexer with image normalization enabled."""
    indexing_parameters = IndexingParameters(
        configuration=IndexingParametersConfiguration(
            image_action=BlobIndexerImageAction.GENERATE_NORMALIZED_IMAGES,
            query_timeout=None,
        )
    )
    indexer = SearchIndexer(
        name=indexer_name,
        description=f"Indexer for {index_name}",
        skillset_name=skillset_name,
        target_index_name=index_name,
        data_source_name=sample_datasource_name,
        parameters=indexing_parameters,
    )
    search_indexer_client.create_or_update_indexer(indexer)
    print(f"Running indexer '{indexer_name}'...")
    search_indexer_client.run_indexer(indexer_name)


# =============================================================================
# NATIVE PIPELINE (Florence Multimodal Embeddings)
# Requires: Supported region with multimodal embeddings API
# =============================================================================

def create_index_native(
    search_index_client: SearchIndexClient,
    search_index_name: str,
    vision_endpoint: str
):
    """Create index for native multimodal pipeline with Vision vectorizer."""
    fields = [
        SearchableField(
            name="id",
            type=SearchFieldDataType.String,
            key=True,
            filterable=True,
            analyzer_name=LexicalAnalyzerName.KEYWORD,
        ),
        SearchableField(
            name="document_id",
            type=SearchFieldDataType.String,
            key=False,
            filterable=True,
            analyzer_name=LexicalAnalyzerName.KEYWORD,
        ),
        SearchField(
            name="embedding",
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            stored=False,
            vector_search_dimensions=1024,  # Florence model dimension
            vector_search_profile_name="images_search_profile",
        ),
        SimpleField(
            name="metadata_storage_path",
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
                vectorizer_name="images-vision-vectorizer",
            )
        ],
        vectorizers=[
            AIServicesVisionVectorizer(
                vectorizer_name="images-vision-vectorizer",
                ai_services_vision_parameters=AIServicesVisionParameters(
                    resource_uri=vision_endpoint,
                    model_version="2023-04-15",
                ),
            )
        ],
    )

    index = SearchIndex(
        name=search_index_name, fields=fields, vector_search=vector_search
    )
    search_index_client.create_or_update_index(index)


def create_skillset_native(
    search_indexer_client: SearchIndexerClient,
    skillset_name: str,
    vision_endpoint: str,
    index_name: str
):
    """Create skillset using native VisionVectorizeSkill (Florence multimodal)."""
    vision_skill = VisionVectorizeSkill(
        name="visionvectorizer",
        context="/document/normalized_images/*",
        inputs=[
            InputFieldMappingEntry(name="image", source="/document/normalized_images/*")
        ],
        outputs=[OutputFieldMappingEntry(name="vector")],
        model_version="2023-04-15",
    )

    projection = SearchIndexerIndexProjection(
        selectors=[
            SearchIndexerIndexProjectionSelector(
                target_index_name=index_name,
                parent_key_field_name="document_id",
                source_context="/document/normalized_images/*",
                mappings=[
                    InputFieldMappingEntry(
                        name="embedding", source="/document/normalized_images/*/vector"
                    ),
                    InputFieldMappingEntry(
                        name="metadata_storage_path",
                        source="/document/metadata_storage_path",
                    ),
                ],
            )
        ],
        parameters=SearchIndexerIndexProjectionsParameters(
            projection_mode=IndexProjectionMode.SKIP_INDEXING_PARENT_DOCUMENTS
        ),
    )

    skillset = SearchIndexerSkillset(
        name=skillset_name,
        skills=[vision_skill],
        index_projection=projection,
        cognitive_services_account=AIServicesAccountIdentity(
            subdomain_url=vision_endpoint, description="AI Services Vision Vectorizer"
        ),
    )
    search_indexer_client.create_or_update_skillset(skillset)


# =============================================================================
# TWO-STAGE PIPELINE (Image Analysis + Text Embeddings)
# Air-gap compatible: Works with basic Computer Vision + Azure OpenAI
# =============================================================================

def create_index_twostage(
    search_index_client: SearchIndexClient,
    search_index_name: str
):
    """Create index for two-stage pipeline with text vectorizer.
    
    This index includes:
    - embedding: vector field for semantic search
    - description: searchable text field for hybrid search (caption + tags)
    - metadata_storage_path: for retrieving the original image
    """
    # Get Azure OpenAI settings
    aoai_endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
    aoai_embedding_deployment = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-ada-002")
    aoai_embedding_dimensions = int(os.environ.get("AZURE_OPENAI_EMBEDDING_DIMENSIONS", "1536"))
    
    if not aoai_endpoint:
        raise ValueError(
            "AZURE_OPENAI_ENDPOINT is required for two-stage pipeline. "
            "Set this environment variable or use 'azd env set AZURE_OPENAI_ENDPOINT <value>'"
        )
    
    fields = [
        SearchableField(
            name="id",
            type=SearchFieldDataType.String,
            key=True,
            filterable=True,
            analyzer_name=LexicalAnalyzerName.KEYWORD,
        ),
        SearchableField(
            name="document_id",
            type=SearchFieldDataType.String,
            key=False,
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
        # Vector embedding of the description
        SearchField(
            name="embedding",
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            stored=False,
            vector_search_dimensions=aoai_embedding_dimensions,
            vector_search_profile_name="images_search_profile",
        ),
        SimpleField(
            name="metadata_storage_path",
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
                    deployment_name=aoai_embedding_deployment,
                    model_name=aoai_embedding_deployment,
                ),
            )
        ],
    )

    index = SearchIndex(
        name=search_index_name, fields=fields, vector_search=vector_search
    )
    search_index_client.create_or_update_index(index)


def create_skillset_twostage(
    search_indexer_client: SearchIndexerClient,
    skillset_name: str,
    vision_endpoint: str,
    index_name: str
):
    """Create skillset using two-stage approach: Image Analysis → Text Embedding.
    
    Pipeline:
    1. ImageAnalysisSkill extracts caption and tags from each image
    2. MergeSkill combines caption + tags into a single description
    3. AzureOpenAIEmbeddingSkill creates vector from the description
    """
    # Get Azure OpenAI settings
    aoai_endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
    aoai_embedding_deployment = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-ada-002")
    aoai_embedding_dimensions = int(os.environ.get("AZURE_OPENAI_EMBEDDING_DIMENSIONS", "1536"))
    
    if not aoai_endpoint:
        raise ValueError("AZURE_OPENAI_ENDPOINT is required for two-stage pipeline")
    
    # Skill 1: Image Analysis - extract caption and tags
    image_analysis_skill = ImageAnalysisSkill(
        name="image-analysis",
        description="Extract caption and tags from images",
        context="/document/normalized_images/*",
        inputs=[
            InputFieldMappingEntry(name="image", source="/document/normalized_images/*")
        ],
        outputs=[
            # ImageAnalysisSkill outputs 'description' which contains 'tags' and 'captions' arrays
            OutputFieldMappingEntry(name="description", target_name="imageDescription"),
            OutputFieldMappingEntry(name="tags", target_name="imageTags"),
        ],
        visual_features=["Tags", "Description"],
    )
    
    # Skill 2: Merge caption text and tags into a single description
    # The description.captions[0].text contains the caption, tags[*].name contains tag names
    merge_skill = MergeSkill(
        name="merge-description",
        description="Combine caption and tags into description",
        context="/document/normalized_images/*",
        inputs=[
            InputFieldMappingEntry(name="text", source="/document/normalized_images/*/imageDescription/captions/*/text"),
            InputFieldMappingEntry(name="itemsToInsert", source="/document/normalized_images/*/imageTags/*/name"),
        ],
        outputs=[
            OutputFieldMappingEntry(name="mergedText", target_name="description")
        ],
        insert_pre_tag=" Tags: ",
        insert_post_tag="",
    )
    
    # Skill 3: Generate text embedding from the description
    embedding_skill = AzureOpenAIEmbeddingSkill(
        name="text-embedding",
        description="Generate embedding from image description",
        context="/document/normalized_images/*",
        inputs=[
            InputFieldMappingEntry(name="text", source="/document/normalized_images/*/description")
        ],
        outputs=[
            OutputFieldMappingEntry(name="embedding", target_name="vector")
        ],
        resource_url=aoai_endpoint,
        deployment_name=aoai_embedding_deployment,
        model_name=aoai_embedding_deployment,
        dimensions=aoai_embedding_dimensions,
    )
    
    # Projection to map skills output to index fields
    projection = SearchIndexerIndexProjection(
        selectors=[
            SearchIndexerIndexProjectionSelector(
                target_index_name=index_name,
                parent_key_field_name="document_id",
                source_context="/document/normalized_images/*",
                mappings=[
                    InputFieldMappingEntry(
                        name="description", source="/document/normalized_images/*/description"
                    ),
                    InputFieldMappingEntry(
                        name="embedding", source="/document/normalized_images/*/vector"
                    ),
                    InputFieldMappingEntry(
                        name="metadata_storage_path",
                        source="/document/metadata_storage_path",
                    ),
                ],
            )
        ],
        parameters=SearchIndexerIndexProjectionsParameters(
            projection_mode=IndexProjectionMode.SKIP_INDEXING_PARENT_DOCUMENTS
        ),
    )

    skillset = SearchIndexerSkillset(
        name=skillset_name,
        skills=[image_analysis_skill, merge_skill, embedding_skill],
        index_projection=projection,
        cognitive_services_account=AIServicesAccountIdentity(
            subdomain_url=vision_endpoint, description="AI Services for Image Analysis"
        ),
    )
    search_indexer_client.create_or_update_skillset(skillset)


if __name__ == "__main__":
    main()
