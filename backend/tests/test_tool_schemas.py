"""Tests for all 8 tool Pydantic schemas and the strict ToolRegistry allowlist."""

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app.tools.registry import UnknownToolError, build_default_registry
from app.tools.schemas import (
    CreateEventArgs,
    DraftEmailArgs,
    GetDailyBriefingArgs,
    ListBillsArgs,
    ListEventsArgs,
    PayBillArgs,
    ReadEmailsArgs,
    SendEmailArgs,
)


def test_read_emails_valid_and_invalid():
    valid = ReadEmailsArgs(status="unread", category="bills", query="electricity", limit=25)
    assert valid.status == "unread"
    assert valid.query == "electricity"
    assert valid.limit == 25

    defaults = ReadEmailsArgs()
    assert defaults.status == "all"
    assert defaults.limit == 10

    with pytest.raises(ValidationError):
        ReadEmailsArgs(limit=0)
    with pytest.raises(ValidationError):
        ReadEmailsArgs(limit=51)
    with pytest.raises(ValidationError):
        ReadEmailsArgs(limit=True)
    with pytest.raises(ValidationError):
        ReadEmailsArgs(status="archived")
    with pytest.raises(ValidationError):
        ReadEmailsArgs(query="   ")
    with pytest.raises(ValidationError):
        ReadEmailsArgs(unexpected="field")


def test_list_events_valid_and_invalid():
    valid = ListEventsArgs(start_date=date(2026, 11, 27), end_date=date(2026, 11, 28))
    assert valid.end_date >= valid.start_date

    same_day = ListEventsArgs(start_date=date(2026, 11, 27), end_date=date(2026, 11, 27))
    assert same_day.start_date == same_day.end_date

    with pytest.raises(ValidationError):
        ListEventsArgs(start_date=date(2026, 11, 28), end_date=date(2026, 11, 27))
    with pytest.raises(ValidationError):
        ListEventsArgs(start_date="not-a-date", end_date=date(2026, 11, 28))
    with pytest.raises(ValidationError):
        ListEventsArgs(start_date=date(2026, 11, 27))


def test_list_bills_valid_and_invalid():
    assert ListBillsArgs().status == "all"
    assert ListBillsArgs(status="overdue").status == "overdue"
    assert ListBillsArgs(status="paid_simulated").status == "paid_simulated"

    with pytest.raises(ValidationError):
        ListBillsArgs(status="paid")
    with pytest.raises(ValidationError):
        ListBillsArgs(extra_arg=1)


def test_get_daily_briefing_valid_and_invalid():
    assert isinstance(GetDailyBriefingArgs(), GetDailyBriefingArgs)
    with pytest.raises(ValidationError):
        GetDailyBriefingArgs(unexpected=True)


def test_draft_email_valid_and_invalid():
    valid = DraftEmailArgs(reply_to_email_id=7, body="  Thanks for the update!  ", subject="Re: Lease")
    assert valid.reply_to_email_id == 7
    assert valid.body == "Thanks for the update!"
    assert valid.subject == "Re: Lease"

    with pytest.raises(ValidationError):
        DraftEmailArgs(reply_to_email_id=0, body="Hello")
    with pytest.raises(ValidationError):
        DraftEmailArgs(reply_to_email_id=True, body="Hello")
    with pytest.raises(ValidationError):
        DraftEmailArgs(reply_to_email_id=7, body="   ")
    with pytest.raises(ValidationError):
        DraftEmailArgs(reply_to_email_id=7)


def test_send_email_valid_and_invalid():
    valid = SendEmailArgs(draft_id=12)
    assert valid.draft_id == 12

    with pytest.raises(ValidationError):
        SendEmailArgs(draft_id=0)
    with pytest.raises(ValidationError):
        SendEmailArgs(draft_id=False)
    with pytest.raises(ValidationError):
        SendEmailArgs(draft_id=12, body="should not be accepted here")
    with pytest.raises(ValidationError):
        SendEmailArgs()


def test_create_event_valid_and_invalid():
    valid = CreateEventArgs(
        title="Dentist Appointment",
        start_time=datetime(2026, 11, 28, 10, 0),
        end_time=datetime(2026, 11, 28, 11, 0),
        location="City Clinic",
    )
    assert valid.title == "Dentist Appointment"

    with pytest.raises(ValidationError):
        CreateEventArgs(
            title="Invalid End",
            start_time=datetime(2026, 11, 28, 11, 0),
            end_time=datetime(2026, 11, 28, 10, 0),
        )
    with pytest.raises(ValidationError):
        CreateEventArgs(
            title="Mixed TZ",
            start_time=datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc),
            end_time=datetime(2026, 11, 28, 11, 0),
        )
    with pytest.raises(ValidationError):
        CreateEventArgs(
            title="   ",
            start_time=datetime(2026, 11, 28, 10, 0),
            end_time=datetime(2026, 11, 28, 11, 0),
        )


def test_pay_bill_valid_and_invalid():
    valid = PayBillArgs(bill_id=3, amount_paise=185000)
    assert valid.bill_id == 3
    assert valid.amount_paise == 185000

    with pytest.raises(ValidationError):
        PayBillArgs(bill_id=3, amount_paise=0)
    with pytest.raises(ValidationError):
        PayBillArgs(bill_id=3, amount_paise=-500)
    with pytest.raises(ValidationError):
        PayBillArgs(bill_id=3, amount_paise=True)
    with pytest.raises(ValidationError):
        PayBillArgs(bill_id="three", amount_paise=100)


def test_registry_allowlist_approval_flags_and_unknown_rejection():
    registry = build_default_registry()
    expected = {
        "read_emails",
        "list_events",
        "list_bills",
        "get_daily_briefing",
        "draft_email",
        "send_email",
        "create_event",
        "pay_bill",
    }
    assert registry.allowlist == expected
    assert len(registry.list_tools()) == 8

    for no_approval in ("read_emails", "list_events", "list_bills", "get_daily_briefing", "draft_email"):
        assert registry.get(no_approval).requires_approval is False

    for needs_approval in ("send_email", "create_event", "pay_bill"):
        assert registry.get(needs_approval).requires_approval is True

    with pytest.raises(UnknownToolError):
        registry.get("run_shell_command")
    with pytest.raises(UnknownToolError):
        registry.dispatch("delete_everything", {})

    pending_res = registry.dispatch("pay_bill", {"bill_id": 1, "amount_paise": 1000})
    assert pending_res["status"] == "pending_approval"
    assert pending_res["requires_approval"] is True
