"""Read & draft endpoints supporting LifeDesk emails, drafts, calendar, and bills."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.tools.bill_tools import list_bills
from app.tools.calendar_tools import list_events
from app.tools.email_tools import get_draft, list_drafts, read_emails, update_draft
from app.tools.schemas import ListBillsArgs, ListEventsArgs, ReadEmailsArgs

router = APIRouter(tags=["data"])


def _strip_optional_non_empty(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank")
        return stripped
    return value


OptionalNonBlankStr = Annotated[str | None, BeforeValidator(_strip_optional_non_empty)]


class DraftUpdateRequest(BaseModel):
    """Payload for editing an unsent draft."""

    model_config = ConfigDict(extra="forbid")

    subject: OptionalNonBlankStr = Field(default=None, max_length=300)
    body: OptionalNonBlankStr = Field(default=None, max_length=10000)


@router.get("/api/emails")
async def api_list_emails(
    status: Literal["unread", "read", "all"] = Query(default="all"),
    category: Literal["personal", "work", "bills", "newsletters"] | None = Query(default=None),
    query: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    args = ReadEmailsArgs(status=status, category=category, query=query, limit=limit)
    return await read_emails(args)


@router.get("/api/drafts")
async def api_list_drafts() -> dict[str, Any]:
    drafts = await list_drafts()
    return {"items": drafts, "total": len(drafts)}


@router.get("/api/drafts/{draft_id}")
async def api_get_draft(draft_id: int) -> dict[str, Any]:
    if draft_id < 1:
        raise HTTPException(status_code=422, detail="draft_id must be >= 1")
    draft = await get_draft(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail=f"Draft #{draft_id} not found")
    return draft


@router.post("/api/drafts/{draft_id}")
async def api_update_draft(draft_id: int, request: DraftUpdateRequest) -> dict[str, Any]:
    if draft_id < 1:
        raise HTTPException(status_code=422, detail="draft_id must be >= 1")
    if request.subject is None and request.body is None:
        raise HTTPException(status_code=422, detail="Provide subject or body to update")
    try:
        return await update_draft(draft_id, subject=request.subject, body=request.body)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/api/calendar/events")
async def api_list_events(
    start: str = Query(...),
    end: str = Query(...),
) -> dict[str, Any]:
    try:
        args = ListEventsArgs(start_date=start, end_date=end)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await list_events(args)


@router.get("/api/bills")
async def api_list_bills(
    status: Literal["upcoming", "due", "overdue", "paid_simulated", "all"] = Query(default="all"),
) -> dict[str, Any]:
    args = ListBillsArgs(status=status)
    return await list_bills(args)
