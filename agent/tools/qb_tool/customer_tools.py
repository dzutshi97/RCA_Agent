import logging
from typing import Any, Optional

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import Field

from app.service.config import get_settings_for_env

from .qbo_service import QBOService

logger = logging.getLogger(__name__)

settings_for_env = get_settings_for_env()


class ListCustomersTool(BaseTool):
    name: str = Field(
        "list_customers", description="Get a list of all customers from QBO"
    )
    description: str = Field(
        "This tool retrieves a list of all customers with their basic information from QBO"
    )

    def _run(
        self, tool_input: str = "", config: Optional[RunnableConfig] = None
    ) -> Any:
        """Synchronous version of list_customers

        Returns:
            List of customers with their basic information
        """
        from app.models.agent_context import AgentContext

        logger.info("Customer Tool: Calling list_customers API (sync)")

        agent_context: AgentContext = config["configurable"]["agent_context"]
        intuit_header = agent_context.get_header()

        qbo_service = QBOService()
        resp = qbo_service.get_customers_sync(intuit_header)
        customers = resp["data"]["contacts"]["data"]
        keys_to_select = ["id", "firstName", "lastName", "displayName", "companyName"]
        customers = [
            {key: customer[key] for key in keys_to_select} for customer in customers
        ]
        return customers

    async def _arun(self, config: RunnableConfig, **kwargs) -> Any:
        """Asynchronous version of list_customers

        Returns:
            List of customers with their basic information
        """
        from app.models.agent_context import AgentContext

        logger.info("Customer Tool: Calling list_customers API (async)")
        logger.debug(f"[LIST_CUSTOMERS] Received config: {config}")
        try:
            if not config:
                raise ValueError("Config is required but was not provided")

            agent_context: AgentContext = config["configurable"]["agent_context"]
            intuit_header = agent_context.get_header()

            qbo_service_instance = QBOService()
            resp = await qbo_service_instance.get_customers(intuit_header)

            if not resp or "data" not in resp:
                raise ValueError("Invalid response from QBO service")

            customers = resp.get("data", {}).get("contacts", {}).get("data", [])
            logger.debug(f"[LIST_CUSTOMERS] Received Customers: {customers}")
            if not customers:
                return []  # Return empty list if no customers found

            keys_to_select = [
                "id",
                "firstName",
                "lastName",
                "displayName",
                "companyName",
            ]
            customers = [
                {key: customer.get(key) for key in keys_to_select}
                for customer in customers
            ]

            logger.debug(f"Successfully retrieved {len(customers)} customers")
            return customers

        except Exception as e:
            logger.error(f"Error in list_customers async: {str(e)}", exc_info=True)
            raise ValueError(f"Failed to list customers: {str(e)}")
