import asyncio
import csv
import re
from collections.abc import Sequence
from pathlib import Path

import httpx
import structlog
from pydantic import ValidationError

from app.people.apollo_csv_import import _contact_type, _job_message_draft
from app.people.apollo_research import normalize_company
from app.schemas.matching import RankedJob
from app.schemas.people import ContactType, PotentialContact, ResearchConfidence

logger = structlog.get_logger(__name__)

SERPAPI_SEARCH_URL = "https://serpapi.com/search.json"

_PROFILE_PATTERN = re.compile(r"^https://[a-z0-9.]*linkedin\.com/in/", re.IGNORECASE)
_TITLE_SPLIT_PATTERN = re.compile(r"\s+[-–|]\s+")
_QUERY_TITLES = (
    '("recruiter" OR "talent acquisition" OR "engineering manager" OR "head of engineering")'
)


async def research_people_with_google(
    jobs: Sequence[RankedJob],
    *,
    api_key: str,
    country: str = "in",
    max_companies: int = 6,
    timeout_seconds: float = 20.0,
    cache_path: Path | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[int, int]:
    """Attach public LinkedIn profiles found through Google site search, one query per company.

    This is the free fallback when no Apollo export covers a company. Results come from
    public Google search snippets, so employment is inferred rather than verified; every
    contact is therefore marked LOW confidence. Discovered contacts are appended to
    `cache_path` (an Apollo-export-shaped CSV) so future runs load them from disk instead
    of spending more searches.
    """
    by_company: dict[str, list[RankedJob]] = {}
    for ranked_job in jobs:
        if ranked_job.people:
            continue
        company = ranked_job.job.company.strip()
        if not company:
            continue
        by_company.setdefault(normalize_company(company), []).append(ranked_job)

    companies = list(by_company.items())[: max(1, max_companies)]
    if not companies:
        return 0, 0

    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds))
    jobs_with_contacts = 0
    contacts_attached = 0
    cache_rows: list[tuple[str, str, str, str]] = []
    searches = 0

    try:
        for company_key, company_jobs in companies:
            display_company = company_jobs[0].job.company.strip()
            try:
                searches += 1
                selected = await _search_company(
                    client,
                    api_key=api_key,
                    country=country,
                    company_key=company_key,
                    display_company=display_company,
                )
            except _SearchAccessError as exc:
                # A key or quota failure will fail every remaining query too.
                logger.warning("google_people_search_unavailable", error=str(exc))
                break
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning(
                    "google_people_company_failed",
                    company=display_company,
                    error=str(exc),
                )
                continue

            if not selected:
                logger.info("google_people_no_contacts", company=display_company)
                continue

            for contact in selected:
                cache_rows.append(
                    (contact.name, contact.title, display_company, str(contact.linkedin_url))
                )
            for ranked_job in company_jobs:
                people: list[PotentialContact] = []
                for base in selected[:2]:
                    copied = base.model_copy(deep=True)
                    copied.message_draft = _job_message_draft(copied, job=ranked_job.job)
                    people.append(copied)
                ranked_job.people = people
                jobs_with_contacts += 1
                contacts_attached += len(people)
    finally:
        if owns_client:
            await client.aclose()

    if cache_path is not None and cache_rows:
        await asyncio.to_thread(_append_cache, cache_path, cache_rows)

    logger.info(
        "google_people_research_complete",
        searches=searches,
        jobs_with_contacts=jobs_with_contacts,
        contacts_attached=contacts_attached,
    )
    return jobs_with_contacts, contacts_attached


class _SearchAccessError(Exception):
    """The search API rejected the key or quota; retrying other companies is pointless."""


async def _search_company(
    client: httpx.AsyncClient,
    *,
    api_key: str,
    country: str,
    company_key: str,
    display_company: str,
) -> list[PotentialContact]:
    response = await client.get(
        SERPAPI_SEARCH_URL,
        params={
            "engine": "google",
            "q": f'site:linkedin.com/in "{display_company}" {_QUERY_TITLES}',
            "num": 10,
            "hl": "en",
            "gl": country,
            "api_key": api_key,
        },
    )
    if response.status_code in {401, 403, 429}:
        raise _SearchAccessError(f"SerpApi returned HTTP {response.status_code}")
    if response.is_error:
        raise ValueError(f"SerpApi returned HTTP {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("SerpApi returned an unexpected response shape")
    results = payload.get("organic_results")
    if not isinstance(results, list):
        return []

    candidates: list[PotentialContact] = []
    seen_urls: set[str] = set()
    for raw in results:
        if not isinstance(raw, dict):
            continue
        contact = _parse_result(raw, company_key=company_key, display_company=display_company)
        if contact is None:
            continue
        url = str(contact.linkedin_url).casefold()
        if url in seen_urls:
            continue
        seen_urls.add(url)
        candidates.append(contact)
    return _select_contacts(candidates)


def _parse_result(
    raw: dict,
    *,
    company_key: str,
    display_company: str,
) -> PotentialContact | None:
    link = raw.get("link")
    title = raw.get("title")
    snippet = raw.get("snippet")
    if not isinstance(link, str) or not _PROFILE_PATTERN.match(link):
        return None
    if not isinstance(title, str) or not title.strip():
        return None
    snippet = snippet if isinstance(snippet, str) else ""

    # The result must actually mention the employer; "Cloudflare" appearing nowhere in the
    # title or snippet usually means the term matched an unrelated part of the profile.
    haystack = f"{title} {snippet}".casefold()
    if display_company.casefold() not in haystack and company_key not in normalize_company(
        haystack
    ):
        return None

    # Google renders profile results as "Name - Role - Employer | LinkedIn".
    parts = [
        part.strip()
        for part in _TITLE_SPLIT_PATTERN.split(title)
        if part.strip() and part.strip().casefold() != "linkedin"
    ]
    if len(parts) < 2:
        return None
    name, role = parts[0], parts[1]
    # "Name - Cloudflare" carries no role, only the employer again.
    if normalize_company(role) == company_key:
        return None

    try:
        return PotentialContact(
            name=name[:200],
            title=role[:300],
            organization=display_company[:300],
            contact_type=_contact_type(role, ""),
            linkedin_url=link,
            why_relevant=(
                f"{role}, surfaced by a public Google search for {display_company} "
                f"hiring-related roles."
            )[:1000],
            research_summary=(
                "Found via a site:linkedin.com/in Google search through SerpApi. Employment "
                "is inferred from the public search result and is not verified; confirm the "
                "current employer on the profile before messaging."
            ),
            evidence_urls=[link],
            confidence=ResearchConfidence.LOW,
            message_draft="Draft is generated per job when the contact is attached.",
            provider="google_search",
        )
    except ValidationError as exc:
        logger.warning("google_people_result_rejected", company=display_company, error=str(exc))
        return None


def _select_contacts(candidates: list[PotentialContact]) -> list[PotentialContact]:
    """Prefer one recruiter plus one engineering contact, then backfill to two."""
    recruiters = [c for c in candidates if c.contact_type is ContactType.RECRUITER]
    others = [c for c in candidates if c.contact_type is not ContactType.RECRUITER]
    selected = recruiters[:1] + others[:1]
    for extra in recruiters[1:] + others[1:]:
        if len(selected) >= 2:
            break
        selected.append(extra)
    return selected[:2]


def _append_cache(path: Path, rows: list[tuple[str, str, str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if is_new:
            writer.writerow(["Name", "Title", "Company", "Person Linkedin Url"])
        writer.writerows(rows)
