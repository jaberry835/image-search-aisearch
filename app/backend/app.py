import os
import logging
from pathlib import Path
import subprocess
import json

from azure.identity import AzureDeveloperCliCredential, ManagedIdentityCredential
from quart import (
    Blueprint,
    Quart,
    current_app,
    jsonify,
    request,
    send_from_directory,
)
import mimetypes
from azure.search.documents.aio import SearchClient
from azure.search.documents.models import VectorizedQuery
from azure.storage.blob.aio import BlobServiceClient
from openai import AsyncAzureOpenAI
from dotenv import load_dotenv
from urllib.parse import unquote, quote

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.DEBUG)

CONFIG_SEARCH_CLIENT = "search_client"
CONFIG_SEARCH_CLIENTS = "search_clients"  # Dict of index_name -> SearchClient
CONFIG_AVAILABLE_INDEXES = "available_indexes"
CONFIG_CURRENT_INDEX = "current_index"
CONFIG_OPENAI_CLIENT = "openai_client"
CONFIG_EMBEDDING_MODEL = "embedding_model"
CONFIG_BLOB_SERVICE_CLIENT = "blob_service_client"
CONFIG_STORAGE_CONTAINER = "storage_container"

bp = Blueprint("routes", __name__, static_folder="static")
# Fix Windows registry issue with mimetypes
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


@bp.route("/")
async def index():
    return await bp.send_static_file("index.html")


@bp.route("/favicon.ico")
async def favicon():
    return await bp.send_static_file("favicon.ico")


@bp.route("/assets/<path:path>")
async def assets(path):
    return await send_from_directory(
        Path(__file__).resolve().parent / "static" / "assets", path
    )


@bp.route("/images/<path:blob_path>")
async def proxy_image(blob_path):
    """Proxy images from Azure Blob Storage with authentication."""
    try:
        blob_service_client: BlobServiceClient = current_app.config[CONFIG_BLOB_SERVICE_CLIENT]
        container_name = current_app.config[CONFIG_STORAGE_CONTAINER]
        
        # URL decode the blob path
        decoded_path = unquote(blob_path)
        
        blob_client = blob_service_client.get_blob_client(container_name, decoded_path)
        
        # Download the blob
        download_stream = await blob_client.download_blob()
        blob_data = await download_stream.readall()
        
        # Determine content type from file extension
        content_type = "image/jpeg"
        if decoded_path.lower().endswith(".png"):
            content_type = "image/png"
        elif decoded_path.lower().endswith(".gif"):
            content_type = "image/gif"
        elif decoded_path.lower().endswith(".webp"):
            content_type = "image/webp"
        
        from quart import Response
        return Response(blob_data, content_type=content_type)
    except Exception as e:
        logger.error(f"Error proxying image {blob_path}: {e}")
        return jsonify({"error": str(e)}), 404


@bp.route("/search", methods=["POST"])
async def search():
    if not request.is_json:
        return jsonify({"error": "request must be json"}), 415
    request_json = await request.get_json()
    search_text = request_json.get("search", "*")
    size = request_json.get("size", 10)
    index_name = request_json.get("index")  # Optional: specify which index to use
    
    # Get the appropriate search client
    if index_name and index_name in current_app.config.get(CONFIG_SEARCH_CLIENTS, {}):
        search_client = current_app.config[CONFIG_SEARCH_CLIENTS][index_name]
    else:
        search_client: SearchClient = current_app.config[CONFIG_SEARCH_CLIENT]
        index_name = current_app.config.get(CONFIG_CURRENT_INDEX, "")
    
    # Generate embedding client-side using Azure OpenAI
    openai_client: AsyncAzureOpenAI = current_app.config[CONFIG_OPENAI_CLIENT]
    embedding_model = current_app.config[CONFIG_EMBEDDING_MODEL]
    
    try:
        embedding_response = await openai_client.embeddings.create(
            input=search_text,
            model=embedding_model
        )
        query_vector = embedding_response.data[0].embedding
    except Exception as e:
        logger.error(f"Error generating embedding: {e}")
        return jsonify({"error": f"Failed to generate embedding: {str(e)}"}), 500
    
    # Check if the index has a description field (two-stage or manual mode)
    select_fields = ["metadata_storage_path"]
    if "-twostage" in index_name or "-manual" in index_name:
        select_fields.append("description")
    
    results = await search_client.search(
        search_text=None,
        top=size,
        vector_queries=[
            VectorizedQuery(vector=query_vector, k_nearest_neighbors=size, fields="embedding")
        ],
        select=",".join(select_fields),
    )
    
    # Get storage info for URL conversion
    storage_account = os.environ.get("AZURE_STORAGE_ACCOUNT", "")
    container_name = current_app.config.get(CONFIG_STORAGE_CONTAINER, "")
    blob_url_prefix = f"https://{storage_account}.blob.core.windows.net/{container_name}/"
    
    response_results = []
    async for result in results:
        # Convert blob URL to proxy URL
        blob_url = result["metadata_storage_path"]
        if blob_url.startswith(blob_url_prefix):
            blob_path = blob_url[len(blob_url_prefix):]
            proxy_url = f"/images/{quote(blob_path, safe='/')}"
        else:
            # Fallback: try to extract blob name from URL
            proxy_url = blob_url
            
        item = {
            "score": result["@search.score"],
            "url": proxy_url
        }
        if "description" in result and result["description"]:
            item["description"] = result["description"]
        response_results.append(item)
    return jsonify(response_results)


@bp.route("/indexes", methods=["GET"])
async def list_indexes():
    """Return list of available search indexes."""
    indexes = current_app.config.get(CONFIG_AVAILABLE_INDEXES, [])
    current = current_app.config.get(CONFIG_CURRENT_INDEX, "")
    return jsonify({
        "indexes": indexes,
        "current": current
    })


@bp.route("/indexes/switch", methods=["POST"])
async def switch_index():
    """Switch the default search index."""
    if not request.is_json:
        return jsonify({"error": "request must be json"}), 415
    request_json = await request.get_json()
    index_name = request_json.get("index")
    
    if not index_name:
        return jsonify({"error": "index name required"}), 400
    
    if index_name not in current_app.config.get(CONFIG_SEARCH_CLIENTS, {}):
        return jsonify({"error": f"index '{index_name}' not found"}), 404
    
    current_app.config[CONFIG_CURRENT_INDEX] = index_name
    current_app.config[CONFIG_SEARCH_CLIENT] = current_app.config[CONFIG_SEARCH_CLIENTS][index_name]
    
    return jsonify({"success": True, "current": index_name})


@bp.before_app_serving
def setup_clients():
    AZURE_SEARCH_SERVICE = os.environ["AZURE_SEARCH_SERVICE"]
    AZURE_SEARCH_INDEX = os.environ["AZURE_SEARCH_INDEX"]
    
    # Azure OpenAI settings for client-side embedding
    AZURE_OPENAI_ENDPOINT = os.environ.get("AZURE_OPENAI_ENDPOINT")
    AZURE_OPENAI_EMBEDDING_DEPLOYMENT = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-3-small")
    
    if os.getenv("RUNNING_IN_PRODUCTION"):
        credential = ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])
    else:
        credential = AzureDeveloperCliCredential(
            tenant_id=os.environ["AZURE_TENANT_ID"]
        )
    
    # Set up Azure OpenAI client for generating embeddings
    from azure.identity import get_bearer_token_provider
    token_provider = get_bearer_token_provider(credential, "https://cognitiveservices.azure.com/.default")
    
    openai_client = AsyncAzureOpenAI(
        azure_endpoint=AZURE_OPENAI_ENDPOINT,
        azure_ad_token_provider=token_provider,
        api_version="2024-06-01"
    )
    current_app.config[CONFIG_OPENAI_CLIENT] = openai_client
    current_app.config[CONFIG_EMBEDDING_MODEL] = AZURE_OPENAI_EMBEDDING_DEPLOYMENT
    logger.info(f"Configured Azure OpenAI client: {AZURE_OPENAI_ENDPOINT}")
    
    # Set up Azure Blob Storage client for image proxy
    AZURE_STORAGE_ACCOUNT = os.environ.get("AZURE_STORAGE_ACCOUNT", "")
    AZURE_STORAGE_CONTAINER = os.environ.get("AZURE_STORAGE_CONTAINER", "image-embedding-sample-data")
    
    if AZURE_STORAGE_ACCOUNT:
        blob_service_url = f"https://{AZURE_STORAGE_ACCOUNT}.blob.core.windows.net"
        blob_service_client = BlobServiceClient(blob_service_url, credential=credential)
        current_app.config[CONFIG_BLOB_SERVICE_CLIENT] = blob_service_client
        current_app.config[CONFIG_STORAGE_CONTAINER] = AZURE_STORAGE_CONTAINER
        logger.info(f"Configured Blob Storage client: {blob_service_url}/{AZURE_STORAGE_CONTAINER}")
    
    search_endpoint = f"https://{AZURE_SEARCH_SERVICE}.search.windows.net"
    
    # Define the index variants
    index_variants = [
        AZURE_SEARCH_INDEX + "-manual",    # Manual indexing (Vision API + text embedding) - preferred
        AZURE_SEARCH_INDEX + "-twostage",  # Two-stage (caption → text embedding)
        AZURE_SEARCH_INDEX + "-native",    # Native multimodal embeddings
    ]
    
    # Create search clients for each available index
    search_clients = {}
    available_indexes = []
    
    for index_name in index_variants:
        try:
            client = SearchClient(
                endpoint=search_endpoint,
                index_name=index_name,
                credential=credential,
            )
            search_clients[index_name] = client
            available_indexes.append(index_name)
            logger.info(f"Registered search index: {index_name}")
        except Exception as e:
            logger.warning(f"Could not create client for index {index_name}: {e}")
    
    # Also add the base index if it exists (for backward compatibility)
    try:
        base_client = SearchClient(
            endpoint=search_endpoint,
            index_name=AZURE_SEARCH_INDEX,
            credential=credential,
        )
        search_clients[AZURE_SEARCH_INDEX] = base_client
        if AZURE_SEARCH_INDEX not in available_indexes:
            available_indexes.insert(0, AZURE_SEARCH_INDEX)
    except Exception as e:
        logger.warning(f"Could not create client for base index {AZURE_SEARCH_INDEX}: {e}")
    
    # Set the default client (prefer manual for maximum compatibility)
    default_index = AZURE_SEARCH_INDEX + "-manual"
    if default_index not in search_clients:
        default_index = AZURE_SEARCH_INDEX + "-twostage"
    if default_index not in search_clients:
        default_index = AZURE_SEARCH_INDEX + "-native"
    if default_index not in search_clients and available_indexes:
        default_index = available_indexes[0]
    
    current_app.config[CONFIG_SEARCH_CLIENTS] = search_clients
    current_app.config[CONFIG_AVAILABLE_INDEXES] = available_indexes
    current_app.config[CONFIG_CURRENT_INDEX] = default_index
    
    if default_index in search_clients:
        current_app.config[CONFIG_SEARCH_CLIENT] = search_clients[default_index]
        logger.info(f"Default search index: {default_index}")
    else:
        logger.error("No search indexes available!")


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


def create_app():
    app = Quart(__name__)
    app.register_blueprint(bp)

    # Level should be one of https://docs.python.org/3/library/logging.html#logging-levels
    default_level = "INFO"  # In development, log more verbosely
    if os.getenv("RUNNING_IN_PRODUCTION"):  # In production, don't log as heavily
        default_level = "WARNING"
    logging.basicConfig(level=os.getenv("APP_LOG_LEVEL", default_level))

    if not os.getenv("RUNNING_IN_PRODUCTION"):
        load_azd_env()

    return app
