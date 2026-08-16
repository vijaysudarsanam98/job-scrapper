import asyncio
import csv
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar
from zipfile import BadZipFile

import structlog
from pydantic import ValidationError

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.collectors.json_feed import extract_record_list
from app.collectors.record_normalizer import JobFieldAliases, normalize_record
from app.schemas.job import JobSource, NormalizedJob

logger = structlog.get_logger(__name__)


class LocalJobImportCollector:
    """Base collector for user-exported CSV, JSON, and XLSX job files."""

    source: ClassVar[JobSource]
    ats: ClassVar[str]
    aliases: ClassVar[JobFieldAliases]
    display_name: ClassVar[str]

    def __init__(
        self,
        *,
        max_file_size_mb: int = 25,
        max_records: int = 25_000,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if max_file_size_mb < 1:
            raise ValueError("max_file_size_mb must be at least 1")
        if max_records < 1:
            raise ValueError("max_records must be at least 1")
        self._max_file_size_bytes = max_file_size_mb * 1024 * 1024
        self._max_records = max_records
        self._now = now or (lambda: datetime.now(UTC))

    async def collect(self, path: Path) -> CollectorBatch:
        try:
            records = await asyncio.to_thread(
                load_job_records,
                path,
                max_file_size_bytes=self._max_file_size_bytes,
                max_records=self._max_records,
                source=self.source,
            )
        except (OSError, UnicodeError, csv.Error, json.JSONDecodeError, ValueError) as exc:
            raise CollectorError(
                source=self.source,
                message=f"{self.display_name} import failed: {exc}",
                retryable=False,
                details={"path": str(path)},
            ) from exc

        jobs: list[NormalizedJob] = []
        skipped_records = 0
        duplicate_records = 0
        seen_source_ids: set[str] = set()
        seen_job_urls: set[str] = set()
        seen_apply_urls: set[str] = set()
        scraped_at = self._now()

        for index, record in enumerate(records):
            if not isinstance(record, Mapping):
                skipped_records += 1
                logger.warning(
                    "import_record_skipped",
                    source=self.source,
                    record_index=index,
                    reason="record is not an object",
                )
                continue
            try:
                job = normalize_record(
                    record,
                    source=self.source,
                    ats=self.ats,
                    aliases=self.aliases,
                    scraped_at=scraped_at,
                )
            except (ValidationError, ValueError) as exc:
                skipped_records += 1
                logger.warning(
                    "import_record_skipped",
                    source=self.source,
                    record_index=index,
                    reason=str(exc),
                )
                continue

            source_id = job.canonical_key.casefold()
            job_url = _comparable_url(str(job.job_url))
            apply_url = _comparable_url(str(job.apply_url))
            if (
                source_id in seen_source_ids
                or job_url in seen_job_urls
                or apply_url in seen_apply_urls
            ):
                duplicate_records += 1
                continue
            seen_source_ids.add(source_id)
            seen_job_urls.add(job_url)
            seen_apply_urls.add(apply_url)
            jobs.append(job)

        logger.info(
            "job_import_complete",
            source=self.source,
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


def load_job_records(
    path: Path,
    *,
    max_file_size_bytes: int,
    max_records: int,
    source: JobSource,
) -> list[Any]:
    if not path.exists():
        raise ValueError(f"file does not exist: {path}")
    if not path.is_file():
        raise ValueError(f"path is not a file: {path}")
    if path.stat().st_size > max_file_size_bytes:
        raise ValueError("file exceeds the configured size limit")

    suffix = path.suffix.casefold()
    if suffix == ".json":
        with path.open("r", encoding="utf-8-sig") as handle:
            payload = json.load(handle)
        records = extract_record_list(payload, source=source, identifier=str(path))
    else:
        records = load_tabular_records(path, max_records=max_records)

    if len(records) > max_records:
        raise ValueError(f"file exceeds the configured {max_records:,}-record limit")
    return records


def load_tabular_records(path: Path, *, max_records: int) -> list[dict[str, Any]]:
    """Read a CSV or XLSX export into row dictionaries."""
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        return _load_csv(path, max_records=max_records)
    if suffix == ".xlsx":
        return _load_xlsx(path, max_records=max_records)
    raise ValueError("only .csv, .json, and .xlsx exports are supported")


def _load_csv(path: Path, *, max_records: int) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("CSV file does not contain a header row")
        records: list[dict[str, Any]] = []
        for row in reader:
            if len(records) >= max_records:
                raise ValueError(f"file exceeds the configured {max_records:,}-record limit")
            records.append({key: value for key, value in row.items() if key is not None})
        return records


def _load_xlsx(path: Path, *, max_records: int) -> list[dict[str, Any]]:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:  # pragma: no cover - dependency is part of production installs
        raise ValueError("XLSX support requires the openpyxl package") from exc

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except (OSError, InvalidFileException, BadZipFile, KeyError) as exc:
        raise ValueError("XLSX file could not be read") from exc

    try:
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)
        header_row = next(rows, None)
        if header_row is None:
            raise ValueError("XLSX file does not contain a header row")
        headers = [str(value).strip() if value is not None else "" for value in header_row]
        if not any(headers):
            raise ValueError("XLSX header row is empty")

        records: list[dict[str, Any]] = []
        for row in rows:
            if not any(value is not None and value != "" for value in row):
                continue
            if len(records) >= max_records:
                raise ValueError(f"file exceeds the configured {max_records:,}-record limit")
            records.append(
                {header: value for header, value in zip(headers, row, strict=False) if header}
            )
        return records
    finally:
        workbook.close()


def _comparable_url(value: str) -> str:
    return value.strip().rstrip("/").casefold()
