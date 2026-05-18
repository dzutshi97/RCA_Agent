import logging
import uuid
from abc import ABC
from typing import Annotated, Any, Dict, Optional

import httpx
from fastapi import HTTPException
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.graph.message import add_messages
from pydantic import Field
from typing_extensions import TypedDict

from app.service.config import get_settings_for_env

logger = logging.getLogger(__name__)
settings_for_env = get_settings_for_env()


class RAGApi(ABC):
    def search(headers, payload):
        logger.debug(
            f"calling api {settings_for_env.rag_search_url}, payload: {payload}"
        )
        try:
            response = httpx.post(
                url=settings_for_env.rag_search_url,
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as e:
            raise HTTPException(
                status_code=e.response.status_code, detail=e.response.text
            )

    async def asearch(headers, payload):
        logger.debug(
            f"calling api {settings_for_env.rag_search_url}, payload: {payload}"
        )
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    url=settings_for_env.rag_search_url,
                    json=payload,
                    headers=headers,
                )
                response.raise_for_status()
                return response.json()
        except httpx.HTTPStatusError as e:
            raise HTTPException(
                status_code=e.response.status_code, detail=e.response.text
            )


class RAGInputState(TypedDict):
    messages: Annotated[list, add_messages]
    conversation_id: str


class RetrieverTool(BaseTool):
    max_results: int = Field(
        10, description="The maximum number of search results to return."
    )

    query_configs: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Additional query configurations to be merged with the default configs",
    )

    def _build_message_metadata(self) -> Dict[str, Any]:
        # Start with basic query configs
        base_configs = {"size": self.max_results}

        # If additional query_configs are provided, merge them
        if self.query_configs:
            # Deep merge if needed
            if "query_configs" in self.query_configs:
                base_configs.update(self.query_configs["query_configs"])
            else:
                base_configs.update(self.query_configs)

        return {"query_configs": base_configs}

    def retrieve_run(
        self, state: RAGInputState, config: RunnableConfig, **kwargs
    ) -> str:
        messages = state["messages"]
        messages[-1]["metadata"] = self._build_message_metadata()
        payload = {
            "conversationId": (
                state["conversation_id"]
                if "conversation_id" in state and state["conversation_id"]
                else str(uuid.uuid4())
            ),
            "experience": self.index_name,
            "messages": messages,
        }
        from app.models.agent_context import AgentContext

        agent_context: AgentContext = config["configurable"]["agent_context"]
        intuit_header = agent_context.get_header()

        resp_data = RAGApi.search(
            headers=intuit_header,
            payload=payload,
        )
        logger.debug(f"response from RAG search {resp_data}")
        output = [choice["content"] for choice in resp_data["choices"]]
        return ", ".join(output)

    async def aretrieve_arun(
        self, state: RAGInputState, config: RunnableConfig, **kwargs
    ) -> str:
        messages = state["messages"]
        messages[-1]["metadata"] = self._build_message_metadata()
        payload = {
            "conversationId": (
                state["conversation_id"]
                if "conversation_id" in state and state["conversation_id"]
                else str(uuid.uuid4())
            ),
            "experience": self.index_name,
            "messages": messages,
        }
        from app.models.agent_context import AgentContext

        agent_context: AgentContext = config["configurable"]["agent_context"]
        intuit_header = agent_context.get_header()

        resp_data = await RAGApi.asearch(
            headers=intuit_header,
            payload=payload,
        )
        logger.debug(f"async response from RAG search {resp_data}")
        output = [choice["content"] for choice in resp_data["choices"]]
        return ", ".join(output)


class QBRetrieverTool(RetrieverTool):
    name: str = Field(
        "qbo_knowledgebase_retriever",
        description="Intuit RAG paved path tool which can be used to search any index",
    )
    description: str = Field(
        "This tool helps find relevant help content about Quickbooks",
    )
    index_name: str | list[str] = Field(
        "aimqa_qbo_payrollqa",
        description="The name of the index to search.",
    )

    def _run(self, state: RAGInputState, config: RunnableConfig, **kwargs) -> str:
        return super().retrieve_run(state, config, **kwargs)

    async def _arun(
        self, state: RAGInputState, config: RunnableConfig, **kwargs
    ) -> str:
        return await super().aretrieve_arun(state, config, **kwargs)


class TTRetrieverTool(RetrieverTool):
    name: str = Field(
        "tto_knowledgebase_retriever",
        description="Intuit RAG paved path tool which can be used to search any index",
    )
    description: str = Field(
        "This tool helps find relevant help content about Turbotax and Tax.",
    )
    index_name: str | list[str] = Field(
        "aimqa_incomet_dnaragusecasemodel",
        description="The name of the index to search.",
    )

    def _run(self, state: RAGInputState, config: RunnableConfig, **kwargs) -> str:
        return super().retrieve_run(state, config, **kwargs)

    async def _arun(
        self, state: RAGInputState, config: RunnableConfig, **kwargs
    ) -> str:
        return await super().aretrieve_arun(state, config, **kwargs)
