"""Read-only SQLite daily briefing tool for LifeDesk."""

from datetime import date, timedelta
from typing import Any

from app.database import get_db
from app.tools.bill_tools import format_paise_inr
from app.tools.schemas import GetDailyBriefingArgs


async def get_daily_briefing(
    _args: GetDailyBriefingArgs,
    db_path: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Compile today's scheduled events, unread emails, and due/overdue bills."""
    target_date = today or date.today()
    today_iso = target_date.isoformat()
    due_soon_cutoff_iso = (target_date + timedelta(days=3)).isoformat()

    async with get_db(db_path=db_path) as conn:
        events_rows = await (
            await conn.execute(
                """
                SELECT id, title, start_time, end_time, location
                FROM calendar_events
                WHERE status = 'scheduled'
                  AND substr(start_time, 1, 10) <= ?
                  AND substr(end_time, 1, 10) >= ?
                ORDER BY start_time ASC, id ASC
                """,
                (today_iso, today_iso),
            )
        ).fetchall()

        unread_count_row = await (
            await conn.execute(
                "SELECT COUNT(*) AS cnt FROM emails WHERE status = 'unread'"
            )
        ).fetchone()
        urgent_unread_row = await (
            await conn.execute(
                "SELECT COUNT(*) AS cnt FROM emails WHERE status = 'unread' AND priority = 'urgent'"
            )
        ).fetchone()

        unread_rows = await (
            await conn.execute(
                """
                SELECT id, from_addr, subject, priority, category, received_at
                FROM emails
                WHERE status = 'unread'
                ORDER BY
                    CASE priority WHEN 'urgent' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
                    received_at DESC,
                    id DESC
                LIMIT 5
                """
            )
        ).fetchall()

        bill_rows = await (
            await conn.execute(
                """
                SELECT id, payee, amount_paise, currency, due_date, status, category
                FROM bills
                WHERE status IN ('overdue', 'due')
                   OR (status = 'upcoming' AND due_date <= ?)
                ORDER BY due_date ASC, id ASC
                """,
                (due_soon_cutoff_iso,),
            )
        ).fetchall()

    events_today = [
        {
            "id": int(row["id"]),
            "title": row["title"],
            "start_time": row["start_time"],
            "end_time": row["end_time"],
            "location": row["location"],
        }
        for row in events_rows
    ]

    unread_emails = [
        {
            "id": int(row["id"]),
            "from_addr": row["from_addr"],
            "subject": row["subject"],
            "priority": row["priority"],
            "category": row["category"],
            "received_at": row["received_at"],
        }
        for row in unread_rows
    ]

    due_bills = [
        {
            "id": int(row["id"]),
            "payee": row["payee"],
            "amount_paise": int(row["amount_paise"]),
            "amount_display": format_paise_inr(int(row["amount_paise"])),
            "currency": row["currency"],
            "due_date": row["due_date"],
            "status": row["status"],
            "category": row["category"],
        }
        for row in bill_rows
    ]

    return {
        "tool": "get_daily_briefing",
        "date": today_iso,
        "events_today": events_today,
        "unread_email_count": int(unread_count_row["cnt"]) if unread_count_row else 0,
        "urgent_unread_count": int(urgent_unread_row["cnt"]) if urgent_unread_row else 0,
        "unread_emails": unread_emails,
        "due_bills": due_bills,
    }
