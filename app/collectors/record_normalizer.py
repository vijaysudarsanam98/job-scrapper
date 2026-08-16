import hashlib
import html
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from bs4 import BeautifulSoup

from app.schemas.job import JobSource, NormalizedJob, WorkplaceType


@dataclass(frozen=True, slots=True)
class JobFieldAliases:
    external_id: tuple[str, ...]
    title: tuple[str, ...]
    company: tuple[str, ...]
    location: tuple[str, ...]
    description: tuple[str, ...]
    job_url: tuple[str, ...]
    apply_url: tuple[str, ...]
    posted_at: tuple[str, ...]
    employment_type: tuple[str, ...] = ()
    status: tuple[str, ...] = ()


def normalize_record(
    record: Mapping[str, Any],
    *,
    source: JobSource,
    ats: str,
    aliases: JobFieldAliases,
    scraped_at: datetime,
) -> NormalizedJob:
    values = {_normalize_key(key): value for key, value in record.items() if isinstance(key, str)}
    title = _as_text(_first_value(values, aliases.title)).strip()
    company = _as_text(_first_value(values, aliases.company)).strip()
    location = _as_text(_first_value(values, aliases.location)).strip()
    description = html_to_text(_as_text(_first_value(values, aliases.description)))
    job_url = _as_text(_first_value(values, aliases.job_url)).strip()
    apply_url = _as_text(_first_value(values, aliases.apply_url)).strip() or job_url

    if not title:
        raise ValueError("missing job title")
    if not company:
        raise ValueError("missing company")
    if not job_url:
        raise ValueError("missing job URL")

    raw_external_id = _as_text(_first_value(values, aliases.external_id)).strip()
    external_id_generated = not raw_external_id
    external_id = raw_external_id or _generated_external_id(source, job_url)
    raw_posted_at = _first_value(values, aliases.posted_at)
    raw_employment_type = _as_text(_first_value(values, aliases.employment_type)).strip()
    raw_status = _as_text(_first_value(values, aliases.status)).strip()
    active = _active_status(raw_status)
    workplace_type = detect_workplace_type(title, location)

    return NormalizedJob(
        external_id=external_id,
        title=title,
        company=company,
        location=location,
        remote=workplace_type is WorkplaceType.REMOTE,
        workplace_type=workplace_type,
        description=description,
        job_url=job_url,
        apply_url=apply_url,
        source=source,
        ats=ats,
        posted_at=parse_datetime(raw_posted_at),
        scraped_at=scraped_at,
        source_metadata={
            "external_id_generated": external_id_generated,
            "external_application": _comparable_url(apply_url) != _comparable_url(job_url),
            "raw_posted_at": _as_text(raw_posted_at) or None,
            "employment_type": raw_employment_type or None,
            "listing_status": raw_status or None,
            "active": active,
        },
    )


def html_to_text(value: str) -> str:
    decoded = value
    for _ in range(2):
        unescaped = html.unescape(decoded)
        if unescaped == decoded:
            break
        decoded = unescaped
    soup = BeautifulSoup(decoded, "html.parser")
    return "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())


def detect_workplace_type(title: str, location: str) -> WorkplaceType:
    searchable = f"{title} {location}".casefold()
    if re.search(r"\bhybrid\b", searchable):
        return WorkplaceType.HYBRID
    if re.search(r"\b(remote|work from home|wfh|distributed)\b", searchable):
        return WorkplaceType.REMOTE
    if re.search(r"\b(on[ -]?site|in office)\b", searchable):
        return WorkplaceType.ONSITE
    return WorkplaceType.UNKNOWN


def parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        timestamp = value / 1000 if value > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(timestamp, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None

    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return parse_datetime(int(text))

    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        for date_format in ("%d-%m-%Y", "%m/%d/%Y", "%d/%m/%Y", "%b %d, %Y"):
            try:
                parsed = datetime.strptime(text, date_format)
                break
            except ValueError:
                continue
        else:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _first_value(values: Mapping[str, Any], aliases: Sequence[str]) -> Any:
    for alias in aliases:
        value = values.get(_normalize_key(alias))
        if value is not None and value != "":
            return value
    return None


def _normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, Mapping):
        for key in ("name", "label", "value", "url"):
            nested = value.get(key)
            if nested is not None:
                return _as_text(nested)
        return ""
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return ", ".join(part for item in value if (part := _as_text(item)))
    return str(value)


def _generated_external_id(source: JobSource, job_url: str) -> str:
    digest = hashlib.sha256(f"{source.value}:{job_url}".encode()).hexdigest()
    return f"generated-{digest[:24]}"


def _comparable_url(value: str) -> str:
    return value.strip().rstrip("/").casefold()


def _active_status(value: str) -> bool | None:
    normalized = value.casefold().strip()
    if normalized in {"active", "listed", "open", "published"}:
        return True
    if normalized in {"closed", "expired", "unlisted", "inactive", "archived"}:
        return False
    return None
