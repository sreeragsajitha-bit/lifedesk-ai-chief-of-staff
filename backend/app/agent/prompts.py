"""System prompt builder and recovery messages for LifeDesk's ReAct agent."""

import json
from datetime import date

from app.tools.registry import ToolRegistry

REPROMPT_MESSAGE = (
    "Your previous response was not valid JSON matching the required format. "
    "Respond with ONLY one JSON object matching either:\n"
    '{"action": "tool_call", "tool": "<tool_name>", "args": {<arguments>}}\n'
    'or:\n'
    '{"action": "final_answer", "content": "<your response>"}'
)


def build_system_prompt(
    registry: ToolRegistry,
    today: date | None = None,
    pending_count: int = 0,
) -> str:
    """Build the LifeDesk chief-of-staff system prompt with allowlisted tool schemas."""
    today_iso = (today or date.today()).isoformat()
    tool_schemas_json = json.dumps(registry.export_prompt_schemas(), indent=2)

    return (
        "You are LifeDesk, a personal AI chief of staff. You help the user manage "
        "emails, calendar events, and bills.\n\n"
        "## Rules\n"
        "- Use ONLY the tools listed below. Do not invent tool names.\n"
        "- For every response, output exactly one JSON object (no extra text outside the JSON).\n"
        "- For read actions, call the tool and use the result to answer the user.\n"
        "- For write actions that require approval, tell the user what you have prepared "
        "and that they should review it in the Approval Centre.\n"
        "- NEVER claim you have sent an email, created an event, or paid a bill until "
        "you receive confirmation that the action was approved and executed.\n"
        "- Financial payments are always simulated. Remind the user of this.\n"
        f"- Today's date: {today_iso}\n"
        f"- Pending approvals: {pending_count}\n\n"
        "## Available Tools\n"
        f"{tool_schemas_json}\n\n"
        "## Output Format\n"
        'Tool call: {"action": "tool_call", "tool": "<name>", "args": {<args>}}\n'
        'Final answer: {"action": "final_answer", "content": "<your message>"}'
    )
