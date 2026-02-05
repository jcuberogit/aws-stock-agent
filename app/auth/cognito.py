"""
AWS Cognito Authentication Module.
Handles user authentication and JWT token validation for the FastAPI application.
"""

import os
import logging
from typing import Optional
from functools import lru_cache
import httpx
from jose import jwt, jwk, JWTError

# SECURITY (Rule 5): Internal logging for auth failures without exposing details to clients
logger = logging.getLogger(__name__)
from jose.utils import base64url_decode
from fastapi import HTTPException, Security, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel


class CognitoSettings(BaseModel):
    """Cognito configuration settings."""
    region: str = os.getenv("AWS_REGION", "us-east-1")
    user_pool_id: str = os.getenv("COGNITO_USER_POOL_ID", "")
    app_client_id: str = os.getenv("COGNITO_APP_CLIENT_ID", "")
    
    @property
    def jwks_url(self) -> str:
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool_id}/.well-known/jwks.json"
    
    @property
    def issuer(self) -> str:
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool_id}"


class CognitoUser(BaseModel):
    """Authenticated user information from Cognito token."""
    sub: str
    email: Optional[str] = None
    username: Optional[str] = None
    groups: list[str] = []
    token_use: str = "access"


class CognitoAuth:
    """Cognito JWT authentication handler."""
    
    def __init__(self, settings: CognitoSettings = None):
        self.settings = settings or CognitoSettings()
        self._jwks: Optional[dict] = None
    
    async def _get_jwks(self) -> dict:
        """Fetch and cache JWKS from Cognito."""
        if self._jwks is None:
            async with httpx.AsyncClient() as client:
                response = await client.get(self.settings.jwks_url)
                response.raise_for_status()
                self._jwks = response.json()
        return self._jwks
    
    def _get_public_key(self, token: str, jwks: dict) -> Optional[dict]:
        """Extract public key from JWKS matching the token's kid."""
        try:
            headers = jwt.get_unverified_headers(token)
            kid = headers.get("kid")
            
            for key in jwks.get("keys", []):
                if key.get("kid") == kid:
                    return key
            return None
        except JWTError:
            return None
    
    async def verify_token(self, token: str) -> CognitoUser:
        """
        Verify a Cognito JWT token and extract user information.
        
        Args:
            token: JWT access or ID token from Cognito
            
        Returns:
            CognitoUser with verified claims
            
        Raises:
            HTTPException: If token is invalid or expired
        """
        try:
            jwks = await self._get_jwks()
            public_key = self._get_public_key(token, jwks)
            
            if not public_key:
                raise HTTPException(
                    status_code=401,
                    detail="Unable to find appropriate key",
                )
            
            claims = jwt.decode(
                token,
                public_key,
                algorithms=["RS256"],
                audience=self.settings.app_client_id,
                issuer=self.settings.issuer,
                options={
                    "verify_aud": True,
                    "verify_iss": True,
                    "verify_exp": True,
                },
            )
            
            return CognitoUser(
                sub=claims.get("sub"),
                email=claims.get("email"),
                username=claims.get("cognito:username") or claims.get("username"),
                groups=claims.get("cognito:groups", []),
                token_use=claims.get("token_use", "access"),
            )
            
        except JWTError as e:
            # SECURITY (Rule 5): Log specific JWT error internally for debugging,
            # but return generic message to prevent token structure leakage
            logger.warning(f"JWT validation failed: {str(e)}")
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired authentication token.",
            )
        except httpx.HTTPError as e:
            # SECURITY (Rule 5): Log network error internally, generic message externally
            logger.error(f"JWKS fetch failed: {str(e)}", exc_info=True)
            raise HTTPException(
                status_code=503,
                detail="Authentication service temporarily unavailable. Please try again.",
            )


security = HTTPBearer(auto_error=False)


@lru_cache()
def get_cognito_auth() -> CognitoAuth:
    """Get singleton CognitoAuth instance."""
    return CognitoAuth()


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Security(security),
    auth: CognitoAuth = Depends(get_cognito_auth),
) -> CognitoUser:
    """
    FastAPI dependency to get authenticated user from request.
    
    Usage:
        @app.get("/protected")
        async def protected_route(user: CognitoUser = Depends(get_current_user)):
            return {"user": user.sub}
    """
    # LOCAL DEV: Skip auth when SKIP_AUTH=true (for testing without Cognito)
    if os.getenv("SKIP_AUTH", "false").lower() == "true":
        return CognitoUser(
            sub="local-dev-user",
            email="dev@localhost",
            username="local-dev",
            groups=[],
            token_use="access",
        )
    
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Authorization header missing",
        )
    
    return await auth.verify_token(credentials.credentials)


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials = Security(security),
    auth: CognitoAuth = Depends(get_cognito_auth),
) -> Optional[CognitoUser]:
    """
    FastAPI dependency to optionally get authenticated user.
    Returns None if no valid token provided (for endpoints that support both auth and anon).
    """
    if not credentials:
        return None
    
    try:
        return await auth.verify_token(credentials.credentials)
    except HTTPException:
        return None
