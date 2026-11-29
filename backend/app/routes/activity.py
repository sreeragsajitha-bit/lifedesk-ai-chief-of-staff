"""Activity audit history REST endpoint."""

from typing import Any, Literal

from fastapi import APIRouter, Query

from app.services.activity_logger import list_activity_logs

router = APIRouter(tags=["activity"])


@router.get("/api/activity")
async def get_activity(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    outcome: Literal["success", "failure", "pending", "rejected", "all"] = Query(default="all"),
    action_type: Literal[
        "tool_call", "approval_granted", "approval_rejected", "approval_edited", "error", "all"
    ] = Query(default="all"),
) -> dict[str, Any]:
    """Return paginated PII-redacted activity history."""
    return await list_activity_logs(
        limit=limit,
        offset=offset,
        outcome=outcome,
        action_type=action_type,
    )
