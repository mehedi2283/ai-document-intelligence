import os
from dataclasses import dataclass

DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "openai": "gpt-4o"}


def _provider() -> str:
    """LLM_PROVIDER wins; otherwise whichever API key is set; otherwise the offline regex extractor."""
    explicit = os.getenv("LLM_PROVIDER", "").strip().lower()
    if explicit:
        if explicit not in ("anthropic", "openai", "none"):
            raise ValueError(f"LLM_PROVIDER must be anthropic, openai or none, got {explicit!r}")
        return explicit
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    return "openai" if os.getenv("OPENAI_API_KEY") else "none"


_PROVIDER = _provider()


@dataclass
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql+psycopg://docintel:docintel@localhost:5432/docintel")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    upload_dir: str = os.getenv("UPLOAD_DIR", "/data/uploads")
    model_cache: str = os.getenv("MODEL_CACHE", "/data/models")
    api_key: str = os.getenv("API_KEY", "")  # empty = auth disabled (local dev only)
    max_upload_mb: int = int(os.getenv("MAX_UPLOAD_MB", "200"))
    llm_provider: str = _PROVIDER  # anthropic | openai | none (regex baseline)
    llm_model: str = os.getenv("LLM_MODEL") or DEFAULT_MODELS.get(_PROVIDER, "")
    cors_origins: str = os.getenv("CORS_ORIGINS", "http://localhost:3000")


settings = Settings()
