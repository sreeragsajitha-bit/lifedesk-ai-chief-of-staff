"""Health check endpoint verifying local SQLite DB and Ollama availability."""

from fastapi import APIRouter
from httpx import AsyncClient

from app.config import settings
from app.database import get_db

router = APIRouter(tags=["health"])


async def check_database(db_path: str | None = None) -> dict:
    """Verify SQLite connectivity, WAL mode, busy_timeout, and schema presence."""
    try:
        async with get_db(db_path=db_path) as conn:
            cursor = await conn.execute("SELECT 1")
            await cursor.fetchone()

            journal_row = await (await conn.execute("PRAGMA journal_mode")).fetchone()
            timeout_row = await (await conn.execute("PRAGMA busy_timeout")).fetchone()
            tables_cursor = await conn.execute(
                "SELECT COUNT(*) AS cnt FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
            tables_row = await tables_cursor.fetchone()

            return {
                "connected": True,
                "journal_mode": journal_row[0] if journal_row else None,
                "busy_timeout_ms": timeout_row[0] if timeout_row else None,
                "table_count": tables_row["cnt"] if tables_row else 0,
                "error": None,
            }
    except Exception as exc:
        return {
            "connected": False,
            "journal_mode": None,
            "busy_timeout_ms": None,
            "table_count": 0,
            "error": str(exc) or type(exc).__name__,
        }


async def check_ollama() -> dict:
    """Verify local Ollama daemon reachability and target model availability."""
    url = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/tags"
    try:
        async with AsyncClient(timeout=settings.OLLAMA_HEALTH_TIMEOUT_SEC) as client:
            response = await client.get(url)
            response.raise_for_status()
            payload = response.json()

        models = [m.get("name", "") for m in payload.get("models", [])]
        target = settings.OLLAMA_MODEL
        model_available = any(
            name == target or name.startswith(f"{target}:") for name in models
        )
        return {
            "reachable": True,
            "base_url": settings.OLLAMA_BASE_URL,
            "model": target,
            "model_available": model_available,
            "error": None,
        }
    except Exception as exc:
        return {
            "reachable": False,
            "base_url": settings.OLLAMA_BASE_URL,
            "model": settings.OLLAMA_MODEL,
            "model_available": False,
            "error": str(exc) or type(exc).__name__,
        }


@router.get("/api/health")
async def health_check() -> dict:
    """Return local database and Ollama health status."""
    db_info = await check_database()
    ollama_info = await check_ollama()

    db_ok = db_info["connected"]
    ollama_ok = ollama_info["reachable"]
    status = "ok" if (db_ok and ollama_info["reachable"] and ollama_info["model_available"]) else "degraded"

    return {
        "status": status,
        "db": db_ok,
        "ollama": ollama_ok,
        "details": {
            "database": db_info,
            "ollama": ollama_info,
        },
    }
