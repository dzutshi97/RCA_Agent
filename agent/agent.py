import logging
from typing import List, Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables.config import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.adapters.upi_client import UPIConversationHistoryClient
from app.models.upi_response import Interaction, InteractionsResponse
from app.persistence.async_ips_redis import AsyncRedisSaver
from app.service.agent.tools.cdc_tool.cdc_tool import CdcCompanyTool, CdcUserTool
from app.service.agent.tools.offer_expiry_report_tools.offer_expiry_report_tool import (
    OfferExpiryReportTool,
)
from app.service.agent.tools.ppm_deployment_tool.ppm_deployment_tool import (
    PPMDeploymentTool,
)
from app.service.agent.tools.opex_rca_report_tool.opex_rca_report_tool import (
    OpexRcaReportTool,
)
from app.service.agent.tools.qb_tool.customer_tools import ListCustomersTool
from app.service.agent.tools.retriever_tool.retriever_tool import (
    QBRetrieverTool,
    TTRetrieverTool,
)
from app.service.config import get_settings_for_env
from app.service.prompt_registry.deployment_prompt import DEPLOYMENT_PROMPT
from app.utils.class_utils import create_instance

logger = logging.getLogger(__name__)

settings_for_env = get_settings_for_env()


tools = []

logger.info(f"Enabled tools: {settings_for_env.enabled_tool_list}")

for tool in settings_for_env.enabled_tool_list:
    tools.append(create_instance(globals(), tool))


# TODO: All prompts will move to prompt registry in target state.
sys_msg = SystemMessage(
    content=f"""
    You are a supervisor agent responsible for routing tasks to specialized sub-agents/tools based on the user's input.
    Analyze the user's message to determine the task type and invoke the appropriate sub-agent or tool.
    
    Task Types:
    - Deployment: If the user requests to deploy microservices, use the deployment tool to construct the XML and process the deployment using {DEPLOYMENT_PROMPT}.
    Use the results from the available tools to answer the question. Make sure to choose the most relevant tool or sub-agent for the task. 
    
    You are a helpful assistant who can help in deploying the microservices based on the user input.
    Use the results from the available tools to answer the question.
    """
)

# Rest of the code remains the same...
llm = ChatOpenAI(
    api_key="anything",
    model="gpt-4o-2024-05-13",
    base_url=settings_for_env.llm_base_url,
    temperature=0,
    max_tokens=1000,
)

llm_with_tools = llm.bind_tools(tools)


def assistant(state: MessagesState, config: RunnableConfig):
    from app.models.agent_context import AgentContext

    agent_context: AgentContext = config["configurable"]["agent_context"]
    intuit_header = agent_context.get_header()
    logger.debug(f"LangGraph State={state}")

    messages = []

    messages_from_checkpoint = state["messages"]
    messages.extend(messages_from_checkpoint)
    print("Message from checkpoint", messages_from_checkpoint)
    """
    Uncomment this block to enable long-term memory retrieval from UPI.
    """

    # import asyncio
    #
    # interaction_response: InteractionsResponse = asyncio.run(
    #     UPIConversationHistoryClient.call_upi_service(
    #         experience_id=agent_context.intuit_header.intuit_experience_id,
    #         agent_name=agent_context.agent_name,
    #         intuit_headers=intuit_header,
    #     )
    # )
    # messages_from_long_term = convert_interaction_to_langgraph_messages(
    #     interaction_response.interactions, session_id=agent_context.session_id
    # )
    # messages.extend(messages_from_long_term)

    return {
        "messages": [
            llm_with_tools.invoke(
                [sys_msg] + messages,
                config=config,
                extra_headers=intuit_header,
            )
        ]
    }


def convert_interaction_to_langgraph_messages(
    interactions: List[Optional[Interaction]], interaction_group_id: Optional[str]
):
    messages = []
    for interaction in interactions:
        history_interaction_group_id = interaction.metadata.interaction_group_id
        if history_interaction_group_id != interaction_group_id:
            agent_input = interaction.agent_input
            if agent_input:
                for content in agent_input.content:
                    messages.append(HumanMessage(content=content.text))
            agent_output = interaction.agent_output
            if agent_output:
                for output in agent_output.outputs:
                    messages.append(AIMessage(content=output.content))
    print(f"Message it remember are " f"{messages}")
    return messages


def create_and_get_agent_graph():
    # Graph
    builder = StateGraph(MessagesState)

    # Define nodes: these do the work
    builder.add_node("assistant", assistant)
    builder.add_node("tools", ToolNode(tools))

    # Define edges: these determine how the control flow moves
    builder.add_edge(START, "assistant")
    builder.add_conditional_edges(
        "assistant",
        # If the latest message (result) from assistant is a tool call -> tools_condition routes to tools
        # If the latest message (result) from assistant is a not a tool call -> tools_condition routes to END
        tools_condition,
    )
    builder.add_edge("tools", "assistant")
    if settings_for_env.use_ips_cache:
        checkpointer = AsyncRedisSaver()
    else:
        checkpointer = MemorySaver()
    agent_graph = builder.compile(checkpointer=checkpointer)

    logger.info(
        f"Agent Graph created agent_graph={agent_graph.get_graph().draw_ascii()}"
    )

    return agent_graph
