import asyncio
import csv
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from pydantic import ValidationError

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.collectors.json_feed import extract_record_list
from app.collectors.record_normalizer import JobFieldAliases, normalize_record
from app.schemas.job import JobSource, NormalizedJob

logger = structlog.get_logger(__name__)


class LinkedInImportCollector:
    """Import user-provided LinkedIn job exports without automating LinkedIn."""

    source = JobSource.LINKEDIN_IMPORT
    aliases = JobFieldAliases(
        external_id=("job_id", "jobId", "id", "linkedinJobId"),
        title=("title", "job_title", "jobTitle", "position"),
        company=("company", "company_name", "companyName", "organization"),
        location=("location", "job_location", "jobLocation"),
        description=("description", "job_description", "jobDescription", "snippet"),
        job_url=("job_url", "jobUrl", "url", "linkedin_url", "linkedinUrl", "detailUrl"),
        apply_url=("apply_url", "applyUrl", "external_apply_url", "externalApplyUrl"),
        posted_at=("posted_at", "postedAt", "date", "publishedAt", "listedAt"),
    )

    def __init__(
        self,
        *,
        max_file_size_mb: int = 25,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._max_file_size_bytes = max_file_size_mb * 1024 * 1024
        self._now = now or (lambda: datetime.now(UTC))

    async def collect(self, path: Path) -> CollectorBatch:
        try:
            records = await asyncio.to_thread(
                _load_records,
                path,
                self._max_file_size_bytes,
            )
        except (OSError, UnicodeError, csv.Error, json.JSONDecodeError, ValueError) as exc:
            raise CollectorError(
                source=self.source,
                message=f"LinkedIn import failed: {exc}",
                retryable=False,
                details={"path": str(path)},
            ) from exc

        jobs: list[NormalizedJob] = []
        skipped_records = 0
        duplicate_records = 0
        seen_source_ids: set[str] = set()
        seen_urls: set[str] = set()
        scraped_at = self._now()

        for index, record in enumerate(records):
            if not isinstance(record, Mapping):
                skipped_records += 1
                logger.warning(
                    "linkedin_record_skipped",
                    record_index=index,
                    reason="record is not an object",
                )
                continue
            try:
                job = normalize_record(
                    record,
                    source=self.source,
                    ats="linkedin",
                    aliases=self.aliases,
                    scraped_at=scraped_at,
                )
            except (ValidationError, ValueError) as exc:
                skipped_records += 1
                logger.warning(
                    "linkedin_record_skipped",
                    record_index=index,
                    reason=str(exc),
                )
                continue

            source_id = job.canonical_key.casefold()
            job_url = str(job.job_url).rstrip("/").casefold()
            if source_id in seen_source_ids or job_url in seen_urls:
                duplicate_records += 1
                continue
            seen_source_ids.add(source_id)
            seen_urls.add(job_url)
            jobs.append(job)

        logger.info(
            "linkedin_import_complete",
            path=str(path),
            jobs_collected=len(jobs),
            skipped_records=skipped_records,
            duplicate_records=duplicate_records,
        )
        return CollectorBatch(
            source=self.source,
            identifier=str(path),
            jobs=jobs,
            skipped_records=skipped_records,
            duplicate_records=duplicate_records,
        )


def _load_records(path: Path, max_file_size_bytes: int) -> list[Any]:
    if not path.exists():
        raise ValueError(f"file does not exist: {path}")
    if not path.is_file():
        raise ValueError(f"path is not a file: {path}")
    if path.stat().st_size > max_file_size_bytes:
        raise ValueError("file exceeds the configured size limit")

    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return [
                {key: value for key, value in row.items() if key is not None}
                for row in csv.DictReader(handle)
            ]
    if suffix == ".json":
        with path.open("r", encoding="utf-8-sig") as handle:
            payload = json.load(handle)
        return extract_record_list(payload, source=JobSource.LINKEDIN_IMPORT, identifier=str(path))
    raise ValueError("only .csv and .json LinkedIn exports are supported")
