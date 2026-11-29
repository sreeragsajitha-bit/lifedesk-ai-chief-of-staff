"""Tests for draft retrieval/editing, activity audit history, and PII redaction."""

from datetime import date

import httpx
import pytest
from httpx import ASGITransport

from app.config import settings
from app.database import immediate_transaction, init_db
from app.main import create_app
from app.seed import seed_database
from app.services.activity_logger import log_activity
from app.services.approval_service import create_pending_action, resolve_pending_action
from app.services.redaction import redact_pii
from app.tools.email_tools import draft_email
from app.tools.schemas import DraftEmailArgs, PayBillArgs


@pytest.fixture
async def seeded_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_activity.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    await seed_database(db_path=str(db_file), reference_date=date(2026, 11, 28))
    return str(db_file)


def test_pii_redaction_masks_emails_and_phones():
    raw = "Sent reply to arun.mehta@example.com and called +91-90000-00001 or 9876543210 about rent"
    redacted = redact_pii(raw)
    assert "arun.mehta@example.com" not in redacted
    assert "90000-00001" not in redacted
    assert "9876543210" not in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert redacted.count("[REDACTED_PHONE]") == 2

    # Must not corrupt paise amounts or ISO dates
    bill_summary = "Recorded simulated payment for bill #2 (185000 paise) on 2026-11-28 (action #3)"
    assert redact_pii(bill_summary) == bill_summary


async def test_draft_endpoints_and_activity_history_redaction(seeded_db):
    created = await draft_email(
        DraftEmailArgs(
            reply_to_email_id=1,
            body="Secret personal body text with phone +91-98765-43210 and email private@example.com",
        )
    )
    draft_id = created["draft_id"]

    # Also test log_activity redacts PII if accidentally included in a summary
    async with immediate_transaction(seeded_db) as conn:
        await log_activity(
            conn,
            action_type="tool_call",
            tool_name="read_emails",
            summary="Checked email from landlord@example.com (+91-98765-43210)",
            outcome="success",
        )

    queued = await create_pending_action("pay_bill", PayBillArgs(bill_id=2, amount_paise=185000))
    await resolve_pending_action(queued["action_id"], "approve")

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        drafts_resp = await client.get("/api/drafts")
        assert drafts_resp.status_code == 200
        assert drafts_resp.json()["total"] >= 2

        draft_detail = await client.get(f"/api/drafts/{draft_id}")
        assert draft_detail.status_code == 200
        assert draft_detail.json()["to_addr"] == "Mr. Sharma <landlord@example.com>"

        edit_draft = await client.post(
            f"/api/drafts/{draft_id}",
            json={"body": "Updated clean draft text."},
        )
        assert edit_draft.status_code == 200
        assert edit_draft.json()["body"] == "Updated clean draft text."

        act_resp = await client.get("/api/activity")
        assert act_resp.status_code == 200
        items = act_resp.json()["items"]
        assert len(items) >= 4
        for item in items:
            assert "landlord@example.com" not in item["summary_redacted"]
            assert "98765-43210" not in item["summary_redacted"]
            assert "Secret personal body text" not in item["summary_redacted"]

        # Verify data endpoints return real seeded data
        emails_resp = await client.get("/api/emails", params={"status": "unread"})
        assert emails_resp.status_code == 200
        assert emails_resp.json()["count"] == 6

        bills_resp = await client.get("/api/bills")
        assert bills_resp.status_code == 200
        assert bills_resp.json()["count"] == 6
