from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.model_assets import EMBEDDING_ID


# Resolve the project root independently of the terminal's working directory.
PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_name: str = "AURA"
    environment: str = "development"

    database_url: str = (
        "postgresql+psycopg://aura:aura_dev_password@localhost:5433/aura"
    )

    qdrant_url: str = "http://localhost:6333"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:3b"

    embedding_model: str = EMBEDDING_ID
    model_assets_dir: Path | None = None
    managed_startup: bool = False

    development_user_email: str = "developer@aura.local"
    development_user_name: str = "AURA Developer"
    development_workspace_name: str = "AURA Development Workspace"

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
