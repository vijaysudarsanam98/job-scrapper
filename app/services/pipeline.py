import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import structlog
from pydantic import BaseModel, ConfigDict, Field

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.collectors.greenhouse import GreenhouseCollector
from app.collectors.indeed import IndeedCollector, IndeedImportCollector
from app.collectors.linkedin_import import LinkedInImportCollector
from app.collectors.naukri import NaukriCollector, NaukriImportCollector
from app.config.settings import Settings
from app.email.renderer import render_jobs_email
from app.email.sender import SMTPEmailSender
from app.schemas.job import JobSource, JobSourceReference, NormalizedJob
from app.schemas.matching import RankedJob

logger = structlog.get_logger(__name__)


class SourceRunStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: JobSource
    identifier: str
    healthy: bool
    jobs_collected: int = Field(ge=0)
    skipped_records: int = Field(default=0, ge=0)
    duplicate_records: int = Field(default=0, ge=0)
    error: str | None = None
    status_code: int | None = None


class BoardRunStatus(BaseModel):
    """Backward-compatible Greenhouse status returned by the existing endpoint."""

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
    source_statuses: list[SourceRunStatus]
    board_statuses: list[BoardRunStatus]
    jobs: list[RankedJob]
    duplicates_removed: int = Field(ge=0)
    email_sent: bool


@dataclass(frozen=True, slots=True)
class SourceOperation:
    source: JobSource
    identifier: str
    collect: Callable[[], Awaitable[CollectorBatch]]


class JobDiscoveryPipeline:
    """Run configured source operations together and isolate each source failure."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._greenhouse_semaphore = asyncio.Semaphore(settings.greenhouse_max_concurrency)

    async def run(
        self,
        *,
        sources: set[JobSource] | None = None,
        naukri_path: Path | None = None,
        indeed_path: Path | None = None,
        linkedin_path: Path | None = None,
        send_email: bool = False,
    ) -> PipelineRunResult:
        selected_sources = sources if sources is not None else self._settings.configured_sources
        if not selected_sources:
            raise ValueError("At least one source must be enabled")
        if send_email and not self._settings.smtp_configured:
            raise ValueError(
                "SMTP_HOST, EMAIL_FROM, and EMAIL_RECIPIENTS are required to send email"
            )

        run_id = str(uuid.uuid4())
        started_at = datetime.now(UTC)
        operations = self._build_operations(
            selected_sources,
            naukri_path=naukri_path,
            indeed_path=indeed_path,
            linkedin_path=linkedin_path,
        )
        logger.info(
            "pipeline_started",
            run_id=run_id,
            sources=sorted(source.value for source in selected_sources),
            operations=len(operations),
            send_email=send_email,
        )

        results = await execute_source_operations(
            operations,
            max_concurrency=self._settings.source_max_concurrency,
        )
        statuses = [status for status, _ in results]
        collected = [job for _, jobs in results for job in jobs]
        unique_jobs = deduplicate_jobs(collected)
        ranked_jobs = [RankedJob(job=job) for job in unique_jobs]
        source_duplicates = sum(status.duplicate_records for status in statuses)
        duplicates_removed = len(collected) - len(unique_jobs) + source_duplicates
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
        board_statuses = [
            BoardRunStatus(
                board_token=status.identifier,
                healthy=status.healthy,
                jobs_collected=status.jobs_collected,
                error=status.error,
                status_code=status.status_code,
            )
            for status in statuses
            if status.source is JobSource.GREENHOUSE
        ]
        logger.info(
            "pipeline_finished",
            run_id=run_id,
            jobs_collected=len(collected),
            unique_jobs=len(unique_jobs),
            failed_operations=sum(not status.healthy for status in statuses),
            email_sent=email_sent,
        )
        return PipelineRunResult(
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            source_statuses=statuses,
            board_statuses=board_statuses,
            jobs=ranked_jobs,
            duplicates_removed=duplicates_removed,
            email_sent=email_sent,
        )

    def _build_operations(
        self,
        sources: set[JobSource],
        *,
        naukri_path: Path | None,
        indeed_path: Path | None,
        linkedin_path: Path | None,
    ) -> list[SourceOperation]:
        operations: list[SourceOperation] = []

        if JobSource.GREENHOUSE in sources:
            if self._settings.board_tokens:
                operations.extend(
                    SourceOperation(
                        source=JobSource.GREENHOUSE,
                        identifier=token,
                        collect=lambda token=token: self._collect_greenhouse(token),
                    )
                    for token in self._settings.board_tokens
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.GREENHOUSE,
                        "configuration",
                        "GREENHOUSE_BOARD_TOKENS is not configured",
                    )
                )

        if JobSource.NAUKRI in sources:
            import_path = naukri_path or self._settings.naukri_import_path
            if import_path is not None:
                operations.append(
                    SourceOperation(
                        source=JobSource.NAUKRI,
                        identifier=str(import_path),
                        collect=lambda path=import_path: self._collect_naukri_import(path),
                    )
                )
            elif self._settings.naukri_feed_url:
                operations.append(
                    SourceOperation(
                        source=JobSource.NAUKRI,
                        identifier=_safe_endpoint_identifier(self._settings.naukri_feed_url),
                        collect=self._collect_naukri,
                    )
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.NAUKRI,
                        "configuration",
                        "NAUKRI_IMPORT_PATH or an authorized NAUKRI_FEED_URL is required",
                    )
                )

        if JobSource.INDEED in sources:
            import_path = indeed_path or self._settings.indeed_import_path
            if import_path is not None:
                operations.append(
                    SourceOperation(
                        source=JobSource.INDEED,
                        identifier=str(import_path),
                        collect=lambda path=import_path: self._collect_indeed_import(path),
                    )
                )
            elif self._settings.indeed_feed_url:
                operations.append(
                    SourceOperation(
                        source=JobSource.INDEED,
                        identifier=_safe_endpoint_identifier(self._settings.indeed_feed_url),
                        collect=self._collect_indeed,
                    )
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.INDEED,
                        "configuration",
                        "INDEED_IMPORT_PATH or an authorized INDEED_FEED_URL is required",
                    )
                )

        if JobSource.LINKEDIN_IMPORT in sources:
            import_path = linkedin_path or self._settings.linkedin_import_path
            if import_path is not None:
                operations.append(
                    SourceOperation(
                        source=JobSource.LINKEDIN_IMPORT,
                        identifier=str(import_path),
                        collect=lambda path=import_path: self._collect_linkedin(path),
                    )
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.LINKEDIN_IMPORT,
                        "configuration",
                        "LINKEDIN_IMPORT_PATH is not configured",
                    )
                )

        return operations

    async def _collect_greenhouse(self, board_token: str) -> CollectorBatch:
        async with (
            self._greenhouse_semaphore,
            GreenhouseCollector(
                timeout_seconds=self._settings.http_timeout_seconds,
                max_attempts=self._settings.http_max_attempts,
            ) as collector,
        ):
            return await collector.collect_batch(board_token)

    async def _collect_naukri(self) -> CollectorBatch:
        try:
            collector = NaukriCollector(
                feed_url=self._settings.naukri_feed_url,
                api_token=self._settings.naukri_feed_token.get_secret_value(),
                keywords=self._settings.keywords,
                locations=self._settings.locations,
                timeout_seconds=self._settings.http_timeout_seconds,
                max_attempts=self._settings.http_max_attempts,
            )
        except ValueError as exc:
            raise CollectorError(source=JobSource.NAUKRI, message=str(exc)) from exc
        async with collector:
            return await collector.collect()

    async def _collect_naukri_import(self, path: Path) -> CollectorBatch:
        collector = NaukriImportCollector(max_file_size_mb=self._settings.import_max_file_size_mb)
        return await collector.collect(path)

    async def _collect_indeed(self) -> CollectorBatch:
        try:
            collector = IndeedCollector(
                feed_url=self._settings.indeed_feed_url,
                api_token=self._settings.indeed_feed_token.get_secret_value(),
                keywords=self._settings.keywords,
                locations=self._settings.locations,
                timeout_seconds=self._settings.http_timeout_seconds,
                max_attempts=self._settings.http_max_attempts,
            )
        except ValueError as exc:
            raise CollectorError(source=JobSource.INDEED, message=str(exc)) from exc
        async with collector:
            return await collector.collect()

    async def _collect_indeed_import(self, path: Path) -> CollectorBatch:
        collector = IndeedImportCollector(max_file_size_mb=self._settings.import_max_file_size_mb)
        return await collector.collect(path)

    async def _collect_linkedin(self, path: Path) -> CollectorBatch:
        collector = LinkedInImportCollector(
            max_file_size_mb=self._settings.linkedin_max_file_size_mb
        )
        return await collector.collect(path)


class GreenhousePipeline:
    """Compatibility wrapper for the original Greenhouse-only command and API."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pipeline = JobDiscoveryPipeline(settings)

    async def run(self, *, send_email: bool = False) -> PipelineRunResult:
        if not self._settings.board_tokens:
            raise ValueError("GREENHOUSE_BOARD_TOKENS must contain at least one board token")
        return await self._pipeline.run(
            sources={JobSource.GREENHOUSE},
            send_email=send_email,
        )


async def execute_source_operations(
    operations: list[SourceOperation],
    *,
    max_concurrency: int,
) -> list[tuple[SourceRunStatus, list[NormalizedJob]]]:
    """Execute independent collectors without allowing one failure to cancel another."""
    semaphore = asyncio.Semaphore(max_concurrency)

    async def execute(
        operation: SourceOperation,
    ) -> tuple[SourceRunStatus, list[NormalizedJob]]:
        try:
            async with semaphore:
                batch = await operation.collect()
            if batch.source is not operation.source:
                raise CollectorError(
                    source=operation.source,
                    message="collector returned a mismatched source",
                    retryable=False,
                )
            return (
                SourceRunStatus(
                    source=operation.source,
                    identifier=operation.identifier,
                    healthy=True,
                    jobs_collected=len(batch.jobs),
                    skipped_records=batch.skipped_records,
                    duplicate_records=batch.duplicate_records,
                ),
                batch.jobs,
            )
        except CollectorError as exc:
            logger.error(
                "source_collection_failed",
                source=operation.source,
                identifier=operation.identifier,
                status_code=exc.status_code,
                retryable=exc.retryable,
                error=str(exc),
            )
            return (
                SourceRunStatus(
                    source=operation.source,
                    identifier=operation.identifier,
                    healthy=False,
                    jobs_collected=0,
                    skipped_records=int(exc.details.get("skipped_records", 0)),
                    error=str(exc),
                    status_code=exc.status_code,
                ),
                [],
            )
        except Exception as exc:
            logger.exception(
                "source_collection_unexpected_error",
                source=operation.source,
                identifier=operation.identifier,
                error=str(exc),
            )
            return (
                SourceRunStatus(
                    source=operation.source,
                    identifier=operation.identifier,
                    healthy=False,
                    jobs_collected=0,
                    error="Unexpected collector error",
                ),
                [],
            )

    return await asyncio.gather(*(execute(operation) for operation in operations))


def deduplicate_jobs(jobs: list[NormalizedJob]) -> list[NormalizedJob]:
    """Conservatively combine exact identifiers, URLs, or exact rich job signatures."""
    source_ids: dict[str, int] = {}
    apply_urls: dict[str, int] = {}
    job_urls: dict[str, int] = {}
    rich_signatures: dict[str, int] = {}
    unique: list[NormalizedJob] = []

    for job in jobs:
        keys = (
            source_ids.get(job.canonical_key.casefold()),
            apply_urls.get(_normalize_url(str(job.apply_url))),
            job_urls.get(_normalize_url(str(job.job_url))),
            rich_signatures.get(_rich_signature(job)),
        )
        duplicate_index = next((index for index in keys if index is not None), None)
        if duplicate_index is not None:
            _merge_source_references(unique[duplicate_index], job)
            continue

        index = len(unique)
        unique.append(job)
        source_ids[job.canonical_key.casefold()] = index
        apply_urls[_normalize_url(str(job.apply_url))] = index
        job_urls[_normalize_url(str(job.job_url))] = index
        signature = _rich_signature(job)
        if signature:
            rich_signatures[signature] = index
    return unique


def _merge_source_references(existing: NormalizedJob, duplicate: NormalizedJob) -> None:
    known = {
        (reference.source, reference.external_id, str(reference.job_url))
        for reference in existing.source_references
    }
    for reference in duplicate.source_references:
        key = (reference.source, reference.external_id, str(reference.job_url))
        if key not in known:
            existing.source_references.append(
                JobSourceReference.model_validate(reference.model_dump())
            )
            known.add(key)


def _rich_signature(job: NormalizedJob) -> str:
    normalized_description = _normalize_text(job.description)
    if not job.location or len(normalized_description) < 150:
        return ""
    return "|".join(
        (
            _normalize_text(job.company),
            _normalize_text(job.title),
            _normalize_text(job.location),
            normalized_description,
        )
    )


def _normalize_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _normalize_url(value: str) -> str:
    parts = urlsplit(value)
    query = [
        (key, item)
        for key, item in parse_qsl(parts.query, keep_blank_values=True)
        if not re.match(r"^(utm_|ref$|source$|gh_src$)", key, flags=re.IGNORECASE)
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


def _safe_endpoint_identifier(value: str) -> str:
    parts = urlsplit(value)
    hostname = parts.hostname or "invalid-host"
    try:
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        port = ""
    return urlunsplit((parts.scheme, f"{hostname}{port}", parts.path, "", ""))


def _configuration_failure(
    source: JobSource,
    identifier: str,
    message: str,
) -> SourceOperation:
    async def fail() -> CollectorBatch:
        raise CollectorError(source=source, message=message, retryable=False)

    return SourceOperation(source=source, identifier=identifier, collect=fail)
