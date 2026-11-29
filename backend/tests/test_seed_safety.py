"""Priority 0 safety tests: non-destructive startup/seeding and explicit reset gating."""

from datetime import date

import httpx
import pytest
from httpx import ASGITransport

from app.config import settings
from app.database import get_db, immediate_transaction, init_db
from app.main import create_app, lifespan
from app.seed import main as seed_cli_main
from app.seed import seed_database


@pytest.fixture
async def isolated_db(tmp_path, monkeypatch):
    """Isolated temporary SQLite database (never touches working data/lifedesk.db)."""
    db_file = tmp_path / "isolated_safety.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    return str(db_file)


async def test_startup_and_normal_seed_preserve_existing_user_data(isolated_db):
    async with immediate_transaction(isolated_db) as conn:
        await conn.execute("INSERT INTO conversations (started_at) VALUES ('2026-11-28T00:00:00Z')")
        await conn.execute(
            "INSERT INTO messages (conversation_id, role, content, tool_data_json, created_at) VALUES (1, 'user', 'Keep my chat', NULL, '2026-11-28T00:00:00Z')"
        )
        await conn.execute(
            "INSERT INTO email_drafts (reply_to_email_id, to_addr, subject, body, status, created_at) VALUES (NULL, 'friend@example.com', 'Custom Draft', 'Do not erase me', 'draft', '2026-11-28T00:00:00Z')"
        )
        await conn.execute(
            "INSERT INTO calendar_events (title, start_time, end_time, status, created_by, created_at) VALUES ('Existing Meeting', '2026-11-28T10:00:00', '2026-11-28T11:00:00', 'scheduled', 'user', '2026-11-28T00:00:00Z')"
        )
        await conn.execute(
            "INSERT INTO bills (payee, amount_paise, currency, due_date, status, category, created_at, paid_at) VALUES ('Water Board', 45000, 'INR', '2026-11-28', 'paid_simulated', 'utilities', '2026-11-28T00:00:00Z', '2026-11-28T00:01:00Z')"
        )
        await conn.execute(
            "INSERT INTO pending_actions (conversation_id, message_id, tool_name, action_summary, action_args_json, status, created_at) VALUES (1, 1, 'create_event', 'Pending test', '{\"title\": \"X\"}', 'pending', '2026-11-28T00:00:00Z')"
        )
        await conn.execute(
            "INSERT INTO activity_log (pending_action_id, action_type, tool_name, summary_redacted, outcome, created_at) VALUES (1, 'tool_call', 'create_event', 'Queued test event', 'pending', '2026-11-28T00:00:00Z')"
        )

    # Normal app lifespan startup must not erase anything.
    app = create_app()
    async with lifespan(app):
        pass

    # Normal seed_database() must populate only empty tables (user_profile, emails)
    # and preserve existing drafts, bills, events, conversations, pending_actions, and logs.
    result = await seed_database(db_path=isolated_db, reference_date=date(2026, 11, 28))
    assert result["reset_performed"] is False
    assert result["inserted_counts"]["email_drafts"] == 0
    assert result["inserted_counts"]["calendar_events"] == 0
    assert result["inserted_counts"]["bills"] == 0
    assert result["inserted_counts"]["emails"] == 13

    async with get_db(isolated_db) as conn:
        msg = await (await conn.execute("SELECT content FROM messages WHERE id = 1")).fetchone()
        draft = await (await conn.execute("SELECT subject FROM email_drafts WHERE id = 1")).fetchone()
        event = await (await conn.execute("SELECT title FROM calendar_events WHERE id = 1")).fetchone()
        bill = await (await conn.execute("SELECT payee, status FROM bills WHERE id = 1")).fetchone()
        pending = await (await conn.execute("SELECT action_summary FROM pending_actions WHERE id = 1")).fetchone()
        log = await (await conn.execute("SELECT summary_redacted FROM activity_log WHERE id = 1")).fetchone()

    assert msg["content"] == "Keep my chat"
    assert draft["subject"] == "Custom Draft"
    assert event["title"] == "Existing Meeting"
    assert bill["payee"] == "Water Board" and bill["status"] == "paid_simulated"
    assert pending["action_summary"] == "Pending test"
    assert log["summary_redacted"] == "Queued test event"


async def test_destructive_reset_blocked_via_normal_http_api(isolated_db):
    await seed_database(db_path=isolated_db, reference_date=date(2026, 11, 28))
    async with immediate_transaction(isolated_db) as conn:
        await conn.execute("INSERT INTO conversations (started_at) VALUES ('2026-11-28T00:00:00Z')")

    assert settings.ENABLE_DEV_SEED_ENDPOINT is False
    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp_empty = await client.post("/api/seed")
        resp_reset = await client.post("/api/seed", json={"reset": True, "force": True})

    assert resp_empty.status_code == 404
    assert resp_reset.status_code == 404

    async with get_db(isolated_db) as conn:
        conv_cnt = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM conversations")).fetchone())["cnt"]
    assert conv_cnt == 1


async def test_explicit_reset_requires_force_and_works_on_isolated_temp_db(isolated_db):
    async with immediate_transaction(isolated_db) as conn:
        await conn.execute("INSERT INTO conversations (started_at) VALUES ('2026-11-28T00:00:00Z')")

    # Calling reset=True without force=True must fail safely and preserve data.
    with pytest.raises(ValueError, match="force=True"):
        await seed_database(db_path=isolated_db, reset=True, force=False)

    # CLI --reset without --force must refuse with exit code 2.
    assert seed_cli_main(["--reset"]) == 2

    async with get_db(isolated_db) as conn:
        conv_cnt = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM conversations")).fetchone())["cnt"]
    assert conv_cnt == 1

    # Explicit reset=True, force=True on isolated temp DB resets and re-seeds cleanly.
    reset_res = await seed_database(
        db_path=isolated_db,
        reference_date=date(2026, 11, 28),
        reset=True,
        force=True,
    )
    assert reset_res["reset_performed"] is True
    async with get_db(isolated_db) as conn:
        conv_cnt_after = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM conversations")).fetchone())["cnt"]
        email_cnt_after = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM emails")).fetchone())["cnt"]
    assert conv_cnt_after == 0
    assert email_cnt_after == 13
