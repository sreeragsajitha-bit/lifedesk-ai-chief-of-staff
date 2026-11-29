"""Pydantic argument schemas for all 8 LifeDesk MVP tools."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _reject_bool_for_int(value: object) -> object:
    """Prevent Python booleans from coercing into integers."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid integer value")
    return value


def _strip_non_empty(value: object) -> object:
    """Strip surrounding whitespace and reject blank strings."""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("String value must not be blank")
        return stripped
    return value


StrictPositiveInt = Annotated[int, BeforeValidator(_reject_bool_for_int), Field(ge=1)]
NonBoolLimitInt = Annotated[int, BeforeValidator(_reject_bool_for_int), Field(ge=1, le=50)]
PositivePaiseInt = Annotated[int, BeforeValidator(_reject_bool_for_int), Field(gt=0)]
NonBlankStr = Annotated[str, BeforeValidator(_strip_non_empty)]


class StrictToolSchema(BaseModel):
    """Base model forbidding undeclared fields on all tool argument payloads."""

    model_config = ConfigDict(extra="forbid")


class ReadEmailsArgs(StrictToolSchema):
    """Arguments for reading or searching the simulated inbox."""

    status: Literal["unread", "read", "all"] = "all"
    category: Literal["personal", "work", "bills", "newsletters"] | None = None
    query: NonBlankStr | None = Field(default=None, max_length=200)
    limit: NonBoolLimitInt = 10


class ListEventsArgs(StrictToolSchema):
    """Arguments for listing calendar events in a date range."""

    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_date_range(self) -> "ListEventsArgs":
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class ListBillsArgs(StrictToolSchema):
    """Arguments for listing tracked bills."""

    status: Literal["upcoming", "due", "overdue", "paid_simulated", "all"] = "all"


class GetDailyBriefingArgs(StrictToolSchema):
    """Arguments for compiling today's briefing (no parameters accepted)."""


class DraftEmailArgs(StrictToolSchema):
    """Arguments for creating a non-sensitive email reply draft."""

    reply_to_email_id: StrictPositiveInt
    body: NonBlankStr = Field(..., max_length=10000)
    subject: NonBlankStr | None = Field(default=None, max_length=300)


class SendEmailArgs(StrictToolSchema):
    """Arguments for queuing a simulated email send (draft_id only)."""

    draft_id: StrictPositiveInt


class CreateEventArgs(StrictToolSchema):
    """Arguments for queuing calendar event creation."""

    title: NonBlankStr = Field(..., max_length=200)
    start_time: datetime
    end_time: datetime
    location: NonBlankStr | None = Field(default=None, max_length=200)
    description: NonBlankStr | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_time_range(self) -> "CreateEventArgs":
        start = self.start_time
        end = self.end_time
        if (start.tzinfo is None) != (end.tzinfo is None):
            raise ValueError("start_time and end_time must both be naive or both be timezone-aware")
        if end <= start:
            raise ValueError("end_time must be after start_time")
        return self


class PayBillArgs(StrictToolSchema):
    """Arguments for queuing a clearly simulated bill payment."""

    bill_id: StrictPositiveInt
    amount_paise: PositivePaiseInt
