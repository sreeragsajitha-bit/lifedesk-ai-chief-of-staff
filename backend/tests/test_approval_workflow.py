"""Tests for persistent approval workflow, BEGIN IMMEDIATE concurrency, and snapshot immutability."""

import asyncio
import json
from datetime import date, datetime
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport

from app.config import settings
from app.database import get_db, immediate_transaction, init_db
from app.main import create_app
from app.seed import seed_database
from app.services.approval_service import create_pending_action, resolve_pending_action
from app.tools.email_tools import compute_email_snapshot_hash, draft_email, update_draft
from app.tools.schemas import CreateEventArgs, DraftEmailArgs, PayBillArgs, SendEmailArgs


@pytest.fixture
async def seeded_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_approvals.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    await seed_database(db_path=str(db_file), reference_date=date(2026, 11, 28))
    return str(db_file)


async def test_send_email_snapshot_separation_and_unchanged_approval(seeded_db):
    draft_res = await draft_email(
        DraftEmailArgs(reply_to_email_id=1, body="I confirm renewal for another 11 months.")
    )
    draft_id = draft_res["draft_id"]

    queued = await create_pending_action("send_email", SendEmailArgs(draft_id=draft_id))
    assert queued["status"] == "pending_approval"
    action_id = queued["action_id"]

    async with get_db(seeded_db) as conn:
        row = await (await conn.execute("SELECT * FROM pending_actions WHERE id = ?", (action_id,))).fetchone()

    stored_args = json.loads(row["action_args_json"])
    stored_snapshot = json.loads(row["snapshot_json"])
    assert stored_args == {"draft_id": draft_id}
    assert set(stored_snapshot.keys()) == {"to_addr", "subject", "body"}
    assert stored_snapshot["body"] == "I confirm renewal for another 11 months."
    assert row["snapshot_hash"] == compute_email_snapshot_hash(**stored_snapshot)

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        approve_resp = await client.post(f"/api/approvals/{action_id}", json={"decision": "approve"})
        assert approve_resp.status_code == 200
        body = approve_resp.json()
        assert body["status"] == "approved"
        assert body["result"]["status"] == "sent_simulated"
        assert body["result"]["simulated"] is True

        # Duplicate approval must fail with 409
        dup_resp = await client.post(f"/api/approvals/{action_id}", json={"decision": "approve"})
        assert dup_resp.status_code == 409


async def test_send_email_modified_draft_rejected_and_audit_persisted(seeded_db):
    draft_res = await draft_email(DraftEmailArgs(reply_to_email_id=1, body="Original approved body."))
    draft_id = draft_res["draft_id"]
    queued = await create_pending_action("send_email", SendEmailArgs(draft_id=draft_id))
    action_id = queued["action_id"]

    # Modify the draft after pending action creation
    await update_draft(draft_id, body="Tampered body after approval card!")

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post(f"/api/approvals/{action_id}", json={"decision": "approve"})

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "draft_modified"

    # Verify rejected status and activity log persisted (not rolled back by 409!)
    async with get_db(seeded_db) as conn:
        pa = await (await conn.execute("SELECT status, resolved_at FROM pending_actions WHERE id = ?", (action_id,))).fetchone()
        draft = await (await conn.execute("SELECT status FROM email_drafts WHERE id = ?", (draft_id,))).fetchone()
        logs = await (
            await conn.execute(
                "SELECT action_type, outcome FROM activity_log WHERE pending_action_id = ? ORDER BY id ASC",
                (action_id,),
            )
        ).fetchall()

    assert pa["status"] == "rejected"
    assert pa["resolved_at"] is not None
    assert draft["status"] == "draft"
    assert [(l["action_type"], l["outcome"]) for l in logs] == [
        ("tool_call", "pending"),
        ("approval_rejected", "rejected"),
    ]


async def test_edit_supersedes_original_and_recreates_snapshot_and_hash(seeded_db):
    d1 = await draft_email(DraftEmailArgs(reply_to_email_id=1, body="First draft body."))
    d2 = await draft_email(DraftEmailArgs(reply_to_email_id=1, body="Second revised draft body."))

    queued = await create_pending_action("send_email", SendEmailArgs(draft_id=d1["draft_id"]))
    orig_id = queued["action_id"]

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        edit_resp = await client.post(
            f"/api/approvals/{orig_id}",
            json={"decision": "edit", "modified_args": {"draft_id": d2["draft_id"]}},
        )
        assert edit_resp.status_code == 200
        edit_data = edit_resp.json()
        assert edit_data["status"] == "superseded"
        new_id = edit_data["new_action_id"]
        assert edit_data["new_status"] == "pending"

        # Superseded action cannot be approved
        sup_approve = await client.post(f"/api/approvals/{orig_id}", json={"decision": "approve"})
        assert sup_approve.status_code == 409

        # New pending action has refreshed snapshot & hash and can be approved
        detail = await client.get(f"/api/approvals/{new_id}")
        assert detail.status_code == 200
        assert detail.json()["snapshot"]["body"] == "Second revised draft body."
        assert detail.json()["snapshot_hash"] == compute_email_snapshot_hash(
            **detail.json()["snapshot"]
        )

        new_approve = await client.post(f"/api/approvals/{new_id}", json={"decision": "approve"})
        assert new_approve.status_code == 200
        assert new_approve.json()["result"]["draft_id"] == d2["draft_id"]


async def test_reject_and_validation_rules(seeded_db):
    queued = await create_pending_action("pay_bill", PayBillArgs(bill_id=2, amount_paise=185000))
    action_id = queued["action_id"]

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        # Never allow client-supplied modified_args on approve
        bad_approve = await client.post(
            f"/api/approvals/{action_id}",
            json={"decision": "approve", "modified_args": {"bill_id": 2, "amount_paise": 1}},
        )
        assert bad_approve.status_code == 422

        # Invalid decision rejected
        bad_decision = await client.post(f"/api/approvals/{action_id}", json={"decision": "bypass"})
        assert bad_decision.status_code == 422

        # Invalid modified_args on edit rejected cleanly without superseding
        bad_edit = await client.post(
            f"/api/approvals/{action_id}",
            json={"decision": "edit", "modified_args": {"bill_id": 2, "amount_paise": -5}},
        )
        assert bad_edit.status_code == 422

        # Reject action
        rej = await client.post(f"/api/approvals/{action_id}", json={"decision": "reject"})
        assert rej.status_code == 200
        assert rej.json()["status"] == "rejected"

        # Rejected action cannot be approved afterward
        reapprove = await client.post(f"/api/approvals/{action_id}", json={"decision": "approve"})
        assert reapprove.status_code == 409

        # Nonexistent action returns 404
        missing = await client.get("/api/approvals/99999")
        assert missing.status_code == 404


async def test_concurrent_approvals_serialized_with_begin_immediate(seeded_db):
    queued = await create_pending_action("pay_bill", PayBillArgs(bill_id=2, amount_paise=185000))
    action_id = queued["action_id"]

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        r1, r2 = await asyncio.gather(
            client.post(f"/api/approvals/{action_id}", json={"decision": "approve"}),
            client.post(f"/api/approvals/{action_id}", json={"decision": "approve"}),
        )

    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 409]

    async with get_db(seeded_db) as conn:
        granted_cnt = (
            await (
                await conn.execute(
                    "SELECT COUNT(*) AS cnt FROM activity_log WHERE pending_action_id = ? AND action_type = 'approval_granted'",
                    (action_id,),
                )
            ).fetchone()
        )["cnt"]
    assert granted_cnt == 1


async def test_transaction_rollback_leaves_no_misleading_success_log(seeded_db):
    queued = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Team Retro",
            start_time=datetime(2026, 12, 1, 10, 0),
            end_time=datetime(2026, 12, 1, 11, 0),
        ),
    )
    action_id = queued["action_id"]

    with patch(
        "app.services.approval_service.execute_create_event",
        new=AsyncMock(side_effect=RuntimeError("Simulated execution failure")),
    ):
        with pytest.raises(RuntimeError, match="Simulated execution failure"):
            await resolve_pending_action(action_id, "approve")

    async with get_db(seeded_db) as conn:
        pa = await (await conn.execute("SELECT status FROM pending_actions WHERE id = ?", (action_id,))).fetchone()
        success_logs = (
            await (
                await conn.execute(
                    "SELECT COUNT(*) AS cnt FROM activity_log WHERE pending_action_id = ? AND outcome = 'success'",
                    (action_id,),
                )
            ).fetchone()
        )["cnt"]

    assert pa["status"] == "pending"
    assert success_logs == 0


async def test_edit_create_event_and_pay_bill_supersede_and_require_fresh_approval(seeded_db):
    ev_queued = await create_pending_action(
        "create_event",
        CreateEventArgs(
            title="Initial Meeting",
            start_time=datetime(2026, 12, 2, 10, 0),
            end_time=datetime(2026, 12, 2, 11, 0),
        ),
    )
    ev_orig_id = ev_queued["action_id"]

    bill_queued = await create_pending_action(
        "pay_bill",
        PayBillArgs(bill_id=2, amount_paise=185000),
    )
    bill_orig_id = bill_queued["action_id"]

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        # Edit create_event
        ev_edit = await client.post(
            f"/api/approvals/{ev_orig_id}",
            json={
                "decision": "edit",
                "modified_args": {
                    "title": "Updated Meeting",
                    "start_time": "2026-12-02T14:00:00",
                    "end_time": "2026-12-02T15:00:00",
                    "location": "Room 302",
                },
            },
        )
        assert ev_edit.status_code == 200
        ev_new_id = ev_edit.json()["new_action_id"]
        assert ev_edit.json()["status"] == "superseded"
        assert ev_edit.json()["snapshot"]["title"] == "Updated Meeting"

        # Superseded event action cannot be approved or edited again
        assert (await client.post(f"/api/approvals/{ev_orig_id}", json={"decision": "approve"})).status_code == 409
        assert (
            await client.post(
                f"/api/approvals/{ev_orig_id}",
                json={
                    "decision": "edit",
                    "modified_args": {
                        "title": "Another",
                        "start_time": "2026-12-02T16:00:00",
                        "end_time": "2026-12-02T17:00:00",
                    },
                },
            )
        ).status_code == 409

        # Fresh approval on new_action_id succeeds
        ev_approve = await client.post(f"/api/approvals/{ev_new_id}", json={"decision": "approve"})
        assert ev_approve.status_code == 200
        assert ev_approve.json()["result"]["title"] == "Updated Meeting"

        # Edit pay_bill to another unpaid bill (#3: Campus Fiber Internet, 99900 paise)
        bill_edit = await client.post(
            f"/api/approvals/{bill_orig_id}",
            json={
                "decision": "edit",
                "modified_args": {"bill_id": 3, "amount_paise": 99900},
            },
        )
        assert bill_edit.status_code == 200
        bill_new_id = bill_edit.json()["new_action_id"]
        assert bill_edit.json()["status"] == "superseded"
        assert bill_edit.json()["snapshot"]["bill_id"] == 3
        assert bill_edit.json()["snapshot"]["amount_paise"] == 99900

        # Original bill #2 was never marked paid
        bill_approve = await client.post(f"/api/approvals/{bill_new_id}", json={"decision": "approve"})
        assert bill_approve.status_code == 200
        assert bill_approve.json()["result"]["bill_id"] == 3

    async with get_db(seeded_db) as conn:
        b2 = await (await conn.execute("SELECT status FROM bills WHERE id = 2")).fetchone()
        b3 = await (await conn.execute("SELECT status FROM bills WHERE id = 3")).fetchone()
    assert b2["status"] == "due"
    assert b3["status"] == "paid_simulated"
