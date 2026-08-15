from collections.abc import Awaitable, Callable

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config.settings import Settings
from app.services.pipeline import JobDiscoveryPipeline

logger = structlog.get_logger(__name__)


def build_scheduler(
    settings: Settings,
    *,
    job: Callable[[], Awaitable[None]] | None = None,
) -> AsyncIOScheduler:
    """Build, but do not start, the one-process daily scheduler."""
    scheduler = AsyncIOScheduler(timezone=settings.schedule_timezone)

    async def scheduled_pipeline() -> None:
        try:
            if job is not None:
                await job()
            else:
                await JobDiscoveryPipeline(settings).run(send_email=True)
        except Exception:
            logger.exception("scheduled_pipeline_failed")

    scheduler.add_job(
        scheduled_pipeline,
        CronTrigger(
            hour=settings.schedule_hour,
            minute=settings.schedule_minute,
            timezone=settings.schedule_timezone,
        ),
        id="daily-job-discovery-email",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    return scheduler
