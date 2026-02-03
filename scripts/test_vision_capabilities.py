#!/usr/bin/env python3
"""
Test script to check if Azure AI Vision multimodal embeddings are available.

This script tests whether the Computer Vision / AI Services resource in your environment
supports the multimodal embeddings (Florence) API required for direct image vectorization.

Run this in your air-gapped environment to determine if you can use the native
VisionVectorizeSkill or need the two-stage approach (caption → text embedding).

Usage:
    python test_vision_capabilities.py --endpoint <vision_endpoint>
    
    Or set environment variables:
    - AZURE_COMPUTERVISION_ACCOUNT_URL: Vision endpoint URL
    - AZURE_COMPUTERVISION_KEY: (optional) API key, otherwise uses DefaultAzureCredential
"""

import argparse
import base64
import json
import os
import sys
from io import BytesIO

# Minimal test image (1x1 red pixel PNG)
MINIMAL_PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="


def test_multimodal_embeddings(endpoint: str, api_key: str = None) -> dict:
    """
    Test if the multimodal embeddings API is available.
    
    Returns:
        dict with 'available' (bool), 'message' (str), and 'details' (dict)
    """
    import urllib.request
    import urllib.error
    
    # Normalize endpoint
    endpoint = endpoint.rstrip('/')
    
    # Build the API URL for vectorizeImage
    api_url = f"{endpoint}/computervision/retrieval:vectorizeImage?api-version=2024-02-01"
    
    # Prepare request body with minimal image
    image_data = base64.b64decode(MINIMAL_PNG_BASE64)
    
    # Try with raw image data (Content-Type: application/octet-stream)
    headers = {
        'Content-Type': 'application/octet-stream',
    }
    
    if api_key:
        headers['Ocp-Apim-Subscription-Key'] = api_key
    else:
        # Try to get token using Azure Identity
        try:
            from azure.identity import DefaultAzureCredential
            credential = DefaultAzureCredential()
            token = credential.get_token("https://cognitiveservices.azure.com/.default")
            headers['Authorization'] = f'Bearer {token.token}'
        except ImportError:
            return {
                'available': False,
                'message': 'azure-identity not installed and no API key provided',
                'details': {'error': 'Missing credentials'}
            }
        except Exception as e:
            return {
                'available': False,
                'message': f'Failed to get Azure credential: {str(e)}',
                'details': {'error': str(e)}
            }
    
    req = urllib.request.Request(api_url, data=image_data, headers=headers, method='POST')
    
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode('utf-8'))
            
            # Check if we got a vector back
            if 'vector' in result and len(result['vector']) > 0:
                return {
                    'available': True,
                    'message': f"✅ Multimodal embeddings AVAILABLE! Vector dimension: {len(result['vector'])}",
                    'details': {
                        'vector_dimensions': len(result['vector']),
                        'model_version': result.get('modelVersion', 'unknown')
                    }
                }
            else:
                return {
                    'available': False,
                    'message': '❌ API responded but no vector returned',
                    'details': result
                }
                
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8') if e.fp else ''
        try:
            error_json = json.loads(error_body)
        except:
            error_json = {'raw': error_body}
        
        if e.code == 404:
            return {
                'available': False,
                'message': '❌ Multimodal embeddings NOT AVAILABLE (404 - endpoint not found)',
                'details': {'status': 404, 'error': error_json}
            }
        elif e.code == 400:
            error_code = error_json.get('error', {}).get('code', '')
            if 'InvalidApiType' in str(error_json) or 'UnsupportedApiType' in str(error_json):
                return {
                    'available': False,
                    'message': '❌ Multimodal embeddings NOT AVAILABLE (Unsupported API Type)',
                    'details': {'status': 400, 'error': error_json}
                }
            else:
                return {
                    'available': False,
                    'message': f'❌ Bad request: {error_code}',
                    'details': {'status': 400, 'error': error_json}
                }
        elif e.code == 401 or e.code == 403:
            return {
                'available': None,  # Unknown - auth issue
                'message': f'⚠️  Authentication failed ({e.code}) - cannot determine availability',
                'details': {'status': e.code, 'error': error_json}
            }
        else:
            return {
                'available': False,
                'message': f'❌ HTTP Error {e.code}',
                'details': {'status': e.code, 'error': error_json}
            }
            
    except urllib.error.URLError as e:
        return {
            'available': False,
            'message': f'❌ Connection failed: {str(e.reason)}',
            'details': {'error': str(e.reason)}
        }
    except Exception as e:
        return {
            'available': False,
            'message': f'❌ Unexpected error: {str(e)}',
            'details': {'error': str(e)}
        }


def test_image_analysis(endpoint: str, api_key: str = None) -> dict:
    """
    Test if basic Image Analysis (captions/tags) is available.
    This is the fallback for the two-stage approach.
    """
    import urllib.request
    import urllib.error
    
    endpoint = endpoint.rstrip('/')
    
    # Build the API URL for analyze (v4.0)
    api_url = f"{endpoint}/computervision/imageanalysis:analyze?api-version=2024-02-01&features=caption,tags"
    
    image_data = base64.b64decode(MINIMAL_PNG_BASE64)
    
    headers = {
        'Content-Type': 'application/octet-stream',
    }
    
    if api_key:
        headers['Ocp-Apim-Subscription-Key'] = api_key
    else:
        try:
            from azure.identity import DefaultAzureCredential
            credential = DefaultAzureCredential()
            token = credential.get_token("https://cognitiveservices.azure.com/.default")
            headers['Authorization'] = f'Bearer {token.token}'
        except Exception as e:
            return {
                'available': False,
                'message': f'Failed to get credential: {str(e)}',
                'details': {'error': str(e)}
            }
    
    req = urllib.request.Request(api_url, data=image_data, headers=headers, method='POST')
    
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode('utf-8'))
            
            features = []
            if 'captionResult' in result:
                features.append('caption')
            if 'tagsResult' in result:
                features.append('tags')
            
            return {
                'available': True,
                'message': f"✅ Image Analysis AVAILABLE! Features: {', '.join(features) if features else 'basic'}",
                'details': result
            }
                
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8') if e.fp else ''
        try:
            error_json = json.loads(error_body)
        except:
            error_json = {'raw': error_body}
        
        # Even a 400 might mean the API exists but our test image is invalid
        if e.code == 400 and 'InvalidImageSize' in str(error_json):
            return {
                'available': True,
                'message': '✅ Image Analysis AVAILABLE (test image too small, but API responded)',
                'details': {'status': 400, 'error': error_json}
            }
        
        return {
            'available': False,
            'message': f'❌ HTTP Error {e.code}',
            'details': {'status': e.code, 'error': error_json}
        }
    except Exception as e:
        return {
            'available': False,
            'message': f'❌ Error: {str(e)}',
            'details': {'error': str(e)}
        }


def main():
    parser = argparse.ArgumentParser(
        description='Test Azure AI Vision capabilities for image search',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    # Using environment variables
    export AZURE_COMPUTERVISION_ACCOUNT_URL=https://your-vision.cognitiveservices.azure.com
    python test_vision_capabilities.py
    
    # Using command line
    python test_vision_capabilities.py --endpoint https://your-vision.cognitiveservices.azure.com
    
    # With API key
    python test_vision_capabilities.py --endpoint https://your-vision.cognitiveservices.azure.com --key YOUR_KEY
"""
    )
    parser.add_argument('--endpoint', '-e', 
                        default=os.environ.get('AZURE_COMPUTERVISION_ACCOUNT_URL'),
                        help='Vision service endpoint URL')
    parser.add_argument('--key', '-k',
                        default=os.environ.get('AZURE_COMPUTERVISION_KEY'),
                        help='API key (optional, uses DefaultAzureCredential if not provided)')
    parser.add_argument('--json', action='store_true',
                        help='Output results as JSON')
    
    args = parser.parse_args()
    
    if not args.endpoint:
        print("ERROR: No endpoint provided. Set AZURE_COMPUTERVISION_ACCOUNT_URL or use --endpoint")
        sys.exit(1)
    
    print("=" * 70)
    print("Azure AI Vision Capability Test")
    print("=" * 70)
    print(f"\nEndpoint: {args.endpoint}")
    print(f"Auth: {'API Key' if args.key else 'DefaultAzureCredential'}")
    print()
    
    results = {}
    
    # Test 1: Multimodal Embeddings (direct image vectorization)
    print("-" * 70)
    print("TEST 1: Multimodal Embeddings (Florence model)")
    print("         Required for: VisionVectorizeSkill, direct image-to-vector")
    print("-" * 70)
    
    embedding_result = test_multimodal_embeddings(args.endpoint, args.key)
    results['multimodal_embeddings'] = embedding_result
    print(f"\n{embedding_result['message']}\n")
    
    # Test 2: Image Analysis (captions/tags)
    print("-" * 70)
    print("TEST 2: Image Analysis (Captions & Tags)")
    print("         Required for: Two-stage approach (caption → text embedding)")
    print("-" * 70)
    
    analysis_result = test_image_analysis(args.endpoint, args.key)
    results['image_analysis'] = analysis_result
    print(f"\n{analysis_result['message']}\n")
    
    # Summary and recommendation
    print("=" * 70)
    print("RECOMMENDATION")
    print("=" * 70)
    
    if embedding_result['available']:
        print("""
✅ USE NATIVE MULTIMODAL EMBEDDINGS

Your environment supports the Florence multimodal model. You can use:
- VisionVectorizeSkill for indexing
- AIServicesVisionVectorizer for queries
- Direct image-to-vector conversion

This provides the best quality for visual similarity search.
""")
        recommendation = 'native_multimodal'
    elif analysis_result['available']:
        print("""
⚠️  USE TWO-STAGE APPROACH

Multimodal embeddings are NOT available, but Image Analysis IS.
Recommended approach:
1. Use ImageAnalysisSkill to extract captions/tags from images
2. Use AzureOpenAIEmbeddingSkill to vectorize the text descriptions
3. Search works on text descriptions, not raw visual features

This is portable and works in air-gapped environments.
""")
        recommendation = 'two_stage'
    else:
        print("""
❌ LIMITED VISION CAPABILITIES

Neither multimodal embeddings nor image analysis appear available.
Check:
- Is the endpoint correct?
- Are credentials valid?
- Is the service accessible from this network?
""")
        recommendation = 'unavailable'
    
    results['recommendation'] = recommendation
    
    if args.json:
        print("\n" + "=" * 70)
        print("JSON OUTPUT")
        print("=" * 70)
        print(json.dumps(results, indent=2))
    
    # Exit code based on recommendation
    if recommendation == 'native_multimodal':
        sys.exit(0)
    elif recommendation == 'two_stage':
        sys.exit(1)
    else:
        sys.exit(2)


if __name__ == '__main__':
    main()
