"""FastAPI application entry point for LifeDesk (local-only)."""

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import init_db
from app.routes.activity import router as activity_router
from app.routes.approvals import router as approvals_router
from app.routes.chat import router as chat_router
from app.routes.data import router as data_router
from app.routes.health import router as health_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize local SQLite schema on startup."""
    await init_db()
    yield


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    application = FastAPI(
        title="LifeDesk API",
        version="0.1.0",
        description="Local-only personal AI chief of staff backend.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_methods=settings.CORS_METHODS,
        allow_headers=settings.CORS_HEADERS,
        allow_credentials=False,
    )

    application.include_router(health_router)
    application.include_router(chat_router)
    application.include_router(approvals_router)
    application.include_router(activity_router)
    application.include_router(data_router)
    if settings.ENABLE_DEV_SEED_ENDPOINT:
        from app.routes.seed import router as seed_router

        application.include_router(seed_router)
    return application


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=False,
    )
