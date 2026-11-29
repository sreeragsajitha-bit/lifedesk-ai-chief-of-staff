"""ReAct agent loop and local Ollama chat client for LifeDesk."""

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, AsyncIterator, Callable, Protocol

from httpx import AsyncClient, ConnectError, HTTPStatusError, HTTPError, TimeoutException
from pydantic import ValidationError

from app.agent.parser import AGENT_OUTPUT_SCHEMA, OutputParseError, parse_llm_output
from app.agent.prompts import REPROMPT_MESSAGE, build_system_prompt
from app.config import settings
from app.tools.registry import ToolRegistry, UnknownToolError, default_registry

MAX_STEPS = 8
MAX_CONSECUTIVE_PARSE_FAILURES = 2
OLLAMA_CHAT_TIMEOUT_SEC = 60.0


class ChatClient(Protocol):
    """Protocol for async LLM chat providers returning raw assistant text."""

    async def chat(
        self,
        messages: list[dict[str, Any]],
        format_schema: dict[str, Any] | None = None,
    ) -> str: ...


class OllamaChatClient:
    """Async client calling local Ollama /api/chat with structured JSON format."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout_sec: float = OLLAMA_CHAT_TIMEOUT_SEC,
    ) -> None:
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL
        self.timeout_sec = timeout_sec

    async def chat(
        self,
        messages: list[dict[str, Any]],
        format_schema: dict[str, Any] | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
        }
        if format_schema is not None:
            payload["format"] = format_schema

        async with AsyncClient(timeout=self.timeout_sec) as client:
            response = await client.post(f"{self.base_url}/api/chat", json=payload)
            response.raise_for_status()
            data = response.json()

        message = data.get("message") or {}
        content = message.get("content", "")
        if not isinstance(content, str):
            return ""
        return content


@dataclass
class ToolTraceEntry:
    """Recorded tool invocation within a single ReAct run."""

    step: int
    tool: str
    args: dict[str, Any]
    requires_approval: bool | None
    result: dict[str, Any]


@dataclass
class AgentRunResult:
    """Result returned when the ReAct loop finishes or stops."""

    content: str
    steps: int
    stopped_reason: str
    tool_trace: list[ToolTraceEntry] = field(default_factory=list)
    parse_failures_total: int = 0


def _chunk_text(text: str, words_per_chunk: int = 4) -> list[str]:
    """Split final assistant text into small whitespace-preserving chunks for SSE streaming."""
    if not text:
        return []
    parts = text.split(" ")
    chunks: list[str] = []
    for idx in range(0, len(parts), words_per_chunk):
        segment = " ".join(parts[idx : idx + words_per_chunk])
        if idx + words_per_chunk < len(parts):
            segment += " "
        chunks.append(segment)
    return chunks


class AgentEngine:
    """Bounded ReAct loop enforcing allowlisted tools and Pydantic validation."""

    def __init__(
        self,
        registry: ToolRegistry | None = None,
        chat_client: ChatClient | None = None,
        max_steps: int = MAX_STEPS,
        max_consecutive_parse_failures: int = MAX_CONSECUTIVE_PARSE_FAILURES,
    ) -> None:
        self.registry = registry or default_registry
        self.chat_client = chat_client or OllamaChatClient()
        self.max_steps = max_steps
        self.max_consecutive_parse_failures = max_consecutive_parse_failures

    async def run_stream(
        self,
        user_message: str,
        conversation_history: list[dict[str, Any]] | None = None,
        pending_count: int = 0,
        today: date | None = None,
        custom_handlers: dict[str, Callable[[Any], dict[str, Any]]] | None = None,
        conversation_id: int | None = None,
        pending_action_creator: Callable[..., Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute the ReAct loop and yield structured step, token, error, and completion events."""
        system_prompt = build_system_prompt(
            registry=self.registry,
            today=today,
            pending_count=pending_count,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *(conversation_history or []),
            {"role": "user", "content": user_message},
        ]

        tool_trace: list[ToolTraceEntry] = []
        consecutive_parse_failures = 0
        parse_failures_total = 0

        for step_idx in range(1, self.max_steps + 1):
            try:
                raw_response = await self.chat_client.chat(
                    messages=messages,
                    format_schema=AGENT_OUTPUT_SCHEMA,
                )
            except TimeoutException:
                yield {
                    "type": "error",
                    "data": {
                        "message": "Local Ollama timed out while generating a response. Please try again.",
                        "recoverable": True,
                    },
                }
                return
            except ConnectError:
                ollama_url = getattr(self.chat_client, "base_url", settings.OLLAMA_BASE_URL)
                yield {
                    "type": "error",
                    "data": {
                        "message": f"Could not connect to local Ollama at {ollama_url}. Ensure Ollama is running.",
                        "recoverable": True,
                    },
                }
                return
            except HTTPStatusError as exc:
                yield {
                    "type": "error",
                    "data": {
                        "message": f"Local Ollama returned HTTP {exc.response.status_code}. Ensure model '{settings.OLLAMA_MODEL}' is pulled.",
                        "recoverable": True,
                    },
                }
                return
            except HTTPError:
                yield {
                    "type": "error",
                    "data": {
                        "message": "Local Ollama request failed due to a network error.",
                        "recoverable": True,
                    },
                }
                return

            try:
                parsed = parse_llm_output(raw_response)
            except OutputParseError:
                consecutive_parse_failures += 1
                parse_failures_total += 1
                if consecutive_parse_failures >= self.max_consecutive_parse_failures:
                    fallback = raw_response.strip() or (
                        "I could not format a structured response after repeated attempts. "
                        "Please rephrase your request."
                    )
                    yield {
                        "type": "error",
                        "data": {
                            "message": "Model response did not match the required structured format after retries. Please rephrase.",
                            "recoverable": True,
                        },
                    }
                    yield {
                        "type": "complete",
                        "data": AgentRunResult(
                            content=fallback,
                            steps=step_idx,
                            stopped_reason="max_parse_failures",
                            tool_trace=tool_trace,
                            parse_failures_total=parse_failures_total,
                        ),
                    }
                    return

                messages.append({"role": "assistant", "content": raw_response})
                messages.append({"role": "user", "content": REPROMPT_MESSAGE})
                continue

            consecutive_parse_failures = 0

            if parsed.action == "final_answer":
                final_content = parsed.content or ""
                for chunk in _chunk_text(final_content):
                    yield {"type": "token", "data": {"content": chunk}}
                yield {
                    "type": "complete",
                    "data": AgentRunResult(
                        content=final_content,
                        steps=step_idx,
                        stopped_reason="final_answer",
                        tool_trace=tool_trace,
                        parse_failures_total=parse_failures_total,
                    ),
                }
                return

            tool_name = parsed.tool or ""
            raw_args = parsed.args or {}
            requires_approval: bool | None = None

            yield {
                "type": "tool_call",
                "data": {"tool": tool_name, "args": raw_args},
            }

            if not self.registry.has_tool(tool_name):
                tool_result: dict[str, Any] = {"error": f"Unknown tool: {tool_name}"}
            else:
                tool_def = self.registry.get(tool_name)
                requires_approval = tool_def.requires_approval
                try:
                    # Strict Pydantic validation before any dispatch.
                    validated_args = self.registry.validate_args(tool_name, raw_args)
                    if requires_approval and pending_action_creator is not None:
                        tool_result = await pending_action_creator(
                            tool_name,
                            validated_args,
                            conversation_id=conversation_id,
                        )
                    else:
                        tool_result = await self.registry.dispatch_async(
                            tool_name,
                            raw_args,
                            custom_handlers=custom_handlers,
                        )
                except (ValidationError, TypeError) as exc:
                    if isinstance(exc, ValidationError):
                        tool_result = {
                            "error": "Invalid arguments",
                            "details": exc.errors(),
                        }
                    else:
                        tool_result = {"error": f"Invalid arguments: {exc}"}
                except UnknownToolError as exc:
                    tool_result = {"error": str(exc)}

            yield {
                "type": "tool_result",
                "data": {
                    "tool": tool_name,
                    "requires_approval": bool(requires_approval),
                    "result": tool_result,
                },
            }

            if (
                requires_approval
                and isinstance(tool_result, dict)
                and tool_result.get("status") == "pending_approval"
                and tool_result.get("action_id") is not None
            ):
                yield {
                    "type": "pending_action",
                    "data": {
                        "action_id": tool_result["action_id"],
                        "tool": tool_name,
                        "summary": tool_result.get("summary", ""),
                        "snapshot": tool_result.get("snapshot"),
                    },
                }

            tool_trace.append(
                ToolTraceEntry(
                    step=step_idx,
                    tool=tool_name,
                    args=raw_args,
                    requires_approval=requires_approval,
                    result=tool_result,
                )
            )
            messages.append({"role": "assistant", "content": raw_response})
            messages.append({"role": "tool", "content": json.dumps(tool_result)})

        max_steps_content = (
            "I wasn't able to complete this task within the maximum step limit. "
            "Please review the progress so far and try narrowing your request."
        )
        for chunk in _chunk_text(max_steps_content):
            yield {"type": "token", "data": {"content": chunk}}
        yield {
            "type": "complete",
            "data": AgentRunResult(
                content=max_steps_content,
                steps=self.max_steps,
                stopped_reason="max_steps",
                tool_trace=tool_trace,
                parse_failures_total=parse_failures_total,
            ),
        }

    async def run(
        self,
        user_message: str,
        conversation_history: list[dict[str, Any]] | None = None,
        pending_count: int = 0,
        today: date | None = None,
        custom_handlers: dict[str, Callable[[Any], dict[str, Any]]] | None = None,
    ) -> AgentRunResult:
        """Execute up to max_steps of Reason -> Act -> Observe and return final output."""
        last_error: str | None = None
        final_result: AgentRunResult | None = None

        async for event in self.run_stream(
            user_message=user_message,
            conversation_history=conversation_history,
            pending_count=pending_count,
            today=today,
            custom_handlers=custom_handlers,
        ):
            if event["type"] == "error":
                last_error = event["data"]["message"]
            elif event["type"] == "complete":
                final_result = event["data"]

        if final_result is not None:
            return final_result
        return AgentRunResult(
            content=last_error or "Unable to complete request.",
            steps=0,
            stopped_reason="error",
        )
