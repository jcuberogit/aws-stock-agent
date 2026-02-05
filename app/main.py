"""
FastAPI Application Entry Point.

DESIGN DECISIONS:
- FastAPI over Flask: Native async support essential for streaming SSE without blocking workers.
- Dependency injection via Depends(): Enables clean testing and swappable auth in dev vs prod.
- Single agent instance (singleton): Avoids graph recompilation overhead (~50ms) per request.

SECURITY CONSIDERATIONS:
- All mutation endpoints require Cognito JWT validation.
- CORS is permissive here; tighten allow_origins in production behind API Gateway.
- User sub (not email) used as identifier—emails can change, sub is immutable.
"""

import os
import json
import logging
from typing import Optional
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Configure logging for internal error tracking (Rule 5: Fail-Safe Defaults)
logger = logging.getLogger(__name__)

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

# SECURITY (Rule 1): CORS restricted to configured origins only.
# Default allows localhost for development; production should set ALLOWED_ORIGINS env var.
# This prevents cross-origin attacks from unauthorized domains.
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080").split(","),
    allow_credentials=True,
    allow_methods=["GET", "POST"],  # Least privilege: only methods we actually use
    allow_headers=["Authorization", "Content-Type"],  # Only required headers
)


class QueryRequest(BaseModel):
    """SECURITY (Rule 3): Zero-trust input validation with strict patterns."""
    query: str = Field(
        ..., 
        min_length=1, 
        max_length=4000,
        pattern=r'^[^<>{}\[\]\\]*$',  # Block HTML/script injection patterns
        description="User query - validated against injection patterns"
    )
    session_id: Optional[str] = Field(
        None, 
        max_length=100,
        pattern=r'^[a-zA-Z0-9_-]*$',  # Alphanumeric, underscore, hyphen only
        description="Session identifier - alphanumeric only for security"
    )


class QueryResponse(BaseModel):
    response: str
    user_id: str
    session_id: str
    timestamp: str


class HealthResponse(BaseModel):
    status: str
    timestamp: str
    version: str


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check(settings: Settings = Depends(get_settings)):
    """ALB health check target. No auth required—must respond even during Cognito outages."""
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
    """Non-streaming endpoint for clients that don't support SSE (e.g., simple curl, some SDKs)."""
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
        # SECURITY (Rule 5): Log full error internally, return generic message externally.
        # This prevents information leakage while maintaining debuggability.
        logger.error(f"Agent error for user {user.sub}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="An internal error occurred while processing your request. Please try again.",
        )


@app.post("/query/stream", tags=["Agent"])
async def query_agent_stream(
    request: QueryRequest,
    user: CognitoUser = Depends(get_current_user),
    agent: StockAnalysisAgent = Depends(get_agent),
):
    """SSE streaming endpoint. Preferred for UX—users see tokens as they generate."""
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
            # SECURITY (Rule 5): Never expose internal error details to clients.
            # Full stack trace logged server-side for debugging.
            logger.error(f"Streaming error for user {user.sub}: {str(e)}", exc_info=True)
            error_event = json.dumps({
                "event": "error",
                "data": "An error occurred while processing your request.",
            })
            yield f"data: {error_event}\n\n"
    
    # X-Accel-Buffering: no — Critical for nginx/ALB. Without this, proxy buffers
    # the entire response before forwarding, defeating the purpose of streaming.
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
    """Token introspection endpoint. Useful for clients to verify auth state."""
    return {
        "sub": user.sub,
        "email": user.email,
        "username": user.username,
        "groups": user.groups,
    }


# Direct execution for local dev only. Production uses: uvicorn app.main:app
if __name__ == "__main__":
    import uvicorn
    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=settings.debug)
