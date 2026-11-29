"""SQLite email read, draft, and simulated send helpers for LifeDesk."""

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from app.database import get_db, immediate_transaction
from app.services.activity_logger import log_activity
from app.tools.schemas import DraftEmailArgs, ReadEmailsArgs, SendEmailArgs


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _escape_like(value: str) -> str:
    """Escape SQLite LIKE special characters using backslash."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_email_snapshot(to_addr: str, subject: str, body: str) -> dict[str, str]:
    """Build the canonical presentation snapshot for send_email approvals."""
    return {
        "to_addr": to_addr,
        "subject": subject,
        "body": body,
    }


def compute_email_snapshot_hash(to_addr: str, subject: str, body: str) -> str:
    """Compute a canonical SHA-256 hash over recipient, subject, and body."""
    canonical = json.dumps(
        build_email_snapshot(to_addr=to_addr, subject=subject, body=body),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def read_emails(args: ReadEmailsArgs, db_path: str | None = None) -> dict[str, Any]:
    """Fetch simulated emails using strictly parameterised SQLite queries."""
    conditions: list[str] = []
    params: list[Any] = []

    if args.status != "all":
        conditions.append("status = ?")
        params.append(args.status)

    if args.category is not None:
        conditions.append("category = ?")
        params.append(args.category)

    if args.query is not None:
        like_pattern = f"%{_escape_like(args.query)}%"
        conditions.append(
            "(from_addr LIKE ? ESCAPE '\\' OR subject LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\')"
        )
        params.extend([like_pattern, like_pattern, like_pattern])

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    async with get_db(db_path=db_path) as conn:
        count_cursor = await conn.execute(
            f"SELECT COUNT(*) AS total FROM emails {where_sql}",
            tuple(params),
        )
        total_row = await count_cursor.fetchone()
        total_matching = int(total_row["total"]) if total_row else 0

        rows_cursor = await conn.execute(
            f"""
            SELECT id, from_addr, to_addr, subject, body, status, priority, category, received_at, read_at
            FROM emails
            {where_sql}
            ORDER BY received_at DESC, id DESC
            LIMIT ?
            """,
            tuple([*params, args.limit]),
        )
        rows = await rows_cursor.fetchall()

    emails = [
        {
            "id": int(row["id"]),
            "from_addr": row["from_addr"],
            "to_addr": row["to_addr"],
            "subject": row["subject"],
            "snippet": row["body"][:200] + ("..." if len(row["body"]) > 200 else ""),
            "body": row["body"],
            "status": row["status"],
            "priority": row["priority"],
            "category": row["category"],
            "received_at": row["received_at"],
            "read_at": row["read_at"],
        }
        for row in rows
    ]

    return {
        "tool": "read_emails",
        "filters": args.model_dump(mode="json"),
        "count": len(emails),
        "total_matching": total_matching,
        "emails": emails,
    }


async def draft_email(args: DraftEmailArgs, db_path: str | None = None) -> dict[str, Any]:
    """Create a reversible local email reply draft (no approval required)."""
    now_iso = _utc_now_iso()

    async with immediate_transaction(db_path=db_path) as conn:
        source_email = await (
            await conn.execute(
                "SELECT id, from_addr, subject FROM emails WHERE id = ?",
                (args.reply_to_email_id,),
            )
        ).fetchone()

        if source_email is None:
            return {
                "error": f"Email #{args.reply_to_email_id} not found",
                "tool": "draft_email",
            }

        to_addr = source_email["from_addr"]
        if args.subject is not None:
            subject = args.subject
        else:
            orig_subject = source_email["subject"]
            subject = orig_subject if orig_subject.lower().startswith("re:") else f"Re: {orig_subject}"

        cursor = await conn.execute(
            """
            INSERT INTO email_drafts (
                reply_to_email_id, to_addr, subject, body, status, created_at, sent_at
            )
            VALUES (?, ?, ?, ?, 'draft', ?, NULL)
            """,
            (args.reply_to_email_id, to_addr, subject, args.body, now_iso),
        )
        draft_id = int(cursor.lastrowid)

        await log_activity(
            conn,
            action_type="tool_call",
            tool_name="draft_email",
            summary=f"Created email draft #{draft_id} in reply to email #{args.reply_to_email_id}",
            outcome="success",
        )

    return {
        "tool": "draft_email",
        "draft_id": draft_id,
        "reply_to_email_id": args.reply_to_email_id,
        "to_addr": to_addr,
        "subject": subject,
        "body": args.body,
        "status": "draft",
        "created_at": now_iso,
    }


async def get_draft(draft_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    """Retrieve a single email draft by ID."""
    async with get_db(db_path=db_path) as conn:
        row = await (
            await conn.execute(
                """
                SELECT id, reply_to_email_id, to_addr, subject, body, status, created_at, sent_at
                FROM email_drafts
                WHERE id = ?
                """,
                (draft_id,),
            )
        ).fetchone()

    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "reply_to_email_id": row["reply_to_email_id"],
        "to_addr": row["to_addr"],
        "subject": row["subject"],
        "body": row["body"],
        "status": row["status"],
        "created_at": row["created_at"],
        "sent_at": row["sent_at"],
    }


async def list_drafts(db_path: str | None = None) -> list[dict[str, Any]]:
    """Retrieve all email drafts ordered newest first."""
    async with get_db(db_path=db_path) as conn:
        rows = await (
            await conn.execute(
                """
                SELECT id, reply_to_email_id, to_addr, subject, body, status, created_at, sent_at
                FROM email_drafts
                ORDER BY id DESC
                """
            )
        ).fetchall()

    return [
        {
            "id": int(row["id"]),
            "reply_to_email_id": row["reply_to_email_id"],
            "to_addr": row["to_addr"],
            "subject": row["subject"],
            "body": row["body"],
            "status": row["status"],
            "created_at": row["created_at"],
            "sent_at": row["sent_at"],
        }
        for row in rows
    ]


async def update_draft(
    draft_id: int,
    *,
    subject: str | None = None,
    body: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Update an unsent draft's subject and/or body within an immediate transaction."""
    async with immediate_transaction(db_path=db_path) as conn:
        row = await (
            await conn.execute(
                "SELECT id, reply_to_email_id, to_addr, subject, body, status, created_at, sent_at FROM email_drafts WHERE id = ?",
                (draft_id,),
            )
        ).fetchone()

        if row is None:
            raise LookupError(f"Draft #{draft_id} not found")
        if row["status"] != "draft":
            raise ValueError(f"Draft #{draft_id} has status '{row['status']}' and cannot be edited")

        new_subject = subject if subject is not None else row["subject"]
        new_body = body if body is not None else row["body"]

        await conn.execute(
            "UPDATE email_drafts SET subject = ?, body = ? WHERE id = ?",
            (new_subject, new_body, draft_id),
        )
        await log_activity(
            conn,
            action_type="tool_call",
            tool_name="draft_email",
            summary=f"Edited email draft #{draft_id}",
            outcome="success",
        )

    return {
        "id": draft_id,
        "reply_to_email_id": row["reply_to_email_id"],
        "to_addr": row["to_addr"],
        "subject": new_subject,
        "body": new_body,
        "status": "draft",
        "created_at": row["created_at"],
        "sent_at": row["sent_at"],
    }


async def execute_send_email(
    conn: aiosqlite.Connection,
    args: SendEmailArgs,
    *,
    expected_snapshot: dict[str, Any],
    expected_hash: str,
) -> dict[str, Any]:
    """Execute simulated email send strictly inside an approved BEGIN IMMEDIATE transaction."""
    row = await (
        await conn.execute(
            "SELECT id, to_addr, subject, body, status FROM email_drafts WHERE id = ?",
            (args.draft_id,),
        )
    ).fetchone()
    if row is None:
        raise ValueError(f"Draft #{args.draft_id} not found")
    if row["status"] != "draft":
        raise ValueError(f"Draft #{args.draft_id} is already '{row['status']}'")

    current_hash = compute_email_snapshot_hash(
        to_addr=row["to_addr"],
        subject=row["subject"],
        body=row["body"],
    )
    if current_hash != expected_hash:
        raise ValueError("Draft content changed since approval snapshot was created")

    sent_at = _utc_now_iso()
    await conn.execute(
        "UPDATE email_drafts SET status = 'sent_simulated', sent_at = ? WHERE id = ?",
        (sent_at, args.draft_id),
    )

    return {
        "tool": "send_email",
        "draft_id": args.draft_id,
        "to_addr": expected_snapshot["to_addr"],
        "subject": expected_snapshot["subject"],
        "status": "sent_simulated",
        "simulated": True,
        "notice": "SIMULATED EMAIL SEND — no real email was transmitted.",
        "sent_at": sent_at,
    }
