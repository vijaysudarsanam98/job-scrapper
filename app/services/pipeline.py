import asyncio
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import structlog
from pydantic import BaseModel, ConfigDict, Field

from app.collectors.errors import CollectorError
from app.collectors.greenhouse import GreenhouseCollector
from app.config.settings import Settings
from app.email.renderer import render_jobs_email
from app.email.sender import SMTPEmailSender
from app.schemas.job import NormalizedJob
from app.schemas.matching import RankedJob

logger = structlog.get_logger(__name__)


class BoardRunStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    board_token: str
    healthy: bool
    jobs_collected: int = Field(ge=0)
    error: str | None = None
    status_code: int | None = None


class PipelineRunResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    started_at: datetime
    finished_at: datetime
    board_statuses: list[BoardRunStatus]
    jobs: list[RankedJob]
    duplicates_removed: int = Field(ge=0)
    email_sent: bool


class GreenhousePipeline:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def run(self, *, send_email: bool = False) -> PipelineRunResult:
        tokens = self._settings.board_tokens
        if not tokens:
            raise ValueError("GREENHOUSE_BOARD_TOKENS must contain at least one board token")
        if send_email and not self._settings.smtp_configured:
            raise ValueError(
                "SMTP_HOST, EMAIL_FROM, and EMAIL_RECIPIENTS are required to send email"
            )

        run_id = str(uuid.uuid4())
        started_at = datetime.now(UTC)
        logger.info("pipeline_started", run_id=run_id, boards=len(tokens), send_email=send_email)

        semaphore = asyncio.Semaphore(self._settings.greenhouse_max_concurrency)
        async with GreenhouseCollector(
            timeout_seconds=self._settings.http_timeout_seconds,
            max_attempts=self._settings.http_max_attempts,
        ) as collector:
            results = await asyncio.gather(
                *(self._collect_board(collector, semaphore, token) for token in tokens)
            )

        statuses = [status for status, _ in results]
        collected = [job for _, jobs in results for job in jobs]
        unique_jobs = deduplicate_jobs(collected)
        ranked_jobs = [RankedJob(job=job) for job in unique_jobs]
        email_sent = False

        if send_email:
            generated_at = datetime.now(UTC)
            html_body, plain_body = render_jobs_email(ranked_jobs, generated_at=generated_at)
            sender = SMTPEmailSender(
                host=self._settings.smtp_host,
                port=self._settings.smtp_port,
                username=self._settings.smtp_username,
                password=self._settings.smtp_password,
                use_tls=self._settings.smtp_use_tls,
                use_ssl=self._settings.smtp_use_ssl,
            )
            await sender.send(
                sender=self._settings.email_from,
                recipients=self._settings.recipients,
                subject=f"Job discovery: {len(ranked_jobs)} jobs",
                html_body=html_body,
                plain_body=plain_body,
            )
            email_sent = True

        finished_at = datetime.now(UTC)
        logger.info(
            "pipeline_finished",
            run_id=run_id,
            jobs_collected=len(collected),
            unique_jobs=len(unique_jobs),
            failed_boards=sum(not status.healthy for status in statuses),
            email_sent=email_sent,
        )
        return PipelineRunResult(
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            board_statuses=statuses,
            jobs=ranked_jobs,
            duplicates_removed=len(collected) - len(unique_jobs),
            email_sent=email_sent,
        )

    @staticmethod
    async def _collect_board(
        collector: GreenhouseCollector,
        semaphore: asyncio.Semaphore,
        board_token: str,
    ) -> tuple[BoardRunStatus, list[NormalizedJob]]:
        try:
            async with semaphore:
                jobs = await collector.collect(board_token)
            return (
                BoardRunStatus(
                    board_token=board_token,
                    healthy=True,
                    jobs_collected=len(jobs),
                ),
                jobs,
            )
        except CollectorError as exc:
            logger.error(
                "board_collection_failed",
                source=exc.source,
                board_token=board_token,
                status_code=exc.status_code,
                retryable=exc.retryable,
                error=str(exc),
            )
            return (
                BoardRunStatus(
                    board_token=board_token,
                    healthy=False,
                    jobs_collected=0,
                    error=str(exc),
                    status_code=exc.status_code,
                ),
                [],
            )
        except Exception as exc:
            logger.exception(
                "board_collection_unexpected_error",
                board_token=board_token,
                error=str(exc),
            )
            return (
                BoardRunStatus(
                    board_token=board_token,
                    healthy=False,
                    jobs_collected=0,
                    error="Unexpected collector error",
                ),
                [],
            )


def deduplicate_jobs(jobs: list[NormalizedJob]) -> list[NormalizedJob]:
    """Conservatively remove exact source IDs or exact normalized application URLs."""
    seen_source_ids: set[str] = set()
    seen_apply_urls: set[str] = set()
    unique: list[NormalizedJob] = []

    for job in jobs:
        source_key = job.canonical_key.casefold()
        apply_key = _normalize_url(str(job.apply_url))
        if source_key in seen_source_ids or apply_key in seen_apply_urls:
            continue
        seen_source_ids.add(source_key)
        seen_apply_urls.add(apply_key)
        unique.append(job)
    return unique


def _normalize_url(value: str) -> str:
    parts = urlsplit(value)
    query = [
        (key, item)
        for key, item in parse_qsl(parts.query, keep_blank_values=True)
        if not re.match(r"^(utm_|ref$|source$)", key, flags=re.IGNORECASE)
    ]
    return urlunsplit(
        (
            parts.scheme.casefold(),
            parts.netloc.casefold(),
            parts.path.rstrip("/"),
            urlencode(sorted(query)),
            "",
        )
    )
