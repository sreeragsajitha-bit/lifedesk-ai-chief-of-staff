"""Development-only seed endpoint (disabled by default)."""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from app.config import settings
from app.seed import seed_database

router = APIRouter(tags=["seed"])


class DevSeedRequest(BaseModel):
    """Optional explicit confirmation payload for dev-only seeding."""

    model_config = ConfigDict(extra="forbid")

    reset: bool = False
    force: bool = False


@router.post("/api/seed")
async def run_seed(payload: DevSeedRequest | None = None) -> dict[str, Any]:
    """Dev-only seeding endpoint. Disabled unless LIFEDESK_ENABLE_DEV_SEED=true."""
    if not settings.ENABLE_DEV_SEED_ENDPOINT:
        raise HTTPException(status_code=404, detail="Seed endpoint is disabled")

    req = payload or DevSeedRequest()
    if req.reset and not req.force:
        raise HTTPException(
            status_code=400,
            detail="Destructive reset requires both reset=true and force=true",
        )
    return await seed_database(reset=req.reset, force=req.force)
