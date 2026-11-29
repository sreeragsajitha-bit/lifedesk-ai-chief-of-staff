"""PII-redacted activity audit logger."""

from datetime import datetime, timezone
from typing import Any

import aiosqlite

from app.database import get_db
from app.services.redaction import redact_pii


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def log_activity(
    conn: aiosqlite.Connection,
    *,
    action_type: str,
    summary: str,
    outcome: str,
    tool_name: str | None = None,
    pending_action_id: int | None = None,
) -> int:
    """Insert a PII-redacted audit entry using the caller's active transaction."""
    safe_summary = redact_pii(summary)
    cursor = await conn.execute(
        """
        INSERT INTO activity_log (
            pending_action_id, action_type, tool_name, summary_redacted, outcome, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            pending_action_id,
            action_type,
            tool_name,
            safe_summary,
            outcome,
            _utc_now_iso(),
        ),
    )
    return int(cursor.lastrowid)


async def list_activity_logs(
    *,
    db_path: str | None = None,
    limit: int = 50,
    offset: int = 0,
    outcome: str | None = None,
    action_type: str | None = None,
) -> dict[str, Any]:
    """Query paginated PII-redacted activity history ordered newest first."""
    conditions: list[str] = []
    params: list[Any] = []

    if outcome is not None and outcome != "all":
        conditions.append("outcome = ?")
        params.append(outcome)

    if action_type is not None and action_type != "all":
        conditions.append("action_type = ?")
        params.append(action_type)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    async with get_db(db_path=db_path) as conn:
        total_row = await (
            await conn.execute(
                f"SELECT COUNT(*) AS cnt FROM activity_log {where_sql}",
                tuple(params),
            )
        ).fetchone()
        total = int(total_row["cnt"]) if total_row else 0

        rows = await (
            await conn.execute(
                f"""
                SELECT id, pending_action_id, action_type, tool_name, summary_redacted, outcome, created_at
                FROM activity_log
                {where_sql}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                tuple([*params, limit, offset]),
            )
        ).fetchall()

    items = [
        {
            "id": int(row["id"]),
            "pending_action_id": row["pending_action_id"],
            "action_type": row["action_type"],
            "tool_name": row["tool_name"],
            "summary_redacted": row["summary_redacted"],
            "outcome": row["outcome"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
