"""Tests for clearly simulated bill payments and approval enforcement."""

from datetime import date

import httpx
import pytest
from httpx import ASGITransport

from app.config import settings
from app.database import get_db, init_db
from app.main import create_app
from app.seed import seed_database
from app.services.approval_service import create_pending_action
from app.tools.schemas import PayBillArgs


@pytest.fixture
async def seeded_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_payments.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    await seed_database(db_path=str(db_file), reference_date=date(2026, 11, 28))
    return str(db_file)


async def test_simulated_payment_approval_flow(seeded_db):
    # Bill #2: City Electricity Board, 185000 paise, status='due'
    queued = await create_pending_action("pay_bill", PayBillArgs(bill_id=2, amount_paise=185000))
    assert queued["status"] == "pending_approval"
    assert queued["snapshot"]["simulated"] is True
    action_id = queued["action_id"]

    # Before approval, bill must remain 'due'
    async with get_db(seeded_db) as conn:
        bill_before = await (await conn.execute("SELECT status, paid_at FROM bills WHERE id = 2")).fetchone()
    assert bill_before["status"] == "due"
    assert bill_before["paid_at"] is None

    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post(f"/api/approvals/{action_id}", json={"decision": "approve"})

    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["status"] == "paid_simulated"
    assert result["simulated"] is True
    assert "no real money" in result["notice"].lower()
    assert result["paid_at"] is not None

    async with get_db(seeded_db) as conn:
        bill_after = await (await conn.execute("SELECT status, paid_at, amount_paise FROM bills WHERE id = 2")).fetchone()
    assert bill_after["status"] == "paid_simulated"
    assert bill_after["paid_at"] is not None
    assert bill_after["amount_paise"] == 185000


async def test_payment_rejects_already_paid_mismatched_and_missing_bills(seeded_db):
    # Bill #6 is already paid_simulated in seed data
    already_paid = await create_pending_action("pay_bill", PayBillArgs(bill_id=6, amount_paise=350000))
    assert "error" in already_paid

    mismatch = await create_pending_action("pay_bill", PayBillArgs(bill_id=2, amount_paise=100))
    assert "error" in mismatch

    missing = await create_pending_action("pay_bill", PayBillArgs(bill_id=999, amount_paise=1000))
    assert "error" in missing
