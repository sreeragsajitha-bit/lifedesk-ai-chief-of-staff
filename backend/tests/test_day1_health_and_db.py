"""Day 1 automated tests: SQLite schema, concurrency, health endpoint, and CORS."""

import asyncio
from unittest.mock import patch

import httpx
import pytest
from httpx import ASGITransport

from app.config import settings
from app.database import get_db, immediate_transaction, init_db
from app.main import create_app


@pytest.fixture
async def temp_db(tmp_path, monkeypatch):
    """Create an isolated temporary SQLite database for each test."""
    db_file = tmp_path / "test_lifedesk.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    return str(db_file)


async def test_schema_tables_and_indexes_created(temp_db):
    expected_tables = {
        "user_profile",
        "emails",
        "email_drafts",
        "calendar_events",
        "bills",
        "conversations",
        "messages",
        "pending_actions",
        "activity_log",
    }
    expected_indexes = {
        "idx_emails_status",
        "idx_emails_category",
        "idx_events_time",
        "idx_bills_status",
        "idx_bills_due",
        "idx_pending_status",
        "idx_messages_conv",
        "idx_activity_time",
    }

    async with get_db(temp_db) as conn:
        rows = await (
            await conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ).fetchall()
        actual_tables = {row["name"] for row in rows}
        assert expected_tables.issubset(actual_tables)

        idx_rows = await (
            await conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
            )
        ).fetchall()
        actual_indexes = {row["name"] for row in idx_rows}
        assert expected_indexes.issubset(actual_indexes)


async def test_sqlite_pragmas_configured(temp_db):
    async with get_db(temp_db) as conn:
        journal = (await (await conn.execute("PRAGMA journal_mode")).fetchone())[0]
        timeout = (await (await conn.execute("PRAGMA busy_timeout")).fetchone())[0]
        fk = (await (await conn.execute("PRAGMA foreign_keys")).fetchone())[0]

        assert journal.lower() == "wal"
        assert timeout == settings.SQLITE_BUSY_TIMEOUT_MS
        assert fk == 1


async def test_immediate_transaction_rollback_on_error(temp_db):
    with pytest.raises(RuntimeError, match="forced error"):
        async with immediate_transaction(temp_db) as conn:
            await conn.execute(
                "INSERT INTO conversations (started_at) VALUES (?)",
                ("2026-11-27T00:00:00Z",),
            )
            raise RuntimeError("forced error")

    async with get_db(temp_db) as conn:
        row = await (await conn.execute("SELECT COUNT(*) AS cnt FROM conversations")).fetchone()
        assert row["cnt"] == 0


async def test_immediate_transaction_concurrent_writers_serialized(temp_db):
    async with immediate_transaction(temp_db) as conn:
        await conn.execute(
            """
            INSERT INTO bills (payee, amount_paise, currency, due_date, status, category, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("City Electric", 185000, "INR", "2026-11-28", "due", "utilities", "2026-11-27T00:00:00Z"),
        )

    async def try_mark_paid() -> bool:
        async with immediate_transaction(temp_db) as conn:
            row = await (await conn.execute("SELECT status FROM bills WHERE id = 1")).fetchone()
            if row["status"] != "due":
                return False
            await asyncio.sleep(0.05)
            await conn.execute("UPDATE bills SET status = 'paid_simulated' WHERE id = 1")
            return True

    results = await asyncio.gather(try_mark_paid(), try_mark_paid())
    assert sorted(results) == [False, True]


def _mock_async_client(response=None, error=None):
    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url):
            if error is not None:
                raise error
            return response

    return _MockClient


async def test_health_endpoint_ok_when_ollama_available(temp_db):
    mock_response = httpx.Response(
        200,
        json={"models": [{"name": "qwen3:8b"}]},
        request=httpx.Request("GET", "http://127.0.0.1:11434/api/tags"),
    )

    with patch("app.routes.health.AsyncClient", new=_mock_async_client(response=mock_response)):
        app = create_app()
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            resp = await client.get("/api/health")

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["db"] is True
    assert data["ollama"] is True
    assert data["details"]["database"]["connected"] is True
    assert data["details"]["ollama"]["model_available"] is True


async def test_health_endpoint_degraded_when_model_missing(temp_db):
    mock_response = httpx.Response(
        200,
        json={"models": [{"name": "llama3:8b"}]},
        request=httpx.Request("GET", "http://127.0.0.1:11434/api/tags"),
    )

    with patch("app.routes.health.AsyncClient", new=_mock_async_client(response=mock_response)):
        app = create_app()
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            resp = await client.get("/api/health")

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    assert data["db"] is True
    assert data["ollama"] is True
    assert data["details"]["ollama"]["model_available"] is False


async def test_health_endpoint_degraded_when_ollama_unreachable(temp_db):
    with patch(
        "app.routes.health.AsyncClient",
        new=_mock_async_client(error=httpx.ConnectError("connection refused")),
    ):
        app = create_app()
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            resp = await client.get("/api/health")

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    assert data["db"] is True
    assert data["ollama"] is False
    assert data["details"]["ollama"]["reachable"] is False


async def test_cors_and_local_bind_config(temp_db):
    assert settings.HOST == "127.0.0.1"

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        allowed_preflight = await client.options(
            "/api/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert allowed_preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"

        disallowed_preflight = await client.options(
            "/api/health",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in disallowed_preflight.headers
