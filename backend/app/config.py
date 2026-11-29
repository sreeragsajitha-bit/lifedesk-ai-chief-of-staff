"""Application configuration for LifeDesk backend."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "lifedesk.db"


class Settings:
    """Local-only runtime settings for LifeDesk."""

    HOST: str = "127.0.0.1"
    PORT: int = int(os.getenv("LIFEDESK_PORT", "8000"))

    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    CORS_METHODS: list[str] = ["GET", "POST"]
    CORS_HEADERS: list[str] = ["Content-Type"]

    DB_PATH: str = os.getenv("LIFEDESK_DB_PATH", str(DEFAULT_DB_PATH))
    SQLITE_BUSY_TIMEOUT_MS: int = int(os.getenv("LIFEDESK_BUSY_TIMEOUT_MS", "5000"))
    ENABLE_DEV_SEED_ENDPOINT: bool = (
        os.getenv("LIFEDESK_ENABLE_DEV_SEED", "").strip().lower() == "true"
    )

    OLLAMA_BASE_URL: str = os.getenv("LIFEDESK_OLLAMA_URL", "http://127.0.0.1:11434")
    OLLAMA_MODEL: str = os.getenv("LIFEDESK_OLLAMA_MODEL", "qwen3:8b")
    OLLAMA_HEALTH_TIMEOUT_SEC: float = 2.0


settings = Settings()
