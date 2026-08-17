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

from app.collectors.ashby import AshbyCollector
from app.collectors.base import CollectorBatch
from app.collectors.board_imports import (
    CutshortImportCollector,
    HiristImportCollector,
    InstahyreImportCollector,
    WellfoundImportCollector,
    YCJobsImportCollector,
)
from app.collectors.errors import CollectorError
from app.collectors.greenhouse import GreenhouseCollector
from app.collectors.indeed import IndeedCollector, IndeedImportCollector
from app.collectors.lever import LeverCollector
from app.collectors.linkedin_import import LinkedInImportCollector
from app.collectors.naukri import NaukriCollector, NaukriImportCollector
from app.collectors.serpapi import SerpApiGoogleJobsCollector
from app.collectors.smartrecruiters import SmartRecruitersCollector
from app.collectors.yc_jobs import YCPublicJobsCollector
from app.config.settings import Settings
from app.email.renderer import render_jobs_email
from app.email.sender import SMTPEmailSender
from app.job_filters import filter_notification_jobs
from app.matching.resume import load_candidate_profile, load_resume_text, score_job
from app.matching.resume_tailor import tailor_resumes_for_jobs
from app.people.apollo_client import ApolloError, ApolloPeopleClient
from app.people.apollo_csv_import import attach_apollo_contacts, load_apollo_contacts
from app.people.apollo_research import ApolloResearchSummary, research_people_with_apollo
from app.people.google_people import research_people_with_google
from app.people.research_import import attach_people_research, load_people_research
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
    jobs_emailed: int = Field(default=0, ge=0)
    email_skipped_reason: str | None = None
    jobs_filtered_out: int = Field(default=0, ge=0)
    filter_reasons: dict[str, int] = Field(default_factory=dict)
    jobs_with_contacts: int = Field(default=0, ge=0)
    contacts_attached: int = Field(default=0, ge=0)
    resumes_tailored: int = Field(default=0, ge=0)
    tailored_resume_paths: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SourceOperation:
    source: JobSource
    identifier: str
    collect: Callable[[], Awaitable[CollectorBatch]]


class JobDiscoveryPipeline:
    """Run configured source operations together and isolate each source failure."""

    def __init__(
        self,
        settings: Settings,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._now = now or (lambda: datetime.now(UTC))
        self._greenhouse_semaphore = asyncio.Semaphore(settings.greenhouse_max_concurrency)

    async def run(
        self,
        *,
        sources: set[JobSource] | None = None,
        naukri_path: Path | None = None,
        indeed_path: Path | None = None,
        linkedin_path: Path | None = None,
        wellfound_path: Path | None = None,
        yc_jobs_path: Path | None = None,
        instahyre_path: Path | None = None,
        cutshort_path: Path | None = None,
        hirist_path: Path | None = None,
        people_research_path: Path | None = None,
        apollo_csv_path: Path | None = None,
        apollo_research: bool | None = None,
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
        started_at = self._now()
        operations = self._build_operations(
            selected_sources,
            naukri_path=naukri_path,
            indeed_path=indeed_path,
            linkedin_path=linkedin_path,
            wellfound_path=wellfound_path,
            yc_jobs_path=yc_jobs_path,
            instahyre_path=instahyre_path,
            cutshort_path=cutshort_path,
            hirist_path=hirist_path,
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
        filtered = filter_notification_jobs(
            collected,
            now=self._now(),
            max_age_days=self._settings.notification_max_age_days,
            ai_jd_keywords=self._settings.jd_keywords,
            allowed_locations=self._settings.allowed_notification_locations,
        )
        unique_jobs = deduplicate_jobs(filtered.jobs)
        ranked_jobs = [RankedJob(job=job) for job in unique_jobs]
        jobs_below_score = 0

        if self._settings.resume_path is not None:
            profile = await load_candidate_profile(
                self._settings.resume_path,
                preferred_locations=tuple(self._settings.allowed_notification_locations),
            )
            for ranked_job in ranked_jobs:
                ranked_job.match = score_job(ranked_job.job, profile)
            minimum = self._settings.resume_min_score
            if minimum:
                kept = [
                    ranked_job
                    for ranked_job in ranked_jobs
                    if ranked_job.match and ranked_job.match.overall_score >= minimum
                ]
                jobs_below_score = len(ranked_jobs) - len(kept)
                ranked_jobs = kept
            logger.info(
                "resume_scoring_complete",
                scored=len(unique_jobs),
                below_minimum=jobs_below_score,
                minimum=minimum,
            )

        research_path = people_research_path or self._settings.people_research_path
        jobs_with_contacts = 0
        contacts_attached = 0
        if research_path is not None:
            research = await load_people_research(
                research_path,
                max_file_size_mb=self._settings.people_research_max_file_size_mb,
            )
            jobs_with_contacts, contacts_attached = attach_people_research(
                ranked_jobs,
                research,
            )

        csv_path = apollo_csv_path or self._settings.apollo_export_path
        if csv_path is not None:
            contacts_by_company = await load_apollo_contacts(
                csv_path,
                max_file_size_mb=self._settings.people_research_max_file_size_mb,
            )
            csv_jobs, csv_contacts = attach_apollo_contacts(ranked_jobs, contacts_by_company)
            jobs_with_contacts += csv_jobs
            contacts_attached += csv_contacts

        use_apollo = (
            self._settings.apollo_auto_research if apollo_research is None else apollo_research
        )
        if use_apollo and self._settings.apollo_configured and ranked_jobs:
            summary = await self._research_with_apollo(ranked_jobs)
            jobs_with_contacts += summary.jobs_with_contacts
            contacts_attached += summary.contacts_attached

        if (
            self._settings.google_people_search_enabled
            and self._settings.serpapi_api_key.get_secret_value()
            and ranked_jobs
        ):
            # Free fallback for companies no Apollo export covers. Failures never fail
            # the run; the email is still worth sending without contacts.
            try:
                google_jobs_count, google_contacts = await research_people_with_google(
                    ranked_jobs,
                    api_key=self._settings.serpapi_api_key.get_secret_value(),
                    country=self._settings.serpapi_country,
                    max_companies=self._settings.google_people_max_companies,
                    timeout_seconds=self._settings.http_timeout_seconds,
                    cache_path=self._settings.google_people_cache_path,
                )
            except Exception as exc:
                logger.warning("google_people_research_unavailable", error=str(exc))
            else:
                jobs_with_contacts += google_jobs_count
                contacts_attached += google_contacts

        resumes_tailored = 0
        tailored_resume_paths: list[str] = []
        if (
            self._settings.resume_tailor_enabled
            and self._settings.gemini_configured
            and self._settings.resume_path is not None
            and ranked_jobs
        ):
            # Tailoring never fails the run; the email is still worth sending without it.
            try:
                resume_text = await load_resume_text(self._settings.resume_path)
                tailoring = await tailor_resumes_for_jobs(
                    _best_matches_first(ranked_jobs),
                    resume_text=resume_text,
                    api_key=self._settings.gemini_api_key.get_secret_value(),
                    output_dir=self._settings.resume_tailor_output_dir,
                    model=self._settings.resume_tailor_model,
                    max_jobs=self._settings.resume_tailor_max_jobs,
                    max_concurrency=self._settings.resume_tailor_concurrency,
                )
            except Exception as exc:
                logger.warning("resume_tailoring_unavailable", error=str(exc))
            else:
                resumes_tailored = tailoring.resumes_written
                tailored_resume_paths = [str(item.path) for item in tailoring.written]

        source_duplicates = sum(status.duplicate_records for status in statuses)
        duplicates_removed = len(collected) - len(unique_jobs) + source_duplicates
        email_sent = False
        jobs_emailed = 0
        email_skipped_reason = None

        if send_email:
            if len(ranked_jobs) < self._settings.notification_min_jobs:
                email_skipped_reason = (
                    f"found {len(ranked_jobs)} eligible jobs; minimum is "
                    f"{self._settings.notification_min_jobs}"
                )
            else:
                email_limit = self._settings.notification_max_jobs or len(ranked_jobs)
                email_jobs = select_notification_jobs(ranked_jobs, limit=email_limit)
                generated_at = self._now()
                html_body, plain_body = render_jobs_email(
                    email_jobs,
                    generated_at=generated_at,
                    total_jobs=len(ranked_jobs),
                )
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
                    subject=f"Recent full-time AI engineering jobs: {len(email_jobs)}",
                    html_body=html_body,
                    plain_body=plain_body,
                    attachments=[Path(path) for path in tailored_resume_paths],
                )
                email_sent = True
                jobs_emailed = len(email_jobs)

        finished_at = self._now()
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
            contacts_attached=contacts_attached,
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
            jobs_emailed=jobs_emailed,
            email_skipped_reason=email_skipped_reason,
            jobs_filtered_out=len(collected) - len(filtered.jobs),
            filter_reasons=filtered.reasons,
            jobs_with_contacts=jobs_with_contacts,
            contacts_attached=contacts_attached,
            resumes_tailored=resumes_tailored,
            tailored_resume_paths=tailored_resume_paths,
        )

    async def _research_with_apollo(self, ranked_jobs: list[RankedJob]) -> ApolloResearchSummary:
        """Look up public recruiter and engineering-leader profiles for the collected jobs.

        Apollo failures never fail the run; the email is still worth sending without contacts.
        """
        try:
            async with ApolloPeopleClient(
                api_key=self._settings.apollo_api_key.get_secret_value(),
                timeout_seconds=self._settings.http_timeout_seconds,
                max_attempts=self._settings.http_max_attempts,
            ) as client:
                return await research_people_with_apollo(
                    ranked_jobs,
                    client=client,
                    max_companies=self._settings.apollo_max_companies,
                    max_concurrency=self._settings.apollo_max_concurrency,
                    recruiter_titles=self._settings.apollo_recruiter_title_list,
                    leader_titles=self._settings.apollo_leader_title_list,
                    person_locations=self._settings.apollo_person_location_list,
                )
        except (ApolloError, ValueError) as exc:
            logger.warning("apollo_research_unavailable", error=str(exc))
            return ApolloResearchSummary()

    def _build_operations(
        self,
        sources: set[JobSource],
        *,
        naukri_path: Path | None,
        indeed_path: Path | None,
        linkedin_path: Path | None,
        wellfound_path: Path | None,
        yc_jobs_path: Path | None,
        instahyre_path: Path | None,
        cutshort_path: Path | None,
        hirist_path: Path | None,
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

        if JobSource.LEVER in sources:
            if self._settings.lever_site_names:
                operations.extend(
                    SourceOperation(
                        source=JobSource.LEVER,
                        identifier=site,
                        collect=lambda site=site: self._collect_lever(site),
                    )
                    for site in self._settings.lever_site_names
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.LEVER,
                        "configuration",
                        "LEVER_SITES is not configured",
                    )
                )

        if JobSource.ASHBY in sources:
            if self._settings.ashby_board_names:
                operations.extend(
                    SourceOperation(
                        source=JobSource.ASHBY,
                        identifier=board,
                        collect=lambda board=board: self._collect_ashby(board),
                    )
                    for board in self._settings.ashby_board_names
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.ASHBY,
                        "configuration",
                        "ASHBY_BOARDS is not configured",
                    )
                )

        if JobSource.SMARTRECRUITERS in sources:
            if self._settings.smartrecruiters_company_names:
                operations.extend(
                    SourceOperation(
                        source=JobSource.SMARTRECRUITERS,
                        identifier=company,
                        collect=lambda company=company: self._collect_smartrecruiters(company),
                    )
                    for company in self._settings.smartrecruiters_company_names
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.SMARTRECRUITERS,
                        "configuration",
                        "SMARTRECRUITERS_COMPANIES is not configured",
                    )
                )

        if JobSource.GOOGLE_JOBS in sources:
            if self._settings.serpapi_api_key.get_secret_value() and self._settings.serpapi_queries:
                operations.extend(
                    SourceOperation(
                        source=JobSource.GOOGLE_JOBS,
                        identifier=query,
                        collect=lambda query=query: self._collect_serpapi(query),
                    )
                    for query in self._settings.serpapi_queries
                )
            else:
                operations.append(
                    _configuration_failure(
                        JobSource.GOOGLE_JOBS,
                        "configuration",
                        "SERPAPI_API_KEY and SERPAPI_SEARCH_QUERIES are required",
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

        if JobSource.YC_JOBS in sources:
            import_path = yc_jobs_path or self._settings.yc_jobs_import_path
            if import_path is not None:
                operations.append(
                    SourceOperation(
                        source=JobSource.YC_JOBS,
                        identifier=str(import_path),
                        collect=lambda path=import_path: self._collect_board_import(
                            JobSource.YC_JOBS, path
                        ),
                    )
                )
            else:
                operations.append(
                    SourceOperation(
                        source=JobSource.YC_JOBS,
                        identifier="india",
                        collect=self._collect_yc_public,
                    )
                )

        import_sources = (
            (
                JobSource.WELLFOUND,
                wellfound_path or self._settings.wellfound_import_path,
                "WELLFOUND_IMPORT_PATH",
            ),
            (
                JobSource.INSTAHYRE,
                instahyre_path or self._settings.instahyre_import_path,
                "INSTAHYRE_IMPORT_PATH",
            ),
            (
                JobSource.CUTSHORT,
                cutshort_path or self._settings.cutshort_import_path,
                "CUTSHORT_IMPORT_PATH",
            ),
            (
                JobSource.HIRIST,
                hirist_path or self._settings.hirist_import_path,
                "HIRIST_IMPORT_PATH",
            ),
        )
        for source, import_path, setting_name in import_sources:
            if source not in sources:
                continue
            if import_path is None:
                operations.append(
                    _configuration_failure(
                        source,
                        "configuration",
                        f"{setting_name} is not configured",
                    )
                )
            else:
                operations.append(
                    SourceOperation(
                        source=source,
                        identifier=str(import_path),
                        collect=lambda source=source, path=import_path: self._collect_board_import(
                            source, path
                        ),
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

    async def _collect_lever(self, site: str) -> CollectorBatch:
        async with LeverCollector(
            timeout_seconds=self._settings.http_timeout_seconds,
            max_attempts=self._settings.http_max_attempts,
        ) as collector:
            return await collector.collect_batch(site)

    async def _collect_ashby(self, board: str) -> CollectorBatch:
        async with AshbyCollector(
            timeout_seconds=self._settings.http_timeout_seconds,
            max_attempts=self._settings.http_max_attempts,
        ) as collector:
            return await collector.collect_batch(board)

    async def _collect_smartrecruiters(self, company: str) -> CollectorBatch:
        async with SmartRecruitersCollector(
            timeout_seconds=self._settings.http_timeout_seconds,
            max_attempts=self._settings.http_max_attempts,
        ) as collector:
            return await collector.collect_batch(company)

    async def _collect_serpapi(self, query: str) -> CollectorBatch:
        async with SerpApiGoogleJobsCollector(
            api_key=self._settings.serpapi_api_key.get_secret_value(),
            location=self._settings.serpapi_location,
            country=self._settings.serpapi_country,
            max_pages=self._settings.serpapi_pages_per_query,
            provider=self._settings.google_jobs_api_provider,
            timeout_seconds=self._settings.http_timeout_seconds,
            max_attempts=self._settings.http_max_attempts,
        ) as collector:
            return await collector.collect(query)

    async def _collect_yc_public(self) -> CollectorBatch:
        async with YCPublicJobsCollector(
            timeout_seconds=self._settings.http_timeout_seconds,
            max_attempts=self._settings.http_max_attempts,
        ) as collector:
            return await collector.collect()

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

    async def _collect_board_import(self, source: JobSource, path: Path) -> CollectorBatch:
        collector_types = {
            JobSource.WELLFOUND: WellfoundImportCollector,
            JobSource.YC_JOBS: YCJobsImportCollector,
            JobSource.INSTAHYRE: InstahyreImportCollector,
            JobSource.CUTSHORT: CutshortImportCollector,
            JobSource.HIRIST: HiristImportCollector,
        }
        collector = collector_types[source](max_file_size_mb=self._settings.import_max_file_size_mb)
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


def select_notification_jobs(jobs: list[RankedJob], *, limit: int) -> list[RankedJob]:
    """Order jobs for the email, best resume match first when scores are available.

    Without scores this interleaves sources round-robin, so one large company board
    cannot crowd out every other source.
    """
    if limit < 1:
        raise ValueError("notification limit must be at least 1")
    limit = min(limit, len(jobs))

    if any(ranked_job.match is not None for ranked_job in jobs):
        ranked = sorted(
            jobs,
            key=lambda item: (
                item.match.overall_score if item.match else -1,
                item.job.posted_at or datetime.min.replace(tzinfo=UTC),
            ),
            reverse=True,
        )
        return ranked[:limit]

    buckets: dict[JobSource, list[RankedJob]] = {}
    for ranked_job in jobs:
        buckets.setdefault(ranked_job.job.source, []).append(ranked_job)

    selected: list[RankedJob] = []
    index = 0
    while len(selected) < limit:
        added = False
        for source_jobs in buckets.values():
            if index < len(source_jobs):
                selected.append(source_jobs[index])
                added = True
                if len(selected) == limit:
                    break
        if not added:
            break
        index += 1
    return selected


def _best_matches_first(jobs: list[RankedJob]) -> list[RankedJob]:
    """Order by resume match score so tailoring spends its quota on the closest fits."""
    return sorted(
        jobs,
        key=lambda item: (
            item.match.overall_score if item.match else -1,
            item.job.posted_at or datetime.min.replace(tzinfo=UTC),
        ),
        reverse=True,
    )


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
