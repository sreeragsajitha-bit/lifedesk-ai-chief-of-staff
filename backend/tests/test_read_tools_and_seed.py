"""Day 4 automated tests for real SQLite read tools, seed script, and registry integration."""

from datetime import date

import httpx
import pytest
from httpx import ASGITransport

from app.agent.engine import AgentEngine, OllamaChatClient
from app.config import settings
from app.database import get_db, init_db
from app.main import create_app
from app.seed import seed_database
from app.tools.bill_tools import list_bills
from app.tools.briefing_tools import get_daily_briefing
from app.tools.calendar_tools import list_events
from app.tools.email_tools import read_emails
from app.tools.registry import build_default_registry
from app.tools.schemas import (
    GetDailyBriefingArgs,
    ListBillsArgs,
    ListEventsArgs,
    ReadEmailsArgs,
)


@pytest.fixture
async def temp_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_day4.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    return str(db_file)


async def test_read_tools_handle_empty_tables(temp_db):
    emails_res = await read_emails(ReadEmailsArgs())
    assert emails_res["count"] == 0
    assert emails_res["total_matching"] == 0
    assert emails_res["emails"] == []

    events_res = await list_events(
        ListEventsArgs(start_date=date(2026, 11, 27), end_date=date(2026, 11, 30))
    )
    assert events_res["count"] == 0
    assert events_res["events"] == []

    bills_res = await list_bills(ListBillsArgs())
    assert bills_res["count"] == 0
    assert bills_res["total_unpaid_paise"] == 0
    assert bills_res["bills"] == []

    briefing_res = await get_daily_briefing(GetDailyBriefingArgs())
    assert briefing_res["events_today"] == []
    assert briefing_res["unread_email_count"] == 0
    assert briefing_res["urgent_unread_count"] == 0
    assert briefing_res["unread_emails"] == []
    assert briefing_res["due_bills"] == []


async def test_seed_database_and_idempotent_repeat_execution(temp_db):
    ref_day = date(2026, 11, 28)
    first = await seed_database(reference_date=ref_day)
    assert first["seeded"] is True
    assert first["reset_performed"] is False
    assert first["counts"] == {
        "user_profile": 1,
        "emails": 13,
        "calendar_events": 7,
        "bills": 6,
        "email_drafts": 1,
    }

    # Repeat normal seed_database() — must insert 0 duplicates and preserve existing data.
    second = await seed_database(reference_date=ref_day)
    assert second["reset_performed"] is False
    assert all(v == 0 for v in second["inserted_counts"].values())
    assert second["counts"] == first["counts"]

    # Normal application must NOT expose POST /api/seed.
    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post("/api/seed")
    assert resp.status_code == 404

    async with get_db(temp_db) as conn:
        email_cnt = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM emails")).fetchone())["cnt"]
        event_cnt = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM calendar_events")).fetchone())["cnt"]
        bill_cnt = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM bills")).fetchone())["cnt"]
        pending_cnt = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM pending_actions")).fetchone())["cnt"]

    assert email_cnt == 13
    assert event_cnt == 7
    assert bill_cnt == 6
    assert pending_cnt == 0


async def test_read_emails_filters_search_limit_and_sql_injection_resistance(temp_db):
    ref_day = date(2026, 11, 28)
    await seed_database(reference_date=ref_day)

    unread = await read_emails(ReadEmailsArgs(status="unread", limit=50))
    assert unread["count"] == 6
    assert all(e["status"] == "unread" for e in unread["emails"])

    bills_emails = await read_emails(ReadEmailsArgs(category="bills"))
    assert bills_emails["count"] == 4
    assert all(e["category"] == "bills" for e in bills_emails["emails"])

    limited = await read_emails(ReadEmailsArgs(status="unread", limit=2))
    assert limited["count"] == 2
    assert limited["total_matching"] == 6

    # Search across sender, subject, and body.
    by_sender = await read_emails(ReadEmailsArgs(query="prof.kapoor"))
    assert by_sender["count"] == 1
    assert "Capstone" in by_sender["emails"][0]["subject"]

    by_body = await read_emails(ReadEmailsArgs(query="Indiranagar"))
    assert by_body["count"] == 1
    assert by_body["emails"][0]["from_addr"].startswith("Riya")

    # SQL injection attempt must be treated strictly as literal search text.
    sqli = await read_emails(ReadEmailsArgs(query="'; DROP TABLE emails; --"))
    assert sqli["count"] == 0

    # LIKE wildcard characters must be escaped rather than matching all rows.
    wildcard = await read_emails(ReadEmailsArgs(query="%"))
    assert wildcard["count"] == 0

    # Verify emails table survived intact.
    all_emails = await read_emails(ReadEmailsArgs(limit=50))
    assert all_emails["total_matching"] == 13


async def test_list_events_date_ranges_and_cancelled_exclusion(temp_db):
    ref_day = date(2026, 11, 28)
    await seed_database(reference_date=ref_day)

    today_events = await list_events(ListEventsArgs(start_date=ref_day, end_date=ref_day))
    assert today_events["count"] == 2
    assert [e["title"] for e in today_events["events"]] == [
        "Applied Data Science Lecture",
        "Capstone Group Project Sync",
    ]

    # Day +1 has Dentist Appointment (scheduled) and Cancelled Club Meetup (cancelled -> excluded).
    tomorrow = date(2026, 11, 29)
    tomorrow_events = await list_events(ListEventsArgs(start_date=tomorrow, end_date=tomorrow))
    assert tomorrow_events["count"] == 1
    assert tomorrow_events["events"][0]["title"] == "Dentist Appointment"

    # Far future range returns empty.
    empty_range = await list_events(
        ListEventsArgs(start_date=date(2027, 1, 1), end_date=date(2027, 1, 5))
    )
    assert empty_range["count"] == 0


async def test_list_bills_filters_and_paise_totals(temp_db):
    ref_day = date(2026, 11, 28)
    await seed_database(reference_date=ref_day)

    overdue = await list_bills(ListBillsArgs(status="overdue"))
    assert overdue["count"] == 1
    assert overdue["bills"][0]["payee"] == "Campus Library Late Fine"
    assert overdue["bills"][0]["amount_paise"] == 15000
    assert overdue["bills"][0]["amount_display"] == "INR 150.00"

    paid = await list_bills(ListBillsArgs(status="paid_simulated"))
    assert paid["count"] == 1
    assert paid["total_unpaid_paise"] == 0

    all_bills = await list_bills(ListBillsArgs(status="all"))
    assert all_bills["count"] == 6
    # 15000 + 185000 + 99900 + 1200000 + 19900 = 1519800 (excludes 350000 paid_simulated)
    assert all_bills["total_unpaid_paise"] == 1519800
    assert "simulated" in all_bills["simulated_notice"].lower()


async def test_get_daily_briefing_with_seeded_data(temp_db):
    ref_day = date(2026, 11, 28)
    await seed_database(reference_date=ref_day)

    briefing = await get_daily_briefing(GetDailyBriefingArgs(), today=ref_day)
    assert briefing["date"] == "2026-11-28"
    assert len(briefing["events_today"]) == 2
    assert briefing["unread_email_count"] == 6
    assert briefing["urgent_unread_count"] == 2
    assert len(briefing["unread_emails"]) == 5
    # Urgent emails appear first in briefing.
    assert briefing["unread_emails"][0]["priority"] == "urgent"
    assert briefing["unread_emails"][1]["priority"] == "urgent"
    # Overdue (Library Fine) + Due tomorrow (Electricity) => 2 due bills within 3 days.
    assert [b["payee"] for b in briefing["due_bills"]] == [
        "Campus Library Late Fine",
        "City Electricity Board",
    ]


async def test_registry_and_agent_engine_execute_real_read_tools(temp_db):
    ref_day = date(2026, 11, 28)
    await seed_database(reference_date=ref_day)

    registry = build_default_registry()
    for read_tool in ("read_emails", "list_events", "list_bills", "get_daily_briefing", "draft_email"):
        assert registry.get(read_tool).requires_approval is False
    for write_tool in ("send_email", "create_event", "pay_bill"):
        assert registry.get(write_tool).requires_approval is True

    # Direct dispatch_async verification
    bill_result = await registry.dispatch_async("list_bills", {"status": "due"})
    assert bill_result["count"] == 1
    assert bill_result["bills"][0]["amount_paise"] == 185000

    # AgentEngine integration with mocked LLM reading real seeded emails
    class _StubLLM:
        def __init__(self):
            self.step = 0
            self.observed_tool_payload = None

        async def chat(self, messages, format_schema=None):
            self.step += 1
            if self.step == 1:
                return '{"action": "tool_call", "tool": "read_emails", "args": {"status": "unread", "query": "Lease Renewal"}}'
            self.observed_tool_payload = messages[-1]["content"]
            return '{"action": "final_answer", "content": "Your landlord sent an urgent lease renewal email."}'

    llm = _StubLLM()
    engine = AgentEngine(registry=registry, chat_client=llm)
    res = await engine.run("Any urgent lease emails?")

    assert res.stopped_reason == "final_answer"
    assert len(res.tool_trace) == 1
    assert res.tool_trace[0].result["count"] == 1
    assert "Lease Renewal" in res.tool_trace[0].result["emails"][0]["subject"]
    assert "Lease Renewal" in llm.observed_tool_payload


async def test_ollama_connect_error_uses_configured_url():
    class _FailingClient(OllamaChatClient):
        async def chat(self, messages, format_schema=None):
            raise httpx.ConnectError("Connection refused")

    engine = AgentEngine(
        registry=build_default_registry(),
        chat_client=_FailingClient(base_url="http://127.0.0.1:11499"),
    )
    events = [ev async for ev in engine.run_stream("Hello")]
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "http://127.0.0.1:11499" in events[0]["data"]["message"]
