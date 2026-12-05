#!/usr/bin/env python3
# This standalone command checks the configured IBM Watson Assistant connection.
# Run it manually; it reads .env and does not participate in Flask routes.
# If you only remember one thing: it reports status, not the API key.
"""
Test script for IBM watsonx Assistant credentials.
Loads variables from .env and verifies connectivity via AssistantV2 stateless API.
Prints ONLY success/failure status and HTTP status codes (no secrets or keys).
"""

import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Ensure root .env is loaded
project_root = Path(__file__).resolve().parent.parent
env_path = project_root / '.env'
if env_path.exists():
    load_dotenv(dotenv_path=env_path)
else:
    load_dotenv()

api_key = os.environ.get('WATSON_API_KEY')
url = os.environ.get('WATSON_URL')
environment_id = os.environ.get('WATSON_ENVIRONMENT_ID')

missing = []
if not api_key:
    missing.append('WATSON_API_KEY')
if not url:
    missing.append('WATSON_URL')
if not environment_id:
    missing.append('WATSON_ENVIRONMENT_ID')

# Stop before connecting when required setting names are absent.
if missing:
    print(f"[FAILURE] Missing required environment variable(s): {', '.join(missing)}")
    print("Please check your .env file and ensure all variables are set.")
    sys.exit(1)

# Load the SDK only after configuration is present.
try:
    from ibm_watson import AssistantV2
    from ibm_cloud_sdk_core.authenticators import IAMAuthenticator
    from ibm_cloud_sdk_core.api_exception import ApiException
except ImportError:
    print("[FAILURE] ibm-watson SDK not installed. Run: pip install -r requirements.txt")
    sys.exit(1)

# Send a small stateless request and report only its HTTP status.
try:
    authenticator = IAMAuthenticator(api_key)
    assistant = AssistantV2(
        version='2024-08-25',
        authenticator=authenticator
    )
    assistant.set_service_url(url)
    assistant.set_http_config({'timeout': 10})

    response = assistant.message_stateless(
        assistant_id=environment_id,
        input={
            'message_type': 'text',
            'text': 'Hello',
            'options': {
                'return_context': True
            }
        }
    )

    status_code = response.get_status_code()
    print(f"[SUCCESS] Watson Assistant connection verified. HTTP Status: {status_code}")
    sys.exit(0)

except ApiException as e:
    print(f"[FAILURE] IBM Watson API returned error. HTTP Status: {e.code}")
    sys.exit(1)
except Exception as e:
    print(f"[FAILURE] Connection failed with exception: {type(e).__name__}")
    sys.exit(1)

