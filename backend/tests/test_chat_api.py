"""Day 3 automated tests for Chat API, SSE streaming, and SQLite conversation persistence."""

import json
from typing import Any

import httpx
import pytest
from httpx import ASGITransport

from app.agent.engine import AgentEngine
from app.config import settings
from app.database import get_db, immediate_transaction, init_db
from app.main import create_app
from app.routes.chat import get_agent_engine
from app.tools.registry import build_default_registry


class ScriptedChatClient:
    """Deterministic async LLM stub returning scripted responses or raising errors."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, Any]]] = []

    async def chat(self, messages, format_schema=None) -> str:
        self.calls.append(list(messages))
        if not self._responses:
            raise AssertionError("ScriptedChatClient ran out of responses")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _parse_sse_stream(raw_body: str) -> list[dict[str, Any]]:
    """Parse SSE text/event-stream frames into [{event, data}] records."""
    events: list[dict[str, Any]] = []
    blocks = [block for block in raw_body.strip().split("\n\n") if block.strip()]
    for block in blocks:
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        payload = json.loads("\n".join(data_lines))
        events.append({"event": event_name, "data": payload})
    return events


@pytest.fixture
async def temp_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_chat.db"
    monkeypatch.setattr(settings, "DB_PATH", str(db_file))
    await init_db(str(db_file))
    return str(db_file)


def _make_app_with_client(stub: ScriptedChatClient):
    app = create_app()
    engine = AgentEngine(registry=build_default_registry(), chat_client=stub)
    app.dependency_overrides[get_agent_engine] = lambda: engine
    return app


async def test_chat_creates_conversation_persists_all_roles_and_streams_sse(temp_db):
    stub = ScriptedChatClient(
        [
            '{"action": "tool_call", "tool": "read_emails", "args": {"status": "unread", "limit": 5}}',
            '{"action": "final_answer", "content": "You have zero unread emails right now."}',
        ]
    )
    app = _make_app_with_client(stub)

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post("/api/chat", json={"message": "Check my unread emails"})

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse_stream(resp.text)
    event_types = [e["event"] for e in events]
    assert "tool_call" in event_types
    assert "tool_result" in event_types
    assert "token" in event_types
    assert event_types[-1] == "done"

    tool_call_ev = next(e for e in events if e["event"] == "tool_call")
    assert tool_call_ev["data"] == {"tool": "read_emails", "args": {"status": "unread", "limit": 5}}

    tool_result_ev = next(e for e in events if e["event"] == "tool_result")
    assert tool_result_ev["data"]["tool"] == "read_emails"
    assert tool_result_ev["data"]["requires_approval"] is False
    assert tool_result_ev["data"]["result"]["emails"] == []
    assert tool_result_ev["data"]["result"]["count"] == 0

    streamed_text = "".join(e["data"]["content"] for e in events if e["event"] == "token")
    assert streamed_text == "You have zero unread emails right now."

    done_ev = events[-1]["data"]
    assert done_ev["conversation_id"] == 1
    assert isinstance(done_ev["message_id"], int) and done_ev["message_id"] >= 1

    async with get_db(temp_db) as conn:
        conv_count = (await (await conn.execute("SELECT COUNT(*) AS cnt FROM conversations")).fetchone())["cnt"]
        assert conv_count == 1
        rows = await (
            await conn.execute(
                "SELECT id, role, content, tool_data_json FROM messages WHERE conversation_id = 1 ORDER BY id ASC"
            )
        ).fetchall()

    assert [r["role"] for r in rows] == ["user", "tool_call", "tool_result", "assistant"]
    assert rows[0]["content"] == "Check my unread emails"
    assert rows[0]["tool_data_json"] is None
    assert json.loads(rows[1]["tool_data_json"])["tool"] == "read_emails"
    assert json.loads(rows[2]["tool_data_json"])["result"]["emails"] == []
    assert rows[3]["content"] == "You have zero unread emails right now."
    assert rows[3]["id"] == done_ev["message_id"]


async def test_chat_sensitive_tool_persists_pending_action_without_executing_payment(temp_db):
    async with immediate_transaction(temp_db) as conn:
        await conn.execute(
            """
            INSERT INTO bills (id, payee, amount_paise, currency, due_date, status, category, created_at)
            VALUES (2, 'City Electric', 50000, 'INR', '2026-11-29', 'due', 'utilities', '2026-11-28T00:00:00Z')
            """
        )

    stub = ScriptedChatClient(
        [
            '{"action": "tool_call", "tool": "pay_bill", "args": {"bill_id": 2, "amount_paise": 50000}}',
            '{"action": "final_answer", "content": "Simulated payment queued for review in the Approval Centre."}',
        ]
    )
    app = _make_app_with_client(stub)

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post("/api/chat", json={"message": "Pay bill 2"})

    assert resp.status_code == 200
    events = _parse_sse_stream(resp.text)
    tool_result_ev = next(e for e in events if e["event"] == "tool_result")
    assert tool_result_ev["data"]["requires_approval"] is True
    assert tool_result_ev["data"]["result"]["status"] == "pending_approval"

    pending_ev = next(e for e in events if e["event"] == "pending_action")
    assert pending_ev["data"]["tool"] == "pay_bill"
    assert pending_ev["data"]["action_id"] == 1
    done_ev = events[-1]["data"]

    async with get_db(temp_db) as conn:
        pa = await (await conn.execute("SELECT status, message_id FROM pending_actions WHERE id = 1")).fetchone()
        bill = await (await conn.execute("SELECT status FROM bills WHERE id = 2")).fetchone()

    assert pa["status"] == "pending"
    assert pa["message_id"] == done_ev["message_id"]
    assert bill["status"] == "due"


async def test_chat_multiturn_conversation_continuity(temp_db):
    stub = ScriptedChatClient(
        [
            '{"action": "final_answer", "content": "Hi Arun, how can I help?"}',
            '{"action": "final_answer", "content": "Earlier you greeted me."}',
        ]
    )
    app = _make_app_with_client(stub)

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        first = await client.post("/api/chat", json={"message": "Hello LifeDesk"})
        first_events = _parse_sse_stream(first.text)
        conv_id = first_events[-1]["data"]["conversation_id"]

        second = await client.post(
            "/api/chat",
            json={"message": "What did I say earlier?", "conversation_id": conv_id},
        )
        second_events = _parse_sse_stream(second.text)
        assert second_events[-1]["data"]["conversation_id"] == conv_id

    # Second call to LLM must include system + prior user + prior assistant + current user.
    second_call_msgs = stub.calls[1]
    assert [m["role"] for m in second_call_msgs] == ["system", "user", "assistant", "user"]
    assert second_call_msgs[1]["content"] == "Hello LifeDesk"
    assert second_call_msgs[2]["content"] == "Hi Arun, how can I help?"
    assert second_call_msgs[3]["content"] == "What did I say earlier?"


async def test_chat_validation_422_and_nonexistent_conversation_404(temp_db):
    stub = ScriptedChatClient([])
    app = _make_app_with_client(stub)

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        empty_resp = await client.post("/api/chat", json={"message": ""})
        assert empty_resp.status_code == 422

        blank_resp = await client.post("/api/chat", json={"message": "    "})
        assert blank_resp.status_code == 422

        bool_conv = await client.post("/api/chat", json={"message": "Hi", "conversation_id": True})
        assert bool_conv.status_code == 422

        missing_conv = await client.post("/api/chat", json={"message": "Hi", "conversation_id": 999})
        assert missing_conv.status_code == 404

        missing_hist = await client.get("/api/chat/history", params={"conversation_id": 999})
        assert missing_hist.status_code == 404


@pytest.mark.parametrize(
    ("exc", "expected_snippet"),
    [
        (httpx.ConnectError("Connection refused"), "Could not connect to local Ollama"),
        (httpx.ReadTimeout("Timed out"), "timed out"),
    ],
)
async def test_chat_ollama_connection_and_timeout_errors(temp_db, exc, expected_snippet):
    stub = ScriptedChatClient([exc])
    app = _make_app_with_client(stub)

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post("/api/chat", json={"message": "Hello"})

    assert resp.status_code == 200
    events = _parse_sse_stream(resp.text)
    assert len(events) == 1
    assert events[0]["event"] == "error"
    assert events[0]["data"]["recoverable"] is True
    assert expected_snippet in events[0]["data"]["message"]
    assert "Traceback" not in events[0]["data"]["message"]


async def test_chat_history_empty_and_pagination_and_ordering(temp_db):
    stub = ScriptedChatClient(
        [
            '{"action": "tool_call", "tool": "get_daily_briefing", "args": {}}',
            '{"action": "final_answer", "content": "Briefing ready."}',
            '{"action": "final_answer", "content": "Second turn reply."}',
        ]
    )
    app = _make_app_with_client(stub)

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        empty_hist = await client.get("/api/chat/history")
        assert empty_hist.status_code == 200
        assert empty_hist.json() == {
            "conversation_id": None,
            "messages": [],
            "total": 0,
            "limit": 50,
            "offset": 0,
        }

        await client.post("/api/chat", json={"message": "Give me briefing"})
        await client.post("/api/chat", json={"message": "Thanks!", "conversation_id": 1})

        # Total messages: user, tool_call, tool_result, assistant, user, assistant => 6
        full_hist = await client.get("/api/chat/history")
        assert full_hist.status_code == 200
        body = full_hist.json()
        assert body["conversation_id"] == 1
        assert body["total"] == 6
        assert [m["role"] for m in body["messages"]] == [
            "user",
            "tool_call",
            "tool_result",
            "assistant",
            "user",
            "assistant",
        ]
        # Verify chronological ordering and parsed tool_data_json.
        ids = [m["message_id"] for m in body["messages"]]
        assert ids == sorted(ids)
        assert body["messages"][1]["tool_data_json"]["tool"] == "get_daily_briefing"
        assert body["messages"][2]["tool_data_json"]["result"]["unread_email_count"] == 0
        assert body["messages"][2]["tool_data_json"]["result"]["events_today"] == []
        assert body["messages"][0]["tool_data_json"] is None

        # Verify pagination slice.
        page_1 = await client.get("/api/chat/history", params={"conversation_id": 1, "limit": 2, "offset": 1})
        assert page_1.status_code == 200
        p1 = page_1.json()
        assert p1["total"] == 6
        assert [m["role"] for m in p1["messages"]] == ["tool_call", "tool_result"]


async def test_db_connections_and_transactions_cleanly_released_after_chat(temp_db):
    stub = ScriptedChatClient(['{"action": "final_answer", "content": "Clean release verified."}'])
    app = _make_app_with_client(stub)

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        resp = await client.post("/api/chat", json={"message": "Test DB cleanup"})
        assert resp.status_code == 200

    # Immediately acquire an exclusive/immediate write lock; would fail with SQLITE_BUSY if any tx remained open.
    async with immediate_transaction(temp_db) as conn:
        await conn.execute("INSERT INTO conversations (started_at) VALUES ('2026-11-27T00:00:00Z')")
        row = await (await conn.execute("SELECT COUNT(*) AS cnt FROM conversations")).fetchone()
        assert row["cnt"] == 2
