import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import structlog
from pydantic import ValidationError

from app.collectors.file_import import load_tabular_records
from app.people.apollo_research import normalize_company
from app.schemas.job import NormalizedJob
from app.schemas.matching import RankedJob
from app.schemas.people import ContactType, PotentialContact, ResearchConfidence

logger = structlog.get_logger(__name__)

MAX_CONTACT_RECORDS = 5000

_NAME_ALIASES = ("name", "fullname", "personname", "contactname")
_FIRST_NAME_ALIASES = ("firstname", "givenname")
_LAST_NAME_ALIASES = ("lastname", "surname", "familyname")
_TITLE_ALIASES = ("title", "jobtitle", "persontitle", "position")
_COMPANY_ALIASES = (
    "company",
    "companyname",
    "organization",
    "organisation",
    "employer",
    "companynameforemails",
    "account",
    "accountname",
)
_LINKEDIN_ALIASES = (
    "personlinkedinurl",
    "linkedinurl",
    "linkedin",
    "personlinkedin",
    "profileurl",
    "linkedinprofile",
)
_WEBSITE_ALIASES = ("website", "companywebsite", "companyurl", "companylinkedinurl")
_CITY_ALIASES = ("city", "personcity")
_STATE_ALIASES = ("state", "personstate", "region")
_COUNTRY_ALIASES = ("country", "personcountry")
_DEPARTMENT_ALIASES = ("departments", "department", "function")

_RECRUITER_HINTS = (
    "recruit",
    "talent",
    "sourcer",
    "people operations",
    "hr business partner",
    "human resources",
    "staffing",
)
_LEADER_HINTS = (
    "head",
    "director",
    "vp",
    "vice president",
    "chief",
    "cto",
    "manager",
    "lead",
    "principal",
    "founder",
)


async def load_apollo_contacts(
    path: Path,
    *,
    max_file_size_mb: int = 5,
) -> dict[str, list[PotentialContact]]:
    """Read Apollo web exports into contacts grouped by normalized company name.

    `path` may be a single export or a directory of them. A directory merges every
    CSV and XLSX inside it, so exports accumulate across sessions instead of each one
    replacing the last.
    """
    return await asyncio.to_thread(
        _load_apollo_contacts,
        path,
        max_file_size_bytes=max_file_size_mb * 1024 * 1024,
    )


def attach_apollo_contacts(
    jobs: Sequence[RankedJob],
    contacts_by_company: Mapping[str, list[PotentialContact]],
) -> tuple[int, int]:
    """Attach up to two exported contacts per job, matching on normalized company name."""
    jobs_with_contacts = 0
    contacts_attached = 0

    for ranked_job in jobs:
        if ranked_job.people:
            continue
        company_key = normalize_company(ranked_job.job.company)
        contacts = contacts_by_company.get(company_key)
        if not contacts:
            contacts = _fuzzy_lookup(company_key, contacts_by_company)
        if not contacts:
            continue
        attached: list[PotentialContact] = []
        for contact in contacts[:2]:
            copied = contact.model_copy(deep=True)
            # The export-time draft cannot know which job it lands on, so it is
            # rewritten here to name the exact opening once the match is made.
            copied.message_draft = _job_message_draft(copied, job=ranked_job.job)
            attached.append(copied)
        ranked_job.people = attached
        jobs_with_contacts += 1
        contacts_attached += len(ranked_job.people)

    logger.info(
        "apollo_csv_contacts_attached",
        companies=len(contacts_by_company),
        jobs_with_contacts=jobs_with_contacts,
        contacts_attached=contacts_attached,
    )
    return jobs_with_contacts, contacts_attached


def _fuzzy_lookup(
    company_key: str,
    contacts_by_company: Mapping[str, list[PotentialContact]],
) -> list[PotentialContact] | None:
    if not company_key:
        return None
    for key, contacts in contacts_by_company.items():
        if key and (key in company_key or company_key in key):
            return contacts
    return None


def _load_apollo_contacts(
    path: Path,
    *,
    max_file_size_bytes: int,
) -> dict[str, list[PotentialContact]]:
    if not path.exists():
        raise ValueError(f"Apollo export does not exist: {path}")

    exports = _export_files(path)
    if not exports:
        if path.is_dir():
            # A configured but not-yet-populated export folder is a normal starting state,
            # so the run continues without contacts rather than failing.
            logger.warning("apollo_export_folder_empty", path=str(path))
            return {}
        raise ValueError(f"no CSV or XLSX Apollo exports found in {path}")

    grouped: dict[str, list[PotentialContact]] = {}
    skipped = 0
    for export in exports:
        if export.stat().st_size > max_file_size_bytes:
            raise ValueError(f"Apollo export exceeds the configured size limit: {export.name}")
        for record in load_tabular_records(export, max_records=MAX_CONTACT_RECORDS):
            values = {_normalize_key(key): value for key, value in record.items() if key}
            contact = _build_contact(values)
            if contact is None:
                skipped += 1
                continue
            bucket = grouped.setdefault(normalize_company(contact.organization), [])
            if any(str(existing.linkedin_url) == str(contact.linkedin_url) for existing in bucket):
                continue
            bucket.append(contact)

    for bucket in grouped.values():
        bucket.sort(key=lambda item: item.contact_type is not ContactType.RECRUITER)

    if not grouped:
        raise ValueError(
            "Apollo export contained no usable contacts; a name, title, company, and "
            "person LinkedIn URL are required on each row"
        )
    logger.info(
        "apollo_csv_loaded",
        files=len(exports),
        companies=len(grouped),
        contacts=sum(len(bucket) for bucket in grouped.values()),
        skipped_rows=skipped,
    )
    return grouped


def _export_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    return sorted(
        item
        for item in path.iterdir()
        if item.is_file() and item.suffix.casefold() in {".csv", ".xlsx"}
    )


def _build_contact(values: Mapping[str, Any]) -> PotentialContact | None:
    linkedin_url = _first(values, _LINKEDIN_ALIASES)
    if not linkedin_url.startswith(("http://", "https://")):
        if linkedin_url.startswith("www.linkedin.com") or linkedin_url.startswith("linkedin.com"):
            linkedin_url = f"https://{linkedin_url}"
        else:
            return None

    name = _first(values, _NAME_ALIASES) or " ".join(
        part
        for part in (
            _first(values, _FIRST_NAME_ALIASES),
            _first(values, _LAST_NAME_ALIASES),
        )
        if part
    )
    title = _first(values, _TITLE_ALIASES)
    organization = _first(values, _COMPANY_ALIASES)
    if not (name and title and organization):
        return None

    location = ", ".join(
        part
        for part in (
            _first(values, _CITY_ALIASES),
            _first(values, _STATE_ALIASES),
            _first(values, _COUNTRY_ALIASES),
        )
        if part
    )
    contact_type = _contact_type(title, _first(values, _DEPARTMENT_ALIASES))
    evidence = [linkedin_url]
    website = _first(values, _WEBSITE_ALIASES)
    if website.startswith(("http://", "https://")):
        evidence.append(website)

    try:
        return PotentialContact(
            name=name[:200],
            title=title[:300],
            organization=organization[:300],
            contact_type=contact_type,
            linkedin_url=linkedin_url,
            location=location[:300],
            why_relevant=(
                f"{title} at {organization}. Exported from an Apollo people search for "
                f"this employer."
            )[:1000],
            research_summary=(
                "Loaded from an Apollo web export. Public profile fields only; any email "
                "or phone column in the export was ignored."
            ),
            evidence_urls=evidence[:5],
            confidence=ResearchConfidence.MEDIUM,
            message_draft=_message_draft(name, title=title, organization=organization),
            provider="apollo",
        )
    except ValidationError as exc:
        logger.warning("apollo_csv_row_rejected", organization=organization, error=str(exc))
        return None


def _job_message_draft(contact: PotentialContact, *, job: NormalizedJob) -> str:
    """Draft an unsent note naming the exact opening; the ask differs by contact type.

    Recruiters own screening, so they get a conversation ask. Engineers and leaders
    can refer, so they get a referral-or-redirect ask.
    """
    first_name = contact.name.split()[0] if contact.name.split() else contact.name
    if contact.contact_type is ContactType.RECRUITER:
        ask = "Would you be open to a short conversation about the role?"
    else:
        ask = (
            "Would you be open to a quick chat, or to pointing me to the right "
            "person for a referral?"
        )
    return (
        f"Hi {first_name}, I saw the {job.title} opening at {job.company} and it lines "
        f"up closely with what I have been building: production LLM and agent systems, "
        f"including RAG pipelines and tool-using agents. {ask}"
    )[:2000]


def _message_draft(name: str, *, title: str, organization: str) -> str:
    first_name = name.split()[0] if name.split() else name
    return (
        f"Hi {first_name}, I saw {organization} is hiring on the AI engineering side and "
        f"wanted to reach out given your work as {title}. I have been building production "
        f"LLM and agent systems, including RAG pipelines and tool-using agents. Would you "
        f"be open to a short conversation about the team's current openings?"
    )[:2000]


def _contact_type(title: str, department: str) -> ContactType:
    haystack = f"{title} {department}".casefold()
    if any(hint in haystack for hint in _RECRUITER_HINTS):
        return ContactType.RECRUITER
    if any(hint in haystack for hint in _LEADER_HINTS):
        return ContactType.ENGINEERING_LEADER
    return ContactType.TEAM_MEMBER


def _first(values: Mapping[str, Any], aliases: Sequence[str]) -> str:
    for alias in aliases:
        value = values.get(alias)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value is not None and not isinstance(value, str):
            text = str(value).strip()
            if text:
                return text
    return ""


def _normalize_key(value: str) -> str:
    return "".join(char for char in value.casefold() if char.isalnum())
