"""Strict tool registry and allowlist for LifeDesk's 8 MVP tools."""

import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from app.tools.bill_tools import list_bills
from app.tools.briefing_tools import get_daily_briefing
from app.tools.calendar_tools import list_events
from app.tools.email_tools import draft_email, read_emails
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


class UnknownToolError(KeyError):
    """Raised when the agent or caller references a tool outside the allowlist."""


ToolHandler = Callable[[BaseModel], dict[str, Any] | Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolDefinition:
    """Metadata, validation schema, approval policy, and execution handler."""

    name: str
    description: str
    args_schema: type[BaseModel]
    requires_approval: bool
    handler: ToolHandler


def _stub_sensitive_placeholder(tool_name: str) -> Callable[[BaseModel], dict[str, Any]]:
    def _never_direct(_args: BaseModel) -> dict[str, Any]:
        raise RuntimeError(
            f"Approval-gated tool '{tool_name}' cannot execute directly from the agent loop."
        )

    return _never_direct


class ToolRegistry:
    """Allowlisted registry of LifeDesk tools with Pydantic validation."""

    def __init__(self, tools: list[ToolDefinition]) -> None:
        self._tools: dict[str, ToolDefinition] = {tool.name: tool for tool in tools}

    @property
    def allowlist(self) -> frozenset[str]:
        return frozenset(self._tools.keys())

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def get(self, name: str) -> ToolDefinition:
        if name not in self._tools:
            raise UnknownToolError(f"Unknown tool '{name}' is not in the allowlist")
        return self._tools[name]

    def list_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def validate_args(self, name: str, raw_args: dict[str, Any] | None) -> BaseModel:
        tool = self.get(name)
        payload = {} if raw_args is None else raw_args
        if not isinstance(payload, dict):
            raise TypeError("Tool arguments must be a JSON object")
        return tool.args_schema(**payload)

    def _pending_stub(self, tool: ToolDefinition, validated: BaseModel) -> dict[str, Any]:
        return {
            "status": "pending_approval",
            "tool": tool.name,
            "requires_approval": True,
            "validated_args": validated.model_dump(mode="json"),
            "summary": f"Queued '{tool.name}' for explicit user approval (Day 2 stub).",
        }

    def dispatch(
        self,
        name: str,
        raw_args: dict[str, Any] | None,
        custom_handlers: dict[str, ToolHandler] | None = None,
    ) -> dict[str, Any]:
        """Validate args and synchronously dispatch non-async handlers or approval stubs."""
        tool = self.get(name)
        validated = self.validate_args(name, raw_args)

        if tool.requires_approval:
            return self._pending_stub(tool, validated)

        handler = (custom_handlers or {}).get(tool.name, tool.handler)
        result = handler(validated)
        if inspect.isawaitable(result):
            raise RuntimeError(
                f"Tool '{tool.name}' is async; use dispatch_async() instead."
            )
        return result

    async def dispatch_async(
        self,
        name: str,
        raw_args: dict[str, Any] | None,
        custom_handlers: dict[str, ToolHandler] | None = None,
    ) -> dict[str, Any]:
        """Validate args and asynchronously dispatch read tools, stubs, or custom handlers."""
        tool = self.get(name)
        validated = self.validate_args(name, raw_args)

        if tool.requires_approval:
            return self._pending_stub(tool, validated)

        handler = (custom_handlers or {}).get(tool.name, tool.handler)
        result = handler(validated)
        if inspect.isawaitable(result):
            return await result
        return result

    def export_prompt_schemas(self) -> list[dict[str, Any]]:
        """Export tool metadata and Pydantic JSON schemas for the system prompt."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "requires_approval": tool.requires_approval,
                "parameters": tool.args_schema.model_json_schema(),
            }
            for tool in self._tools.values()
        ]


def build_default_registry() -> ToolRegistry:
    """Create the default 8-tool LifeDesk registry with real Day 4 read tools."""
    return ToolRegistry(
        [
            ToolDefinition(
                name="read_emails",
                description="Fetch emails filtered by status, category, optional search query, and limit.",
                args_schema=ReadEmailsArgs,
                requires_approval=False,
                handler=read_emails,
            ),
            ToolDefinition(
                name="list_events",
                description="List scheduled calendar events between start_date and end_date.",
                args_schema=ListEventsArgs,
                requires_approval=False,
                handler=list_events,
            ),
            ToolDefinition(
                name="list_bills",
                description="List tracked bills filtered by status.",
                args_schema=ListBillsArgs,
                requires_approval=False,
                handler=list_bills,
            ),
            ToolDefinition(
                name="get_daily_briefing",
                description="Compile today's events, unread email count, and due bills.",
                args_schema=GetDailyBriefingArgs,
                requires_approval=False,
                handler=get_daily_briefing,
            ),
            ToolDefinition(
                name="draft_email",
                description="Create a reversible reply draft stored locally without sending.",
                args_schema=DraftEmailArgs,
                requires_approval=False,
                handler=draft_email,
            ),
            ToolDefinition(
                name="send_email",
                description="Prepare a simulated email send for a draft ID. Requires user approval.",
                args_schema=SendEmailArgs,
                requires_approval=True,
                handler=_stub_sensitive_placeholder("send_email"),
            ),
            ToolDefinition(
                name="create_event",
                description="Prepare a new calendar event. Requires user approval.",
                args_schema=CreateEventArgs,
                requires_approval=True,
                handler=_stub_sensitive_placeholder("create_event"),
            ),
            ToolDefinition(
                name="pay_bill",
                description="Prepare a clearly simulated bill payment in paise. Requires user approval.",
                args_schema=PayBillArgs,
                requires_approval=True,
                handler=_stub_sensitive_placeholder("pay_bill"),
            ),
        ]
    )


default_registry = build_default_registry()
