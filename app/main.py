"""
FastAPI Application for AWS Agentcore Stock Analysis Agent.
Provides streaming endpoints for stock price queries and document retrieval.
"""

import os
import json
from typing import Optional
from datetime import datetime

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.config import get_settings, Settings
from app.auth.cognito import get_current_user, get_optional_user, CognitoUser
from app.agent.react_agent import get_agent, StockAnalysisAgent


app = FastAPI(
    title="AWS Agentcore Stock Agent",
    description="AI Agent for real-time and historical stock price analysis with Amazon financial document retrieval",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class QueryRequest(BaseModel):
    """Request model for agent queries."""
    query: str = Field(..., description="The question or query for the agent")
    session_id: Optional[str] = Field(None, description="Optional session ID for conversation tracking")


class QueryResponse(BaseModel):
    """Response model for non-streaming queries."""
    response: str
    user_id: str
    session_id: str
    timestamp: str


class HealthResponse(BaseModel):
    """Health check response."""
    status: str
    timestamp: str
    version: str


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check(settings: Settings = Depends(get_settings)):
    """Health check endpoint."""
    return HealthResponse(
        status="healthy",
        timestamp=datetime.now().isoformat(),
        version=settings.app_version,
    )


@app.post("/query", response_model=QueryResponse, tags=["Agent"])
async def query_agent(
    request: QueryRequest,
    user: CognitoUser = Depends(get_current_user),
    agent: StockAnalysisAgent = Depends(get_agent),
):
    """
    Query the stock analysis agent (non-streaming).
    
    Requires Cognito authentication.
    Returns the complete response after agent processing.
    """
    session_id = request.session_id or f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    
    try:
        response = await agent.ainvoke(
            query=request.query,
            user_id=user.sub,
            session_id=session_id,
        )
        
        return QueryResponse(
            response=response,
            user_id=user.sub,
            session_id=session_id,
            timestamp=datetime.now().isoformat(),
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Agent error: {str(e)}",
        )


@app.post("/query/stream", tags=["Agent"])
async def query_agent_stream(
    request: QueryRequest,
    user: CognitoUser = Depends(get_current_user),
    agent: StockAnalysisAgent = Depends(get_agent),
):
    """
    Query the stock analysis agent with streaming response.
    
    Requires Cognito authentication.
    Streams Server-Sent Events (SSE) with agent progress and tokens.
    
    Event types:
    - token: Individual token from LLM response
    - tool_start: Tool execution started
    - tool_end: Tool execution completed
    - final_response: Complete response
    - error: Error occurred
    """
    session_id = request.session_id or f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    
    async def event_generator():
        try:
            async for event in agent.astream(
                query=request.query,
                user_id=user.sub,
                session_id=session_id,
            ):
                event_data = json.dumps(event)
                yield f"data: {event_data}\n\n"
            
            yield f"data: {json.dumps({'event': 'done'})}\n\n"
            
        except Exception as e:
            error_event = json.dumps({
                "event": "error",
                "data": str(e),
            })
            yield f"data: {error_event}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/user/me", tags=["User"])
async def get_user_info(user: CognitoUser = Depends(get_current_user)):
    """Get current authenticated user information."""
    return {
        "sub": user.sub,
        "email": user.email,
        "username": user.username,
        "groups": user.groups,
    }


if __name__ == "__main__":
    import uvicorn
    
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
    )
