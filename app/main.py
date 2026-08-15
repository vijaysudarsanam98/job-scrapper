from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.api.routes import router
from app.config.settings import get_settings
from app.logging import configure_logging
from app.scheduler import build_scheduler

settings = get_settings()
configure_logging(settings.log_level)
logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    scheduler = None
    if settings.scheduler_enabled:
        if not settings.smtp_configured:
            raise RuntimeError("Scheduled email is enabled, but SMTP/email settings are incomplete")
        scheduler = build_scheduler(settings)
        scheduler.start()
        app.state.scheduler = scheduler
        logger.info(
            "scheduler_started",
            hour=settings.schedule_hour,
            minute=settings.schedule_minute,
            timezone=settings.schedule_timezone,
        )
    elif not settings.api_key:
        logger.warning("manual_run_endpoint_has_no_api_key")

    yield

    if scheduler is not None:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="AI Job Discovery Agent",
    version="0.2.0",
    description="Stateless collection and email delivery; no job records are persisted.",
    lifespan=lifespan,
)
app.include_router(router)
