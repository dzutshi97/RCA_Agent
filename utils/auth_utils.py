# Intuit PrivateAuth+ headers
import logging
import os
import re

from authnpythonsdk.client.authn_client import AuthNClient
from authnpythonsdk.model.authn_client_config import AuthNClientConfig
from authnpythonsdk.model.environment import Environment
from authnpythonsdk.model.get_headers_for_offlinejob_request import (
    GetHeadersForOfflineJobRequest,
)

from app.service.config import get_settings_for_env
from app.utils.idps_utils import get_app_secret

logger = logging.getLogger(__name__)

# Base URLs that will be used in SDKs
BASE_URL_PER_ENV = {
    "QAL": "https://llmexecution-qal.api.intuit.com/v3/{intuit_genos_model_id}",
    "E2E": "https://llmexecution-e2e.api.intuit.com/v3/{intuit_genos_model_id}",
    "PRF": "https://llmexecution-prf.api.intuit.com/v3/{intuit_genos_model_id}",
    "PRD": "https://llmexecution.api.intuit.com/v3/{intuit_genos_model_id}",
    # You would have to use your own client and use case as this test client won't work in PRD
}

BASE_URL = BASE_URL_PER_ENV["E2E"]
BASE_URL_WITH_INTUIT_GENOS_MODEL_ID = BASE_URL.format(
    intuit_genos_model_id="gpt-4o-2024-08-06"
)

# AuthN Client Configuration
AUTHN_CONNECTION_TIMEOUT_MS = 5000
AUTHN_SOCKET_TIMEOUT_MS = 10000
AUTHN_RETRY_COUNT = 3
AUTHN_CACHE_SIZE = 2000
AUTHN_CACHE_TTL_SECS = 300
AUTHN_CIRCUIT_BREAKER_FAIL_MAX = 5
AUTHN_CIRCUIT_BREAKER_RESET_TIMEOUT = 30

settings_for_env = get_settings_for_env()


def get_userid_and_token_from_authn_header(header):
    pattern = r'([a-zA-Z_]+)=("?[^",\s]+"?|[^,\s]+)'

    # Find all key-value pairs in the header
    matches = re.findall(pattern, header)

    # Convert the matches to a dictionary
    values = dict(matches)

    # Extract the intuit_userid and intuit_token values
    intuit_userid = values.get("intuit_userid")
    intuit_token = values.get("intuit_token")
    intuit_realmid = values.get("intuit_realmid", None)

    # Remove quotes from the values if present
    if intuit_userid and intuit_userid.startswith('"') and intuit_userid.endswith('"'):
        intuit_userid = intuit_userid[1:-1]
    if intuit_token and intuit_token.startswith('"') and intuit_token.endswith('"'):
        intuit_token = intuit_token[1:-1]
    logger.info(f"Successfully parsed userid, token from authn header.")
    if (
        intuit_realmid
        and intuit_realmid.startswith('"')
        and intuit_realmid.endswith('"')
    ):
        intuit_realmid = intuit_realmid[1:-1]
        logger.info(f"Successfully parsed realmid from authn header.")

    return intuit_userid, intuit_token, intuit_realmid


def create_authn_client(
    app_id: str, app_secret: str, is_mesh_enabled: bool = False
) -> AuthNClient:
    """Create and configure an AuthN client for async operations.

    Args:
        app_id: Your application ID
        app_secret: Your application secret
        is_mesh_enabled: Whether to use service mesh routing

    Returns:
        Configured AuthNClient instance with async support
    """
    env = os.getenv("APP_ENV", "qal")

    # Map environment to AuthN environment
    env_mapping = {
        "prd": Environment.PRD,
        "stg": Environment.PRD,
        "prf": Environment.PRF,
        "e2e": Environment.E2E,
        "qal": Environment.E2E,
    }
    auth_env = env_mapping.get(env, Environment.E2E)

    client_config = AuthNClientConfig(
        app_id=app_id,
        app_secret=app_secret,
        env=auth_env,
        is_mesh_enabled=is_mesh_enabled,
        # Async-optimized settings
        connection_timeout_milliseconds=AUTHN_CONNECTION_TIMEOUT_MS,
        socket_timeout_milliseconds=AUTHN_SOCKET_TIMEOUT_MS,
        retry_count=AUTHN_RETRY_COUNT,
        # Higher cache settings for async workloads
        tokens_cache_size=AUTHN_CACHE_SIZE,
        tokens_ttl_secs=AUTHN_CACHE_TTL_SECS,
        # Circuit breaker settings
        circuit_breaker_fail_max=AUTHN_CIRCUIT_BREAKER_FAIL_MAX,
        circuit_breaker_reset_timeout=AUTHN_CIRCUIT_BREAKER_RESET_TIMEOUT,
    )

    return AuthNClient(client_config)


def get_offline_ticket(userid: str, tid: str) -> str:
    """Get offline ticket for account impersonation.

    Args:
        userid: User ID to impersonate
        tid: Transaction ID
    Returns:
        Authorization header string for offline authentication
    """
    try:
        authn_client = create_authn_client(
            app_id=settings_for_env.app_id,
            app_secret=get_app_secret(settings_for_env.app_secret),
            is_mesh_enabled=False,
        )

        # Create request for account impersonation
        headers_request = GetHeadersForOfflineJobRequest(
            offline_job_id=settings_for_env.offline_job_id,
            transaction_id=tid,
        )

        # Get authentication headers with account impersonation
        headers = authn_client.get_headers_for_offline_job(headers_request)
        offline_auth_header = headers.get_authorization_header()

        logger.debug(
            "Offline ticket retrieved successfully",
            extra={"userid": userid, "tid": tid},
        )

        return offline_auth_header

    except Exception as e:
        logger.error(
            "Error retrieving offline ticket",
            extra={"error": str(e), "userid": userid, "tid": tid},
            exc_info=True,
        )
        # Return empty string if offline ticket retrieval fails
        return ""


def extract_header_values(header):
    try:
        data_part = header.split("Intuit_IAM_Authentication ", 1)[1].strip()
    except IndexError:
        # Handle the case where the prefix isn't found
        data_part = header.strip()

    # 2. Split the string by comma (,) to get the key=value segments
    segments = data_part.split(",")

    # 3. Process each segment to build the final dictionary
    extracted_fields = {}
    for segment in segments:
        # Use partition to split ONLY on the FIRST '=' found,
        # which is crucial for the 'intuit_token' field which contains '=' within its value.
        key, separator, value = segment.partition("=")

        if separator:  # Ensures there was an '=' sign
            extracted_fields[key.strip()] = value.strip()
    return (
        extracted_fields.get("intuit_token"),
        extracted_fields.get("intuit_realmid"),
        extracted_fields.get("intuit_userid"),
        extracted_fields.get("intuit_token_type"),
    )
