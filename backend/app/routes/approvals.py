"""Approval workflow REST endpoints."""

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, model_validator

from app.services.approval_service import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    ApprovalValidationError,
    get_pending_action,
    list_pending_actions,
    resolve_pending_action,
)

router = APIRouter(tags=["approvals"])


class ApprovalDecisionRequest(BaseModel):
    """Payload for POST /api/approvals/{action_id}."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject", "edit"]
    modified_args: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_decision_payload(self) -> "ApprovalDecisionRequest":
        if self.decision in ("approve", "reject") and self.modified_args is not None:
            raise ValueError(
                f"modified_args must not be supplied when decision is '{self.decision}'"
            )
        if self.decision == "edit" and self.modified_args is None:
            raise ValueError("modified_args is required when decision is 'edit'")
        return self


@router.get("/api/approvals")
async def get_approvals(
    status: Literal["pending", "approved", "rejected", "superseded", "all"] = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List pending and historical approval actions."""
    return await list_pending_actions(status=status, limit=limit, offset=offset)


@router.get("/api/approvals/{action_id}")
async def get_approval_detail(action_id: int) -> dict[str, Any]:
    """Return full details for a single pending action."""
    if action_id < 1:
        raise HTTPException(status_code=422, detail="action_id must be >= 1")
    try:
        return await get_pending_action(action_id)
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/approvals/{action_id}")
async def act_on_approval(action_id: int, request: ApprovalDecisionRequest) -> dict[str, Any]:
    """Approve, reject, or edit a pending action inside a BEGIN IMMEDIATE transaction."""
    if action_id < 1:
        raise HTTPException(status_code=422, detail="action_id must be >= 1")
    try:
        return await resolve_pending_action(
            action_id=action_id,
            decision=request.decision,
            modified_args=request.modified_args,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    except ApprovalValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
