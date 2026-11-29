"""SQLite calendar read, conflict check, and approved event creation helpers."""

from datetime import datetime, timezone
from typing import Any

import aiosqlite

from app.database import get_db
from app.tools.schemas import CreateEventArgs, ListEventsArgs


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _comparable_dt(dt: datetime) -> datetime:
    """Normalize datetimes for consistent overlap comparison."""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


async def find_calendar_conflicts(
    conn: aiosqlite.Connection,
    start_time: datetime,
    end_time: datetime,
) -> list[dict[str, Any]]:
    """Return scheduled calendar events overlapping [start_time, end_time)."""
    req_start = _comparable_dt(start_time)
    req_end = _comparable_dt(end_time)

    rows = await (
        await conn.execute(
            """
            SELECT id, title, start_time, end_time, location
            FROM calendar_events
            WHERE status = 'scheduled'
            ORDER BY start_time ASC, id ASC
            """
        )
    ).fetchall()

    conflicts: list[dict[str, Any]] = []
    for row in rows:
        ev_start = _comparable_dt(datetime.fromisoformat(row["start_time"]))
        ev_end = _comparable_dt(datetime.fromisoformat(row["end_time"]))
        if ev_start < req_end and ev_end > req_start:
            conflicts.append(
                {
                    "id": int(row["id"]),
                    "title": row["title"],
                    "start_time": row["start_time"],
                    "end_time": row["end_time"],
                    "location": row["location"],
                }
            )
    return conflicts


async def list_events(args: ListEventsArgs, db_path: str | None = None) -> dict[str, Any]:
    """List scheduled calendar events overlapping [start_date, end_date]."""
    start_iso = args.start_date.isoformat()
    end_iso = args.end_date.isoformat()

    async with get_db(db_path=db_path) as conn:
        cursor = await conn.execute(
            """
            SELECT id, title, description, start_time, end_time, location, status, created_by
            FROM calendar_events
            WHERE status = 'scheduled'
              AND substr(start_time, 1, 10) <= ?
              AND substr(end_time, 1, 10) >= ?
            ORDER BY start_time ASC, id ASC
            """,
            (end_iso, start_iso),
        )
        rows = await cursor.fetchall()

    events = [
        {
            "id": int(row["id"]),
            "title": row["title"],
            "description": row["description"],
            "start_time": row["start_time"],
            "end_time": row["end_time"],
            "location": row["location"],
            "status": row["status"],
            "created_by": row["created_by"],
        }
        for row in rows
    ]

    return {
        "tool": "list_events",
        "range": args.model_dump(mode="json"),
        "count": len(events),
        "events": events,
    }


async def execute_create_event(
    conn: aiosqlite.Connection,
    args: CreateEventArgs,
) -> dict[str, Any]:
    """Insert a scheduled calendar event inside an approved BEGIN IMMEDIATE transaction."""
    created_at = _utc_now_iso()
    start_iso = args.start_time.isoformat()
    end_iso = args.end_time.isoformat()

    cursor = await conn.execute(
        """
        INSERT INTO calendar_events (
            title, description, start_time, end_time, location, status, created_by, created_at
        )
        VALUES (?, ?, ?, ?, ?, 'scheduled', 'agent', ?)
        """,
        (
            args.title,
            args.description,
            start_iso,
            end_iso,
            args.location,
            created_at,
        ),
    )
    event_id = int(cursor.lastrowid)

    return {
        "tool": "create_event",
        "event_id": event_id,
        "title": args.title,
        "start_time": start_iso,
        "end_time": end_iso,
        "location": args.location,
        "status": "scheduled",
        "created_by": "agent",
    }
