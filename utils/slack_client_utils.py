import logging

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from app.service.config import get_settings_for_env
from app.utils.idps_utils import _getIdpsClient

logger = logging.getLogger(__name__)

settings_for_env = get_settings_for_env()
# Lazy initialization for IDPS client and Slack client
_idps_client = None
_slack_client = None


def _get_idps_client():
    """Get or initialize IDPS client"""
    global _idps_client
    if _idps_client is None:
        _idps_client = _getIdpsClient(settings_for_env)
    return _idps_client


def get_slack_client():
    """Get or initialize Slack client"""
    global _slack_client
    if _slack_client is None:
        try:
            idps_client = _get_idps_client()
            slack_app_token = idps_client.get_secret(
                "slack_app_token"
            ).get_string_value()
            _slack_client = WebClient(token=slack_app_token)
        except Exception as e:
            logger.warning(f"Failed to initialize Slack client: {e}")
            _slack_client = None
    return _slack_client
