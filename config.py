import os
from functools import lru_cache

from fastapi import Request
from pydantic import Field
from pydantic_settings import BaseSettings


class UpiHistoryConversationApiConfig(BaseSettings):
    upi_base_url: str = "https://genosuxsvc-e2e.api.intuit.com"
    upi_path: str = "/v1/interactions"
    upi_mock_response: bool = False


class SvcSettings(BaseSettings):
    # Config is logged -- do not store secrets here!
    log_level: str = "INFO"
    expose_metrics: bool = True
    mesh_port: int = Field(8090, validation_alias="MESH_TRAFFIC_PORT")
    asset_id: str = "5843438109839464226"

    # Cache settings
    use_ips_cache: bool = (
        False  # Changing this to True will use IPS cache implementation - AsyncRedisSaver instead of Langgraph's MemorySaver
    )
    ips_base_url: str = "https://ipscache-qal.api.intuit.com"
    ips_base_path: str = "/v1/cache"
    ips_data_store_base_path: str = "/v1/cache/datastores/ppm-agentic-data-store"
    upi_history_conversation_api_config: UpiHistoryConversationApiConfig = (
        UpiHistoryConversationApiConfig()
    )

    # IDPS settings - create a new policy for your app in IDPS and use the policy ID here
    # This is used to access secrets in IDPS (app secret, langfuse keys, etc.)
    idps_endpoint: str = "vkm-e2e.ps.idps.a.intuit.com"
    idps_policy_id: str = "replace with your idps policy id from devportal"

    # App settings
    app_id: str = "Intuit.billingcomm.prodconfig.ppmtoolagent"
    # Store app secret in IDPS and provide the secret name path here
    app_secret: str = "app_secrets/preprod"

    # QB Tool settings
    ceres_endpoint: str = "https://ceres-das-e2e.api.intuit.com"

    # Jenkins token
    jenkins_token: str = "1110d4dc630ee2d240a2b31c278768e246"
    
    # GitHub token for RCA tool (to fetch code from repos)
    github_token: str = ""
    
    # Splunk configuration for RCA tool
    splunk_host: str = ""
    splunk_port: int = 443
    splunk_username: str = ""
    splunk_password: str = ""

    enabled_tool_list: list = [
        "PPMDeploymentTool",
        "OfferExpiryReportTool",
        "OpexRcaReportTool"
        # "QBRetrieverTool",
        # "TTRetrieverTool",
        # "ListCustomersTool",
        # "CdcUserTool",
        # "CdcCompanyTool",
    ]

    offer_expiry_report_part_url: str = "/v1/offers/expiry-report"
    offline_job_id: str = "9341456230374620"


# see https://fastapi.tiangolo.com/advanced/settings/#settings-in-a-dependency
@lru_cache(maxsize=1)
def get_settings(request: Request) -> SvcSettings:
    return request.app.state.config


class PreProdSettings(SvcSettings):
    """
    Settings shared by pre-prod environments
    """

    idps_endpoint: str = "vkm-e2e.ps.idps.a.intuit.com"
    idps_policy_id: str = "p-7d33dedh73qg"
    app_id: str = "Intuit.billingcomm.prodconfig.ppmtoolagent"
    app_secret: str = "app_secrets/preprod"
    rag_search_url: str = (
        "https://aimqasvc-e2e.api.intuit.com/v1/genosplugins/AIMSearchPlugin/generate"
    )
    enable_langfuse: bool = False  # Set to True to enable langfuse tracing;
    # and set the langfuse_public_key and langfuse_secret_key to the values in IDPS below
    # langfuse_public_key: str = "replace with IDPS path for langfuse public key"
    # langfuse_secret_key: str = "replace with IDPS path for langfuse secret key"
    # langfuse_host: str = "https://langsight-qal.api.intuit.com"
    ceres_endpoint: str = "https://ceres-das-e2e.api.intuit.com"
    cdc_env: str = "preprod"

    # Test settings
    identity_url: str = "https://identityinternal-e2e.api.intuit.com/signin/graphql"
    identity_payload: str = (
        '{"query":"mutation {\\n    identityTestSignInWithPassword(input: {\\n        username: \\"iamtestpass_116696787517509\\",\\n        password: \\"Intuit01-\\",\\n        tenantId: \\"50000003\\",\\n        intent: {\\n            appGroup: \\"QBO\\",\\n            assetAlias: \\"Intuit.sandbox.sandbox.resttestclient\\"\\n        }\\n    }) {\\n        accessToken\\n        legacyAuthId\\n    }\\n}\\n","variables":{}}'
    )
    intuit_experience_id: str = "1d452943-d133-4214-b2a3-941b85d830eb"
    llm_base_url: str = (
        "https://llmexecution-e2e.api.intuit.com/v3/gpt-4o-mini-2024-07-18/"
    )
    config_server_url: str = "https://config-e2e.api.intuit.com/v2"


class ProdSettings(SvcSettings):
    """
    Settings shared by STG and PRD (see STGSettings and PRDSettings below)
    """

    ceres_endpoint: str = "https://ceres-das.api.intuit.com"
    cdc_env: str = "prd"


class LocalSettings(PreProdSettings):
    log_level: str = "DEBUG"
    ips_base_url: str = "https://ipscache-qal.api.intuit.com"
    ips_base_path: str = "/v1/cache"
    ceres_endpoint: str = "https://ceres-das-e2e.api.intuit.com"
    upi_history_conversation_api_config: UpiHistoryConversationApiConfig = (
        UpiHistoryConversationApiConfig(
            upi_base_url="https://genosuxsvc-e2e.api.intuit.com", upi_mock_response=True
        )
    )
    pricelist_api_base_url: str = "https://pricelist-qal.api.intuit.com"
    project_url: str = (
        "https://ics-e2e.intuit.com/app/ics-polaris-ui/ppm-agentic-plugin/workflows"
    )


class QALSettings(PreProdSettings):
    log_level: str = "DEBUG"
    ips_base_url: str = "https://ipscache-qal.api.intuit.com"
    ips_base_path: str = "/v1/cache"
    upi_history_conversation_api_config: UpiHistoryConversationApiConfig = (
        UpiHistoryConversationApiConfig(
            upi_base_url="https://genosuxsvc-e2e.api.intuit.com"
        )
    )
    pricelist_api_base_url: str = "https://pricelist-qal.api.intuit.com"
    project_url: str = (
        "https://ics-e2e.intuit.com/app/ics-polaris-ui/ppm-agentic-plugin/workflows"
    )


class E2ESettings(PreProdSettings):
    log_level: str = "DEBUG"
    ips_base_url: str = "https://ipscache-gtm-e2e.api.intuit.com"
    ips_base_path: str = "/v1/cache"
    pricelist_api_base_url: str = "https://pricelist-e2e.api.intuit.com/aut"
    upi_history_conversation_api_config: UpiHistoryConversationApiConfig = (
        UpiHistoryConversationApiConfig(
            upi_base_url="https://genosuxsvc-e2e.api.intuit.com"
        )
    )
    project_url: str = (
        "https://ics-e2e.intuit.com/app/ics-polaris-ui/ppm-agentic-plugin/workflows"
    )


class PRFSettings(PreProdSettings):
    log_level: str = "INFO"
    ips_base_url: str = "https://ipscache-gtm-e2e.api.intuit.com"
    ips_base_path: str = "/v1/cache"
    upi_history_conversation_api_config: UpiHistoryConversationApiConfig = (
        UpiHistoryConversationApiConfig(
            upi_base_url="https://genosuxsvc-e2e.api.intuit.com"
        )
    )
    pricelist_api_base_url: str = "https://pricelist-e2e.api.intuit.com/prf"


class STGSettings(ProdSettings):
    log_level: str = "INFO"
    ips_base_url: str = "https://ipscache-gtm.api.intuit.com"
    ips_base_path: str = "/v1/cache"
    upi_history_conversation_api_config: UpiHistoryConversationApiConfig = (
        UpiHistoryConversationApiConfig(
            upi_base_url="https://genosuxsvc.api.intuit.com"
        )
    )
    pricelist_api_base_url: str = "https://pricelist.api.intuit.com/stg"


class PRDSettings(ProdSettings):
    log_level: str = "INFO"
    ips_base_url: str = "https://ipscache-gtm.api.intuit.com"
    ips_base_path: str = "/v1/cache"
    upi_history_conversation_api_config: UpiHistoryConversationApiConfig = (
        UpiHistoryConversationApiConfig(
            upi_base_url="https://genosuxsvc.api.intuit.com"
        )
    )
    pricelist_api_base_url: str = "https://pricelist.api.intuit.com"


_ENV_SETTINGS = {
    "local": LocalSettings,
    "jenkins": QALSettings,
    "qal": QALSettings,
    "e2e": E2ESettings,
    "prf": PRFSettings,
    "stg": STGSettings,
    "prd": PRDSettings,
}


def get_settings_for_env() -> SvcSettings:
    env = os.getenv("APP_ENV", "local")
    return _ENV_SETTINGS[env]()
