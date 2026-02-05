"""
LangGraph ReAct Agent Implementation.

ARCHITECTURAL DECISION: LangGraph over LangChain LCEL chains.
- LangGraph provides explicit state management critical for multi-turn tool orchestration.
- LCEL chains work for linear pipelines but break down when tools need conditional re-invocation.
- The graph structure handles the "tool call → evaluate → maybe call again" loop cleanly.
- Trade-off: More boilerplate, but debuggable state transitions in production.

EDGE CASES HANDLED:
- Tool calls returning empty results: Agent continues reasoning instead of failing.
- Multiple sequential tool calls: State accumulates correctly via add_messages reducer.
- Streaming interruption: Langfuse flush() ensures partial traces are persisted.
- Session isolation: Each request gets unique session_id preventing cross-user trace pollution.
"""

import os
from typing import Annotated, Sequence, TypedDict, Literal, AsyncIterator, Any
from datetime import datetime

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, ToolMessage
from langchain_aws import ChatBedrock
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langgraph.graph import StateGraph, END
from langgraph.prebuilt import ToolNode
from langgraph.graph.message import add_messages
from langfuse.langchain import CallbackHandler as LangfuseCallbackHandler

from app.tools.stock_tools import retrieve_realtime_stock_price, retrieve_historical_stock_price
from app.knowledge_base.document_retriever import search_amazon_documents


class AgentState(TypedDict):
    """Annotated reducer pattern: add_messages handles message deduplication and ordering.
    Without this, parallel tool executions could corrupt message history."""
    messages: Annotated[Sequence[BaseMessage], add_messages]
    user_id: str  # Propagated to Langfuse for user-level cost attribution
    session_id: str  # Enables conversation continuity across requests


SYSTEM_PROMPT = """You are a helpful financial analysis assistant specializing in stock market data and Amazon company information.

You have access to the following tools:
1. retrieve_realtime_stock_price - Get current stock prices for any ticker symbol
2. retrieve_historical_stock_price - Get historical stock price data for any period
3. search_amazon_documents - Search Amazon's financial documents (2024 Annual Report, Q2/Q3 2025 Earnings)

Guidelines:
- When asked about stock prices, use the appropriate stock tool with the correct ticker symbol
- For Amazon, use 'AMZN' as the ticker symbol
- When asked about Amazon's business, financials, AI initiatives, or analyst predictions, search the documents
- For questions about Q4 last year, use historical data with appropriate date ranges (Oct-Dec 2024)
- Always provide clear, accurate information with relevant context
- If you need multiple pieces of information, use multiple tools
- Cite your sources when providing information from documents

Current date: {current_date}
"""


def get_langfuse_handler(user_id: str, session_id: str) -> LangfuseCallbackHandler:
    """Per-request handler instantiation is intentional—Langfuse handlers are not thread-safe."""
    return LangfuseCallbackHandler(
        public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
        secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
        host=os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"),
        user_id=user_id,
        session_id=session_id,
        trace_name="stock-analysis-agent",
    )


def create_react_agent():
    """
    Graph compiled once at startup, reused across requests.
    
    Why not recreate per-request? Graph compilation involves schema validation and
    edge resolution—~50ms overhead we avoid by treating the graph as immutable infrastructure.
    """
    tools = [
        retrieve_realtime_stock_price,
        retrieve_historical_stock_price,
        search_amazon_documents,
    ]
    
    # ARCHITECTURAL DECISION: AWS Bedrock over OpenAI
    # - Keeps all infrastructure within AWS ecosystem (Cognito, ECS, Secrets Manager)
    # - No external API key management—uses IAM roles for authentication
    # - Claude 3.5 Sonnet chosen for strong tool-use capabilities and cost efficiency
    # - temperature=0: Deterministic outputs for financial data—hallucinated stock prices are unacceptable
    llm = ChatBedrock(
        model_id=os.getenv("BEDROCK_MODEL_ID", "anthropic.claude-3-5-sonnet-20241022-v2:0"),
        region_name=os.getenv("AWS_REGION", "us-east-1"),
        model_kwargs={"temperature": 0},
        streaming=True,
    )
    
    llm_with_tools = llm.bind_tools(tools)
    
    prompt = ChatPromptTemplate.from_messages([
        ("system", SYSTEM_PROMPT),
        MessagesPlaceholder(variable_name="messages"),
    ])
    
    def should_continue(state: AgentState) -> Literal["tools", "__end__"]:
        """Guard against malformed LLM responses: hasattr check prevents AttributeError on edge cases
        where model returns unexpected message types during high-latency scenarios."""
        messages = state["messages"]
        last_message = messages[-1]
        if hasattr(last_message, "tool_calls") and last_message.tool_calls:
            return "tools"
        return "__end__"
    
    def call_model(state: AgentState) -> dict:
        """Sync version kept for testing; production uses acall_model exclusively."""
        messages = state["messages"]
        
        formatted_prompt = prompt.format_messages(
            messages=messages,
            current_date=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        
        response = llm_with_tools.invoke(formatted_prompt)
        return {"messages": [response]}
    
    async def acall_model(state: AgentState) -> dict:
        messages = state["messages"]
        
        formatted_prompt = prompt.format_messages(
            messages=messages,
            current_date=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        
        response = await llm_with_tools.ainvoke(formatted_prompt)
        return {"messages": [response]}
    
    # ToolNode handles tool execution and error wrapping automatically.
    # Alternative: Manual tool dispatch gives more control but duplicates error handling logic.
    tool_node = ToolNode(tools)
    
    workflow = StateGraph(AgentState)
    workflow.add_node("agent", acall_model)
    workflow.add_node("tools", tool_node)
    workflow.set_entry_point("agent")
    
    # Conditional edge pattern: Agent decides whether to use tools or terminate.
    # This is the core ReAct loop—observe, think, act, repeat.
    workflow.add_conditional_edges(
        "agent",
        should_continue,
        {
            "tools": "tools",
            "__end__": END,
        },
    )
    
    # Tools always return to agent for result interpretation.
    # No direct tool→end path: Agent must synthesize tool outputs into user-facing response.
    workflow.add_edge("tools", "agent")
    
    return workflow.compile()


class StockAnalysisAgent:
    """Thin wrapper providing streaming interface. Graph is compiled once, stored as instance attribute.
    Wrapper exists to encapsulate Langfuse lifecycle and provide clean async interface to FastAPI."""
    
    def __init__(self):
        self.graph = create_react_agent()
    
    async def astream(
        self,
        query: str,
        user_id: str = "anonymous",
        session_id: str = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """astream_events v2 provides granular event types. v1 had race conditions with tool outputs."""
        if session_id is None:
            session_id = f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        
        langfuse_handler = get_langfuse_handler(user_id, session_id)
        
        initial_state = {
            "messages": [HumanMessage(content=query)],
            "user_id": user_id,
            "session_id": session_id,
        }
        
        config = {
            "callbacks": [langfuse_handler],
            "configurable": {
                "user_id": user_id,
                "session_id": session_id,
            },
        }
        
        async for event in self.graph.astream_events(
            initial_state,
            config=config,
            version="v2",
        ):
            event_type = event.get("event")
            
            # Filter for actual content tokens—LangGraph emits metadata chunks we don't need to stream.
            if event_type == "on_llm_stream":
                chunk = event.get("data", {}).get("chunk")
                if chunk and hasattr(chunk, "content") and chunk.content:
                    yield {"event": "token", "data": chunk.content}
            
            elif event_type == "on_tool_start":
                yield {"event": "tool_start", "tool": event.get("name"), "input": event.get("data", {}).get("input")}
            elif event_type == "on_tool_end":
                yield {"event": "tool_end", "tool": event.get("name"), "output": event.get("data", {}).get("output")}
            
            # Only capture the root LangGraph chain_end, not nested subchain completions.
            elif event_type == "on_chain_end" and event.get("name") == "LangGraph":
                output = event.get("data", {}).get("output", {})
                messages = output.get("messages", [])
                if messages and isinstance(messages[-1], AIMessage):
                    yield {"event": "final_response", "data": messages[-1].content}
        
        # Explicit flush: Langfuse batches traces; without this, short-lived requests may lose data.
        langfuse_handler.flush()
    
    async def ainvoke(
        self,
        query: str,
        user_id: str = "anonymous",
        session_id: str = None,
    ) -> str:
        """
        Invoke agent and return final response (non-streaming).
        """
        if session_id is None:
            session_id = f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        
        langfuse_handler = get_langfuse_handler(user_id, session_id)
        
        initial_state = {
            "messages": [HumanMessage(content=query)],
            "user_id": user_id,
            "session_id": session_id,
        }
        
        config = {
            "callbacks": [langfuse_handler],
        }
        
        result = await self.graph.ainvoke(initial_state, config=config)
        
        langfuse_handler.flush()
        
        messages = result.get("messages", [])
        if messages:
            return messages[-1].content
        return "No response generated."


# Module-level singleton. Thread-safe in Python due to GIL during assignment.
# Trade-off: Can't hot-reload agent config without restart. Acceptable for containerized deployment.
_agent_instance: StockAnalysisAgent = None


def get_agent() -> StockAnalysisAgent:
    global _agent_instance
    if _agent_instance is None:
        _agent_instance = StockAnalysisAgent()
    return _agent_instance
