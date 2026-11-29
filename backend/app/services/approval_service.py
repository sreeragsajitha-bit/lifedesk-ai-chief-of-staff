"""Persistent SQLite approval workflow with BEGIN IMMEDIATE transactions."""

import json
from datetime import datetime, timezone
from typing import Any

import aiosqlite
from pydantic import BaseModel, ValidationError

from app.database import get_db, immediate_transaction
from app.services.activity_logger import log_activity
from app.tools.bill_tools import execute_pay_bill, format_paise_inr
from app.tools.calendar_tools import execute_create_event, find_calendar_conflicts
from app.tools.email_tools import (
    build_email_snapshot,
    compute_email_snapshot_hash,
    execute_send_email,
)
from app.tools.registry import default_registry
from app.tools.schemas import CreateEventArgs, PayBillArgs, SendEmailArgs


class ApprovalNotFoundError(LookupError):
    """Raised when a pending action ID does not exist."""


class ApprovalConflictError(Exception):
    """Raised when an action is not pending, modified, or has a conflict (HTTP 409)."""

    def __init__(self, detail: Any) -> None:
        super().__init__(str(detail))
        self.detail = detail


class ApprovalValidationError(ValueError):
    """Raised when approval edit payload or tool state fails validation (HTTP 422)."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _prepare_pending_payload(
    conn: aiosqlite.Connection,
    tool_name: str,
    validated_args: BaseModel,
) -> dict[str, Any]:
    """Validate pre-conditions and construct args, snapshot, hash, and summary."""
    if tool_name == "send_email":
        assert isinstance(validated_args, SendEmailArgs)
        draft = await (
            await conn.execute(
                "SELECT id, to_addr, subject, body, status FROM email_drafts WHERE id = ?",
                (validated_args.draft_id,),
            )
        ).fetchone()
        if draft is None:
            return {"error": f"Draft #{validated_args.draft_id} not found"}
        if draft["status"] != "draft":
            return {
                "error": f"Draft #{validated_args.draft_id} has status '{draft['status']}' and cannot be queued"
            }

        snapshot = build_email_snapshot(
            to_addr=draft["to_addr"],
            subject=draft["subject"],
            body=draft["body"],
        )
        snapshot_hash = compute_email_snapshot_hash(**snapshot)
        # action_args_json strictly stores validated send_email args (draft_id only).
        action_args = {"draft_id": validated_args.draft_id}
        summary = f"Send simulated email (draft #{validated_args.draft_id}) re: {draft['subject']}"
        return {
            "ok": True,
            "action_args_json": json.dumps(action_args),
            "snapshot": snapshot,
            "snapshot_json": json.dumps(snapshot),
            "snapshot_hash": snapshot_hash,
            "summary": summary,
        }

    if tool_name == "create_event":
        assert isinstance(validated_args, CreateEventArgs)
        conflicts = await find_calendar_conflicts(
            conn,
            validated_args.start_time,
            validated_args.end_time,
        )
        if conflicts:
            return {
                "status": "conflict_detected",
                "tool": "create_event",
                "conflicts": conflicts,
                "message": "There is a scheduling conflict. Inform the user and do not claim the event was booked.",
            }

        snapshot = {
            "title": validated_args.title,
            "start_time": validated_args.start_time.isoformat(),
            "end_time": validated_args.end_time.isoformat(),
            "location": validated_args.location,
            "description": validated_args.description,
            "conflicts_at_creation": [],
        }
        summary = (
            f"Create calendar event '{validated_args.title}' "
            f"({validated_args.start_time.isoformat()} to {validated_args.end_time.isoformat()})"
        )
        return {
            "ok": True,
            "action_args_json": json.dumps(validated_args.model_dump(mode="json")),
            "snapshot": snapshot,
            "snapshot_json": json.dumps(snapshot),
            "snapshot_hash": None,
            "summary": summary,
        }

    if tool_name == "pay_bill":
        assert isinstance(validated_args, PayBillArgs)
        bill = await (
            await conn.execute(
                """
                SELECT id, payee, amount_paise, currency, due_date, status, category
                FROM bills
                WHERE id = ?
                """,
                (validated_args.bill_id,),
            )
        ).fetchone()
        if bill is None:
            return {"error": f"Bill #{validated_args.bill_id} not found"}
        if bill["status"] == "paid_simulated":
            return {"error": f"Bill #{validated_args.bill_id} is already paid (simulated)"}
        if int(bill["amount_paise"]) != validated_args.amount_paise:
            return {
                "error": (
                    f"Amount mismatch: bill #{validated_args.bill_id} is {bill['amount_paise']} paise "
                    f"({format_paise_inr(int(bill['amount_paise']))}), not {validated_args.amount_paise} paise"
                )
            }

        snapshot = {
            "bill_id": validated_args.bill_id,
            "payee": bill["payee"],
            "amount_paise": int(bill["amount_paise"]),
            "amount_display": format_paise_inr(int(bill["amount_paise"])),
            "currency": bill["currency"],
            "due_date": bill["due_date"],
            "category": bill["category"],
            "simulated": True,
        }
        summary = (
            f"Prepare simulated payment for {bill['payee']} "
            f"({format_paise_inr(int(bill['amount_paise']))})"
        )
        return {
            "ok": True,
            "action_args_json": json.dumps(validated_args.model_dump(mode="json")),
            "snapshot": snapshot,
            "snapshot_json": json.dumps(snapshot),
            "snapshot_hash": None,
            "summary": summary,
        }

    raise ValueError(f"Unsupported approval tool: {tool_name}")


async def create_pending_action(
    tool_name: str,
    validated_args: BaseModel,
    *,
    conversation_id: int | None = None,
    message_id: int | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Persist a pending_actions row and audit entry inside BEGIN IMMEDIATE."""
    if not default_registry.has_tool(tool_name):
        return {"error": f"Unknown tool: {tool_name}"}
    tool_def = default_registry.get(tool_name)
    if not tool_def.requires_approval:
        raise ValueError(f"Tool '{tool_name}' does not require approval")

    now_iso = _utc_now_iso()
    async with immediate_transaction(db_path=db_path) as conn:
        prep = await _prepare_pending_payload(conn, tool_name, validated_args)
        if not prep.get("ok"):
            if prep.get("status") == "conflict_detected":
                await log_activity(
                    conn,
                    action_type="tool_call",
                    tool_name=tool_name,
                    summary=f"Calendar conflict prevented queuing event '{getattr(validated_args, 'title', '')}'",
                    outcome="failure",
                )
            return prep

        cursor = await conn.execute(
            """
            INSERT INTO pending_actions (
                conversation_id, message_id, tool_name, action_summary,
                action_args_json, snapshot_json, snapshot_hash, status,
                result_json, created_at, resolved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, NULL)
            """,
            (
                conversation_id,
                message_id,
                tool_name,
                prep["summary"],
                prep["action_args_json"],
                prep["snapshot_json"],
                prep["snapshot_hash"],
                now_iso,
            ),
        )
        action_id = int(cursor.lastrowid)

        await log_activity(
            conn,
            pending_action_id=action_id,
            action_type="tool_call",
            tool_name=tool_name,
            summary=f"Queued {tool_name} for user approval (pending action #{action_id})",
            outcome="pending",
        )

    return {
        "status": "pending_approval",
        "action_id": action_id,
        "tool": tool_name,
        "requires_approval": True,
        "summary": prep["summary"],
        "snapshot": prep["snapshot"],
    }


def _serialize_action_row(row: aiosqlite.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "conversation_id": row["conversation_id"],
        "message_id": row["message_id"],
        "tool_name": row["tool_name"],
        "action_summary": row["action_summary"],
        "action_args": json.loads(row["action_args_json"]),
        "snapshot": json.loads(row["snapshot_json"]) if row["snapshot_json"] else None,
        "snapshot_hash": row["snapshot_hash"],
        "status": row["status"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
    }


async def list_pending_actions(
    *,
    status: str = "all",
    limit: int = 50,
    offset: int = 0,
    db_path: str | None = None,
) -> dict[str, Any]:
    """List pending_actions filtered by status ordered newest first."""
    conditions: list[str] = []
    params: list[Any] = []
    if status != "all":
        conditions.append("status = ?")
        params.append(status)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    async with get_db(db_path=db_path) as conn:
        total_row = await (
            await conn.execute(
                f"SELECT COUNT(*) AS cnt FROM pending_actions {where_sql}",
                tuple(params),
            )
        ).fetchone()
        total = int(total_row["cnt"]) if total_row else 0

        rows = await (
            await conn.execute(
                f"""
                SELECT id, conversation_id, message_id, tool_name, action_summary,
                       action_args_json, snapshot_json, snapshot_hash, status,
                       result_json, created_at, resolved_at
                FROM pending_actions
                {where_sql}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                tuple([*params, limit, offset]),
            )
        ).fetchall()

    return {
        "items": [_serialize_action_row(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def get_pending_action(action_id: int, db_path: str | None = None) -> dict[str, Any]:
    """Retrieve a single pending action plus live conflict preview if applicable."""
    async with get_db(db_path=db_path) as conn:
        row = await (
            await conn.execute(
                """
                SELECT id, conversation_id, message_id, tool_name, action_summary,
                       action_args_json, snapshot_json, snapshot_hash, status,
                       result_json, created_at, resolved_at
                FROM pending_actions
                WHERE id = ?
                """,
                (action_id,),
            )
        ).fetchone()
        if row is None:
            raise ApprovalNotFoundError(f"Pending action #{action_id} not found")

        item = _serialize_action_row(row)
        if item["tool_name"] == "create_event" and item["status"] == "pending":
            validated = CreateEventArgs(**item["action_args"])
            item["current_conflicts"] = await find_calendar_conflicts(
                conn,
                validated.start_time,
                validated.end_time,
            )
        else:
            item["current_conflicts"] = []
        return item


async def resolve_pending_action(
    action_id: int,
    decision: str,
    modified_args: dict[str, Any] | None = None,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Execute approve, reject, or edit within an explicit BEGIN IMMEDIATE transaction.

    Rejection outcomes (draft modification, calendar conflict, bill state change)
    commit status='rejected' and the activity_log audit row BEFORE raising
    ApprovalConflictError (HTTP 409) outside the transaction.
    """
    rejection_detail: dict[str, Any] | None = None
    response_payload: dict[str, Any] = {}

    async with immediate_transaction(db_path=db_path) as conn:
        row = await (
            await conn.execute(
                """
                SELECT id, conversation_id, message_id, tool_name, action_summary,
                       action_args_json, snapshot_json, snapshot_hash, status,
                       result_json, created_at, resolved_at
                FROM pending_actions
                WHERE id = ?
                """,
                (action_id,),
            )
        ).fetchone()

        if row is None:
            raise ApprovalNotFoundError(f"Pending action #{action_id} not found")

        tool_name = row["tool_name"]
        if not default_registry.has_tool(tool_name) or not default_registry.get(tool_name).requires_approval:
            raise ApprovalConflictError(
                {"code": "invalid_tool", "message": f"Tool '{tool_name}' cannot be executed via approval."}
            )

        if row["status"] != "pending":
            raise ApprovalConflictError(
                {"code": "already_resolved", "message": f"Action #{action_id} is already {row['status']}."}
            )

        schema = default_registry.get(tool_name).args_schema
        now_iso = _utc_now_iso()

        if decision == "approve":
            stored_args = json.loads(row["action_args_json"])
            validated_args = schema(**stored_args)

            if tool_name == "send_email":
                assert isinstance(validated_args, SendEmailArgs)
                draft = await (
                    await conn.execute(
                        "SELECT id, to_addr, subject, body, status FROM email_drafts WHERE id = ?",
                        (validated_args.draft_id,),
                    )
                ).fetchone()
                current_hash = (
                    compute_email_snapshot_hash(
                        to_addr=draft["to_addr"],
                        subject=draft["subject"],
                        body=draft["body"],
                    )
                    if draft is not None
                    else None
                )
                if (
                    draft is None
                    or draft["status"] != "draft"
                    or current_hash != row["snapshot_hash"]
                ):
                    await conn.execute(
                        "UPDATE pending_actions SET status = 'rejected', resolved_at = ? WHERE id = ?",
                        (now_iso, action_id),
                    )
                    await log_activity(
                        conn,
                        pending_action_id=action_id,
                        action_type="approval_rejected",
                        tool_name="send_email",
                        summary=f"Rejected simulated email send (pending action #{action_id}): draft modified or unavailable",
                        outcome="rejected",
                    )
                    rejection_detail = {
                        "code": "draft_modified",
                        "message": "Draft has been modified or is no longer available since approval was created. Create a new send action.",
                    }
                else:
                    saved_snapshot = json.loads(row["snapshot_json"])
                    exec_result = await execute_send_email(
                        conn,
                        validated_args,
                        expected_snapshot=saved_snapshot,
                        expected_hash=row["snapshot_hash"],
                    )
                    await conn.execute(
                        """
                        UPDATE pending_actions
                        SET status = 'approved', result_json = ?, resolved_at = ?
                        WHERE id = ?
                        """,
                        (json.dumps(exec_result), now_iso, action_id),
                    )
                    await log_activity(
                        conn,
                        pending_action_id=action_id,
                        action_type="approval_granted",
                        tool_name="send_email",
                        summary=f"Approved simulated email send for draft #{validated_args.draft_id} (action #{action_id})",
                        outcome="success",
                    )
                    response_payload = {
                        "success": True,
                        "action_id": action_id,
                        "status": "approved",
                        "result": exec_result,
                    }

            elif tool_name == "create_event":
                assert isinstance(validated_args, CreateEventArgs)
                conflicts = await find_calendar_conflicts(
                    conn,
                    validated_args.start_time,
                    validated_args.end_time,
                )
                if conflicts:
                    await conn.execute(
                        "UPDATE pending_actions SET status = 'rejected', resolved_at = ? WHERE id = ?",
                        (now_iso, action_id),
                    )
                    await log_activity(
                        conn,
                        pending_action_id=action_id,
                        action_type="approval_rejected",
                        tool_name="create_event",
                        summary=f"Rejected calendar event '{validated_args.title}' (action #{action_id}): scheduling conflict detected",
                        outcome="rejected",
                    )
                    rejection_detail = {
                        "code": "new_conflict",
                        "message": "A scheduling conflict was detected at approval time.",
                        "conflicts": conflicts,
                    }
                else:
                    exec_result = await execute_create_event(conn, validated_args)
                    await conn.execute(
                        """
                        UPDATE pending_actions
                        SET status = 'approved', result_json = ?, resolved_at = ?
                        WHERE id = ?
                        """,
                        (json.dumps(exec_result), now_iso, action_id),
                    )
                    await log_activity(
                        conn,
                        pending_action_id=action_id,
                        action_type="approval_granted",
                        tool_name="create_event",
                        summary=f"Created calendar event #{exec_result['event_id']} '{validated_args.title}' (action #{action_id})",
                        outcome="success",
                    )
                    response_payload = {
                        "success": True,
                        "action_id": action_id,
                        "status": "approved",
                        "result": exec_result,
                    }

            elif tool_name == "pay_bill":
                assert isinstance(validated_args, PayBillArgs)
                bill = await (
                    await conn.execute(
                        "SELECT id, payee, amount_paise, status FROM bills WHERE id = ?",
                        (validated_args.bill_id,),
                    )
                ).fetchone()
                if (
                    bill is None
                    or bill["status"] == "paid_simulated"
                    or int(bill["amount_paise"]) != validated_args.amount_paise
                ):
                    await conn.execute(
                        "UPDATE pending_actions SET status = 'rejected', resolved_at = ? WHERE id = ?",
                        (now_iso, action_id),
                    )
                    await log_activity(
                        conn,
                        pending_action_id=action_id,
                        action_type="approval_rejected",
                        tool_name="pay_bill",
                        summary=f"Rejected simulated payment for bill #{validated_args.bill_id} (action #{action_id}): bill state changed",
                        outcome="rejected",
                    )
                    rejection_detail = {
                        "code": "bill_state_changed",
                        "message": "Bill is missing, already paid (simulated), or amount no longer matches.",
                    }
                else:
                    exec_result = await execute_pay_bill(conn, validated_args)
                    await conn.execute(
                        """
                        UPDATE pending_actions
                        SET status = 'approved', result_json = ?, resolved_at = ?
                        WHERE id = ?
                        """,
                        (json.dumps(exec_result), now_iso, action_id),
                    )
                    await log_activity(
                        conn,
                        pending_action_id=action_id,
                        action_type="approval_granted",
                        tool_name="pay_bill",
                        summary=(
                            f"Recorded simulated payment for bill #{validated_args.bill_id} "
                            f"({validated_args.amount_paise} paise) (action #{action_id})"
                        ),
                        outcome="success",
                    )
                    response_payload = {
                        "success": True,
                        "action_id": action_id,
                        "status": "approved",
                        "result": exec_result,
                    }

        elif decision == "reject":
            await conn.execute(
                "UPDATE pending_actions SET status = 'rejected', resolved_at = ? WHERE id = ?",
                (now_iso, action_id),
            )
            await log_activity(
                conn,
                pending_action_id=action_id,
                action_type="approval_rejected",
                tool_name=tool_name,
                summary=f"User rejected {tool_name} (pending action #{action_id})",
                outcome="rejected",
            )
            response_payload = {
                "success": True,
                "action_id": action_id,
                "status": "rejected",
            }

        elif decision == "edit":
            if modified_args is None or not isinstance(modified_args, dict):
                raise ApprovalValidationError("modified_args is required when decision is 'edit'")
            try:
                validated_new = schema(**modified_args)
            except ValidationError as exc:
                raise ApprovalValidationError(f"Invalid modified_args: {exc}") from exc

            prep = await _prepare_pending_payload(conn, tool_name, validated_new)
            if not prep.get("ok"):
                if prep.get("status") == "conflict_detected":
                    raise ApprovalConflictError(
                        {
                            "code": "new_conflict",
                            "message": "Modified event time conflicts with an existing scheduled event.",
                            "conflicts": prep["conflicts"],
                        }
                    )
                raise ApprovalValidationError(prep.get("error", "Modified arguments cannot be queued"))

            await conn.execute(
                "UPDATE pending_actions SET status = 'superseded', resolved_at = ? WHERE id = ?",
                (now_iso, action_id),
            )
            new_cursor = await conn.execute(
                """
                INSERT INTO pending_actions (
                    conversation_id, message_id, tool_name, action_summary,
                    action_args_json, snapshot_json, snapshot_hash, status,
                    result_json, created_at, resolved_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, NULL)
                """,
                (
                    row["conversation_id"],
                    row["message_id"],
                    tool_name,
                    prep["summary"],
                    prep["action_args_json"],
                    prep["snapshot_json"],
                    prep["snapshot_hash"],
                    now_iso,
                ),
            )
            new_action_id = int(new_cursor.lastrowid)

            await log_activity(
                conn,
                pending_action_id=action_id,
                action_type="approval_edited",
                tool_name=tool_name,
                summary=f"Superseded pending action #{action_id}; created fresh pending action #{new_action_id}",
                outcome="success",
            )
            await log_activity(
                conn,
                pending_action_id=new_action_id,
                action_type="tool_call",
                tool_name=tool_name,
                summary=f"Queued edited {tool_name} for fresh user approval (pending action #{new_action_id})",
                outcome="pending",
            )

            response_payload = {
                "success": True,
                "action_id": action_id,
                "status": "superseded",
                "new_action_id": new_action_id,
                "new_status": "pending",
                "snapshot": prep["snapshot"],
            }
        else:
            raise ApprovalValidationError(f"Unsupported decision: {decision}")

    # Transaction has committed cleanly here. Raise HTTP 409 outside the transaction
    # so any rejection status and audit trail entry are already persisted.
    if rejection_detail is not None:
        raise ApprovalConflictError(rejection_detail)

    return response_payload
