"""
LangGraph ReAct Agent for Stock Analysis.
Implements a ReAct-style agent with tool use for stock price retrieval and document search.
"""

import os
from typing import Annotated, Sequence, TypedDict, Literal, AsyncIterator, Any
from datetime import datetime

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langgraph.graph import StateGraph, END
from langgraph.prebuilt import ToolNode
from langgraph.graph.message import add_messages
from langfuse.callback import CallbackHandler as LangfuseCallbackHandler

from app.tools.stock_tools import retrieve_realtime_stock_price, retrieve_historical_stock_price
from app.knowledge_base.document_retriever import search_amazon_documents


class AgentState(TypedDict):
    """State schema for the ReAct agent."""
    messages: Annotated[Sequence[BaseMessage], add_messages]
    user_id: str
    session_id: str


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
    """Create a Langfuse callback handler for observability."""
    return LangfuseCallbackHandler(
        public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
        secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
        host=os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"),
        user_id=user_id,
        session_id=session_id,
        trace_name="stock-analysis-agent",
    )


def create_react_agent():
    """Create a LangGraph ReAct agent with stock and document tools."""
    
    tools = [
        retrieve_realtime_stock_price,
        retrieve_historical_stock_price,
        search_amazon_documents,
    ]
    
    llm = ChatOpenAI(
        model=os.getenv("OPENAI_MODEL", "gpt-4-turbo-preview"),
        temperature=0,
        streaming=True,
    )
    
    llm_with_tools = llm.bind_tools(tools)
    
    prompt = ChatPromptTemplate.from_messages([
        ("system", SYSTEM_PROMPT),
        MessagesPlaceholder(variable_name="messages"),
    ])
    
    def should_continue(state: AgentState) -> Literal["tools", "__end__"]:
        """Determine if we should continue to tools or end."""
        messages = state["messages"]
        last_message = messages[-1]
        
        if hasattr(last_message, "tool_calls") and last_message.tool_calls:
            return "tools"
        return "__end__"
    
    def call_model(state: AgentState) -> dict:
        """Call the LLM with the current state."""
        messages = state["messages"]
        
        formatted_prompt = prompt.format_messages(
            messages=messages,
            current_date=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        
        response = llm_with_tools.invoke(formatted_prompt)
        return {"messages": [response]}
    
    async def acall_model(state: AgentState) -> dict:
        """Async call the LLM with the current state."""
        messages = state["messages"]
        
        formatted_prompt = prompt.format_messages(
            messages=messages,
            current_date=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        
        response = await llm_with_tools.ainvoke(formatted_prompt)
        return {"messages": [response]}
    
    tool_node = ToolNode(tools)
    
    workflow = StateGraph(AgentState)
    
    workflow.add_node("agent", acall_model)
    workflow.add_node("tools", tool_node)
    
    workflow.set_entry_point("agent")
    
    workflow.add_conditional_edges(
        "agent",
        should_continue,
        {
            "tools": "tools",
            "__end__": END,
        },
    )
    
    workflow.add_edge("tools", "agent")
    
    graph = workflow.compile()
    
    return graph


class StockAnalysisAgent:
    """Wrapper class for the stock analysis agent with streaming support."""
    
    def __init__(self):
        self.graph = create_react_agent()
    
    async def astream(
        self,
        query: str,
        user_id: str = "anonymous",
        session_id: str = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """
        Stream agent responses for a given query.
        
        Yields events including:
        - on_llm_start: LLM invocation started
        - on_llm_stream: Token streamed from LLM
        - on_llm_end: LLM invocation completed
        - on_tool_start: Tool execution started
        - on_tool_end: Tool execution completed
        - on_chain_end: Agent completed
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
            
            if event_type == "on_llm_stream":
                chunk = event.get("data", {}).get("chunk")
                if chunk and hasattr(chunk, "content") and chunk.content:
                    yield {
                        "event": "token",
                        "data": chunk.content,
                    }
            
            elif event_type == "on_tool_start":
                yield {
                    "event": "tool_start",
                    "tool": event.get("name"),
                    "input": event.get("data", {}).get("input"),
                }
            
            elif event_type == "on_tool_end":
                yield {
                    "event": "tool_end",
                    "tool": event.get("name"),
                    "output": event.get("data", {}).get("output"),
                }
            
            elif event_type == "on_chain_end":
                if event.get("name") == "LangGraph":
                    output = event.get("data", {}).get("output", {})
                    messages = output.get("messages", [])
                    if messages:
                        final_message = messages[-1]
                        if isinstance(final_message, AIMessage):
                            yield {
                                "event": "final_response",
                                "data": final_message.content,
                            }
        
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


_agent_instance: StockAnalysisAgent = None


def get_agent() -> StockAnalysisAgent:
    """Get or create the singleton agent instance."""
    global _agent_instance
    if _agent_instance is None:
        _agent_instance = StockAnalysisAgent()
    return _agent_instance
