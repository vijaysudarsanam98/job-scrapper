import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import ValidationError

from app.schemas.matching import RankedJob
from app.schemas.people import PeopleResearchEnvelope, PotentialContact


async def load_people_research(
    path: Path,
    *,
    max_file_size_mb: int = 5,
) -> PeopleResearchEnvelope:
    """Load a bounded Apollo research handoff without retaining or copying it."""
    return await asyncio.to_thread(
        _load_people_research,
        path,
        max_file_size_bytes=max_file_size_mb * 1024 * 1024,
    )


def attach_people_research(
    jobs: list[RankedJob],
    research: PeopleResearchEnvelope,
) -> tuple[int, int]:
    """Attach contacts by exact source ID first, then by normalized public job URL."""
    by_source_id = {
        (item.source, item.external_id): item.contacts
        for item in research.jobs
        if item.source is not None and item.external_id
    }
    by_url = {_normalize_url(str(item.job_url)): item.contacts for item in research.jobs}
    jobs_with_contacts = 0
    contacts_attached = 0

    for ranked_job in jobs:
        job = ranked_job.job
        contacts = by_source_id.get((job.source, job.external_id))
        if contacts is None:
            contacts = by_url.get(_normalize_url(str(job.job_url)))
        if not contacts:
            continue
        ranked_job.people = [
            PotentialContact.model_validate(item.model_dump()) for item in contacts
        ]
        jobs_with_contacts += 1
        contacts_attached += len(contacts)
    return jobs_with_contacts, contacts_attached


def _load_people_research(
    path: Path,
    *,
    max_file_size_bytes: int,
) -> PeopleResearchEnvelope:
    if not path.exists():
        raise ValueError(f"people research file does not exist: {path}")
    if not path.is_file():
        raise ValueError(f"people research path is not a file: {path}")
    if path.suffix.casefold() != ".json":
        raise ValueError("people research must be a .json file")
    if path.stat().st_size > max_file_size_bytes:
        raise ValueError("people research file exceeds the configured size limit")
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            return PeopleResearchEnvelope.model_validate(json.load(handle))
    except (OSError, UnicodeError, json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(f"invalid people research file: {exc}") from exc


def _normalize_url(value: str) -> str:
    parts = urlsplit(value)
    query = [
        (key, item)
        for key, item in parse_qsl(parts.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_")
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
