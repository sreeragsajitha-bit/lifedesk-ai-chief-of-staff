"""Chat SSE streaming and SQLite conversation history routes."""

import json
from datetime import datetime, timezone
from typing import Annotated, Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.agent.engine import AgentEngine, AgentRunResult
from app.database import get_db, immediate_transaction
from app.services.approval_service import create_pending_action

router = APIRouter(tags=["chat"])

HISTORY_CONTEXT_LIMIT = 20


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip_non_empty(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("message must not be blank")
        return stripped
    return value


def _reject_bool_for_int(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid conversation_id")
    return value


NonBlankMessage = Annotated[str, BeforeValidator(_strip_non_empty), Field(min_length=1, max_length=4000)]
ConversationIdInt = Annotated[int, BeforeValidator(_reject_bool_for_int), Field(ge=1)]


class ChatRequest(BaseModel):
    """Incoming payload for POST /api/chat."""

    model_config = ConfigDict(extra="forbid")

    message: NonBlankMessage
    conversation_id: ConversationIdInt | None = None


def get_agent_engine() -> AgentEngine:
    """Dependency factory returning a configured AgentEngine."""
    return AgentEngine()


def _format_sse(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload)}\n\n"


async def _prepare_conversation_turn(
    user_message: str,
    conversation_id: int | None,
) -> tuple[int, list[dict[str, str]], int]:
    """Create/validate conversation, load recent history, count pending, and persist user message."""
    async with immediate_transaction() as conn:
        if conversation_id is None:
            cursor = await conn.execute(
                "INSERT INTO conversations (started_at) VALUES (?)",
                (_utc_now_iso(),),
            )
            conv_id = int(cursor.lastrowid)
            history: list[dict[str, str]] = []
        else:
            existing = await (
                await conn.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (conversation_id,),
                )
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            conv_id = int(existing["id"])

            rows = await (
                await conn.execute(
                    """
                    SELECT role, content
                    FROM messages
                    WHERE conversation_id = ? AND role IN ('user', 'assistant')
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (conv_id, HISTORY_CONTEXT_LIMIT),
                )
            ).fetchall()
            history = [
                {"role": row["role"], "content": row["content"]}
                for row in reversed(rows)
            ]

        pending_row = await (
            await conn.execute(
                "SELECT COUNT(*) AS cnt FROM pending_actions WHERE status = 'pending'"
            )
        ).fetchone()
        pending_count = int(pending_row["cnt"]) if pending_row else 0

        await conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content, tool_data_json, created_at)
            VALUES (?, 'user', ?, NULL, ?)
            """,
            (conv_id, user_message, _utc_now_iso()),
        )
        return conv_id, history, pending_count


async def _link_pending_actions_to_message(action_ids: list[int], message_id: int) -> None:
    if not action_ids:
        return
    placeholders = ", ".join("?" for _ in action_ids)
    async with immediate_transaction() as conn:
        await conn.execute(
            f"UPDATE pending_actions SET message_id = ? WHERE id IN ({placeholders})",
            tuple([message_id, *action_ids]),
        )


async def _persist_message(
    conversation_id: int,
    role: str,
    content: str,
    tool_data: dict[str, Any] | None = None,
) -> int:
    """Persist a single message row in a short BEGIN IMMEDIATE transaction."""
    serialized = json.dumps(tool_data) if tool_data is not None else None
    async with immediate_transaction() as conn:
        cursor = await conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content, tool_data_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (conversation_id, role, content, serialized, _utc_now_iso()),
        )
        return int(cursor.lastrowid)


@router.post("/api/chat")
async def chat_stream(
    request: ChatRequest,
    engine: AgentEngine = Depends(get_agent_engine),
) -> StreamingResponse:
    """Persist user message, run ReAct agent loop, and stream SSE events."""
    conv_id, history, pending_count = await _prepare_conversation_turn(
        user_message=request.message,
        conversation_id=request.conversation_id,
    )

    async def event_generator() -> AsyncIterator[str]:
        created_action_ids: list[int] = []
        try:
            async for event in engine.run_stream(
                user_message=request.message,
                conversation_history=history,
                pending_count=pending_count,
                conversation_id=conv_id,
                pending_action_creator=create_pending_action,
            ):
                event_type = event["type"]
                data = event["data"]

                if event_type == "tool_call":
                    await _persist_message(
                        conversation_id=conv_id,
                        role="tool_call",
                        content=str(data.get("tool", "")),
                        tool_data=data,
                    )
                    yield _format_sse("tool_call", data)

                elif event_type == "tool_result":
                    await _persist_message(
                        conversation_id=conv_id,
                        role="tool_result",
                        content=str(data.get("tool", "")),
                        tool_data=data,
                    )
                    yield _format_sse("tool_result", data)

                elif event_type == "pending_action":
                    if isinstance(data.get("action_id"), int):
                        created_action_ids.append(data["action_id"])
                    yield _format_sse("pending_action", data)

                elif event_type == "token":
                    yield _format_sse("token", data)

                elif event_type == "error":
                    yield _format_sse("error", data)

                elif event_type == "complete":
                    run_result: AgentRunResult = data
                    if run_result.stopped_reason in ("final_answer", "max_steps"):
                        assistant_msg_id = await _persist_message(
                            conversation_id=conv_id,
                            role="assistant",
                            content=run_result.content,
                            tool_data=None,
                        )
                        await _link_pending_actions_to_message(
                            created_action_ids,
                            assistant_msg_id,
                        )
                        yield _format_sse(
                            "done",
                            {
                                "message_id": assistant_msg_id,
                                "conversation_id": conv_id,
                            },
                        )
        except Exception:
            yield _format_sse(
                "error",
                {
                    "message": "An unexpected error occurred while processing your chat request.",
                    "recoverable": False,
                },
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/chat/history")
async def get_chat_history(
    conversation_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Load persisted messages for a conversation (or latest conversation if omitted)."""
    async with get_db() as conn:
        if conversation_id is None:
            latest = await (
                await conn.execute(
                    "SELECT id FROM conversations ORDER BY id DESC LIMIT 1"
                )
            ).fetchone()
            if latest is None:
                return {
                    "conversation_id": None,
                    "messages": [],
                    "total": 0,
                    "limit": limit,
                    "offset": offset,
                }
            target_conv_id = int(latest["id"])
        else:
            existing = await (
                await conn.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (conversation_id,),
                )
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            target_conv_id = int(existing["id"])

        total_row = await (
            await conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE conversation_id = ?",
                (target_conv_id,),
            )
        ).fetchone()
        total = int(total_row["cnt"]) if total_row else 0

        rows = await (
            await conn.execute(
                """
                SELECT id, conversation_id, role, content, tool_data_json, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY id ASC
                LIMIT ? OFFSET ?
                """,
                (target_conv_id, limit, offset),
            )
        ).fetchall()

        messages = []
        for row in rows:
            parsed_tool_data = (
                json.loads(row["tool_data_json"]) if row["tool_data_json"] is not None else None
            )
            messages.append(
                {
                    "message_id": int(row["id"]),
                    "conversation_id": int(row["conversation_id"]),
                    "role": row["role"],
                    "content": row["content"],
                    "tool_data_json": parsed_tool_data,
                    "created_at": row["created_at"],
                }
            )

        return {
            "conversation_id": target_conv_id,
            "messages": messages,
            "total": total,
            "limit": limit,
            "offset": offset,
        }
