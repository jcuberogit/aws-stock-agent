"""
Application configuration settings.
Loads from environment variables with sensible defaults.
"""

import os
from functools import lru_cache
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    app_name: str = "AWS Agentcore Stock Agent"
    app_version: str = "1.0.0"
    debug: bool = Field(default=False, env="DEBUG")
    
    aws_region: str = Field(default="us-east-1", env="AWS_REGION")
    cognito_user_pool_id: str = Field(default="", env="COGNITO_USER_POOL_ID")
    cognito_app_client_id: str = Field(default="", env="COGNITO_APP_CLIENT_ID")
    
    openai_api_key: str = Field(default="", env="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4-turbo-preview", env="OPENAI_MODEL")
    
    langfuse_public_key: str = Field(default="", env="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: str = Field(default="", env="LANGFUSE_SECRET_KEY")
    langfuse_host: str = Field(default="https://cloud.langfuse.com", env="LANGFUSE_HOST")
    
    docs_dir: str = Field(default="docs", env="DOCS_DIR")
    vector_store_path: str = Field(default="vector_store", env="VECTOR_STORE_PATH")
    
    host: str = Field(default="0.0.0.0", env="HOST")
    port: int = Field(default=8000, env="PORT")
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
