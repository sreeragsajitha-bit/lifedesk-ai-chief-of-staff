"""Tests for two-phase calendar conflict detection and approval-time rejection persistence."""

from datetime import date, datetime

import httpx
import pytest
from httpx import ASGITransport

from app.config import settings
from app.database import get_db, immediate_transaction, init_db
from app.main import create_app
from app.seed import seed_database
from app.services.approval_service import create_pending_action
from app.tools.schemas import CreateEventArgs


@pytest.fixture
async def seeded_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_conflicts.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    await seed_database(db_path=str(db_file), reference_date=date(2026, 11, 28))
    return str(db_file)


async def test_conflict_detection_at_creation_exact_partial_adjacent_and_cancelled(seeded_db):
    # Seeded on 2026-11-28: 09:30-11:00 Lecture, 14:00-15:00 Project Sync
    # Seeded on 2026-11-29: 16:00-17:00 Dentist, 18:00-19:00 Cancelled Club Meetup

    # Exact overlap -> conflict_detected, no pending action
    exact = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Overlap Exact",
            start_time=datetime(2026, 11, 28, 9, 30),
            end_time=datetime(2026, 11, 28, 11, 0),
        ),
    )
    assert exact["status"] == "conflict_detected"
    assert len(exact["conflicts"]) == 1

    # Partial overlap -> conflict_detected
    partial = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Overlap Partial",
            start_time=datetime(2026, 11, 28, 10, 30),
            end_time=datetime(2026, 11, 28, 11, 30),
        ),
    )
    assert partial["status"] == "conflict_detected"

    # Adjacent event (starts at 11:00 when lecture ends at 11:00) -> allowed!
    adjacent = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Adjacent Coffee",
            start_time=datetime(2026, 11, 28, 11, 0),
            end_time=datetime(2026, 11, 28, 12, 0),
        ),
    )
    assert adjacent["status"] == "pending_approval"

    # Overlaps only a cancelled event (2026-11-29 18:00-19:00) -> allowed!
    over_cancelled = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Evening Study",
            start_time=datetime(2026, 11, 29, 18, 0),
            end_time=datetime(2026, 11, 29, 19, 0),
        ),
    )
    assert over_cancelled["status"] == "pending_approval"


async def test_calendar_conflict_recheck_at_approval_persists_rejection_after_409(seeded_db):
    # Create pending event for an open slot
    queued = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Advisor 1-on-1",
            start_time=datetime(2026, 11, 30, 15, 0),
            end_time=datetime(2026, 11, 30, 16, 0),
            location="Room 101",
        ),
    )
    assert queued["status"] == "pending_approval"
    action_id = queued["action_id"]

    # Insert a conflicting scheduled event while the action is pending
    async with immediate_transaction(seeded_db) as conn:
        await conn.execute(
            """
            INSERT INTO calendar_events (title, start_time, end_time, status, created_by, created_at)
            VALUES ('Unexpected Lab Viva', '2026-11-30T15:30:00', '2026-11-30T16:30:00', 'scheduled', 'user', '2026-11-28T09:00:00Z')
            """
        )

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        detail = await client.get(f"/api/approvals/{action_id}")
        assert detail.status_code == 200
        assert len(detail.json()["current_conflicts"]) == 1

        resp = await client.post(f"/api/approvals/{action_id}", json={"decision": "approve"})

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "new_conflict"
    assert len(resp.json()["detail"]["conflicts"]) == 1

    # Verify rejected status & audit log persisted (not rolled back!)
    async with get_db(seeded_db) as conn:
        pa = await (await conn.execute("SELECT status FROM pending_actions WHERE id = ?", (action_id,))).fetchone()
        logs = await (
            await conn.execute(
                "SELECT action_type, outcome FROM activity_log WHERE pending_action_id = ? ORDER BY id ASC",
                (action_id,),
            )
        ).fetchall()
        ev_cnt = (
            await (
                await conn.execute(
                    "SELECT COUNT(*) AS cnt FROM calendar_events WHERE title = 'Advisor 1-on-1'"
                )
            ).fetchone()
        )["cnt"]

    assert pa["status"] == "rejected"
    assert ev_cnt == 0
    assert [(l["action_type"], l["outcome"]) for l in logs] == [
        ("tool_call", "pending"),
        ("approval_rejected", "rejected"),
    ]


async def test_create_event_approval_succeeds_when_no_new_conflict(seeded_db):
    queued = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Hackathon Demo Practice",
            start_time=datetime(2026, 12, 2, 17, 0),
            end_time=datetime(2026, 12, 2, 18, 0),
            location="Dorm Common Room",
        ),
    )
    action_id = queued["action_id"]

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post(f"/api/approvals/{action_id}", json={"decision": "approve"})

    assert resp.status_code == 200
    assert resp.json()["result"]["status"] == "scheduled"
    assert resp.json()["result"]["title"] == "Hackathon Demo Practice"

    async with get_db(seeded_db) as conn:
        ev = await (
            await conn.execute(
                "SELECT title, created_by, status FROM calendar_events WHERE title = 'Hackathon Demo Practice'"
            )
        ).fetchone()
    assert ev is not None
    assert ev["created_by"] == "agent"
    assert ev["status"] == "scheduled"
