import asyncio
import re
from collections.abc import Sequence

import structlog
from pydantic import ValidationError

from app.people.apollo_client import ApolloError, ApolloPeopleClient, ApolloPerson
from app.schemas.matching import RankedJob
from app.schemas.people import ContactType, PotentialContact, ResearchConfidence

logger = structlog.get_logger(__name__)

DEFAULT_RECRUITER_TITLES = (
    "recruiter",
    "technical recruiter",
    "talent acquisition",
    "talent acquisition partner",
    "head of talent",
    "recruiting manager",
)
DEFAULT_LEADER_TITLES = (
    "engineering manager",
    "head of engineering",
    "director of engineering",
    "vp of engineering",
    "machine learning manager",
    "head of ai",
)

_CONTACT_TYPE_BY_ROLE = {
    "recruiter": ContactType.RECRUITER,
    "leader": ContactType.ENGINEERING_LEADER,
}


class ApolloResearchSummary:
    __slots__ = ("jobs_with_contacts", "contacts_attached", "companies_searched", "errors")

    def __init__(
        self,
        *,
        jobs_with_contacts: int = 0,
        contacts_attached: int = 0,
        companies_searched: int = 0,
        errors: int = 0,
    ) -> None:
        self.jobs_with_contacts = jobs_with_contacts
        self.contacts_attached = contacts_attached
        self.companies_searched = companies_searched
        self.errors = errors


async def research_people_with_apollo(
    jobs: Sequence[RankedJob],
    *,
    client: ApolloPeopleClient,
    max_companies: int = 25,
    max_concurrency: int = 4,
    recruiter_titles: Sequence[str] = DEFAULT_RECRUITER_TITLES,
    leader_titles: Sequence[str] = DEFAULT_LEADER_TITLES,
    person_locations: Sequence[str] = (),
) -> ApolloResearchSummary:
    """Attach up to two public Apollo contacts per job, searching once per company.

    Jobs already carrying contacts are left untouched, so a file-based handoff always
    wins over a live lookup.
    """
    by_company: dict[str, list[RankedJob]] = {}
    for ranked_job in jobs:
        if ranked_job.people:
            continue
        company = ranked_job.job.company.strip()
        if not company:
            continue
        by_company.setdefault(normalize_company(company), []).append(ranked_job)

    companies = list(by_company.items())[:max_companies]
    if not companies:
        return ApolloResearchSummary()

    semaphore = asyncio.Semaphore(max(1, max_concurrency))
    summary = ApolloResearchSummary(companies_searched=len(companies))

    async def research(company_key: str, company_jobs: list[RankedJob]) -> None:
        display_company = company_jobs[0].job.company.strip()
        async with semaphore:
            # return_exceptions keeps a failing search from orphaning its in-flight sibling,
            # which would otherwise retry against a closed client after the run finishes.
            outcomes = await asyncio.gather(
                client.search_people(
                    organization=display_company,
                    titles=recruiter_titles,
                    locations=person_locations,
                ),
                client.search_people(
                    organization=display_company,
                    titles=leader_titles,
                    locations=person_locations,
                ),
                return_exceptions=True,
            )

        for outcome in outcomes:
            if isinstance(outcome, BaseException) and not isinstance(outcome, ApolloError):
                raise outcome
        failures = [item for item in outcomes if isinstance(item, ApolloError)]
        if failures:
            summary.errors += 1
            logger.warning(
                "apollo_company_research_failed",
                company=display_company,
                status_code=failures[0].status_code,
                error=str(failures[0]),
            )
        if len(failures) == len(outcomes):
            return

        recruiters, leaders = ([] if isinstance(item, BaseException) else item for item in outcomes)

        selected = _select_people(
            recruiters=[p for p in recruiters if _company_matches(company_key, p.organization)],
            leaders=[p for p in leaders if _company_matches(company_key, p.organization)],
        )
        if not selected:
            logger.info("apollo_no_contacts_found", company=display_company)
            return

        for ranked_job in company_jobs:
            contacts: list[PotentialContact] = []
            for person, role in selected:
                contact = _build_contact(person, role=role, ranked_job=ranked_job)
                if contact is not None:
                    contacts.append(contact)
            if not contacts:
                continue
            ranked_job.people = contacts[:2]
            summary.jobs_with_contacts += 1
            summary.contacts_attached += len(ranked_job.people)

    await asyncio.gather(*(research(key, value) for key, value in companies))
    logger.info(
        "apollo_research_complete",
        companies_searched=summary.companies_searched,
        jobs_with_contacts=summary.jobs_with_contacts,
        contacts_attached=summary.contacts_attached,
        errors=summary.errors,
    )
    return summary


def _select_people(
    *,
    recruiters: list[ApolloPerson],
    leaders: list[ApolloPerson],
) -> list[tuple[ApolloPerson, str]]:
    """Prefer one recruiter and one engineering leader, then backfill from either list."""
    selected: list[tuple[ApolloPerson, str]] = []
    seen: set[str] = set()

    for people, role in ((recruiters, "recruiter"), (leaders, "leader")):
        for person in people:
            key = person.linkedin_url.casefold()
            if key in seen:
                continue
            seen.add(key)
            selected.append((person, role))
            break

    if len(selected) < 2:
        for people, role in ((recruiters, "recruiter"), (leaders, "leader")):
            for person in people:
                if len(selected) >= 2:
                    break
                key = person.linkedin_url.casefold()
                if key in seen:
                    continue
                seen.add(key)
                selected.append((person, role))
    return selected[:2]


def _build_contact(
    person: ApolloPerson,
    *,
    role: str,
    ranked_job: RankedJob,
) -> PotentialContact | None:
    job = ranked_job.job
    contact_type = _CONTACT_TYPE_BY_ROLE[role]
    evidence = [person.linkedin_url]
    if person.organization_url:
        evidence.append(person.organization_url)

    if contact_type is ContactType.RECRUITER:
        why_relevant = (
            f"{person.title} at {person.organization}, which is hiring for "
            f"{job.title}. Recruiters usually own the first screening step for this role."
        )
    else:
        why_relevant = (
            f"{person.title} at {person.organization}. This role sits close to the "
            f"team hiring for {job.title}, so they can speak to the work directly."
        )

    try:
        return PotentialContact(
            name=person.name,
            title=person.title,
            organization=person.organization,
            contact_type=contact_type,
            linkedin_url=person.linkedin_url,
            location=person.location,
            why_relevant=why_relevant[:1000],
            research_summary=(
                f"Matched through Apollo People Search on title and employer for "
                f"{person.organization}. Public profile fields only; no email address or "
                f"phone number was requested or stored."
            )[:1500],
            evidence_urls=evidence[:5],
            confidence=ResearchConfidence.MEDIUM,
            message_draft=_message_draft(person, job_title=job.title, company=job.company),
            provider="apollo",
        )
    except ValidationError as exc:
        logger.warning(
            "apollo_contact_rejected",
            company=job.company,
            person=person.name,
            error=str(exc),
        )
        return None


def _message_draft(person: ApolloPerson, *, job_title: str, company: str) -> str:
    first_name = person.name.split()[0] if person.name.split() else person.name
    return (
        f"Hi {first_name}, I came across the {job_title} opening at {company} and it lines up "
        f"closely with what I have been building: production LLM and agent systems, including "
        f"RAG pipelines and tool-using agents. I would love to hear how the team is thinking "
        f"about this role. Would you be open to a short conversation?"
    )[:2000]


def _company_matches(company_key: str, organization: str) -> bool:
    """Guard against Apollo's fuzzy employer matching returning a different company."""
    returned = normalize_company(organization)
    if not returned or not company_key:
        return False
    return returned == company_key or returned in company_key or company_key in returned


def normalize_company(value: str) -> str:
    """Reduce an employer name to a comparable key, dropping suffixes and filler words."""
    normalized = re.sub(r"[^a-z0-9 ]+", " ", value.casefold())
    normalized = re.sub(
        r"\b(inc|llc|ltd|limited|corp|corporation|gmbh|pvt|private|technologies|technology|labs|"
        r"software|solutions|systems|india|global|the|and|co)\b",
        " ",
        normalized,
    )
    return re.sub(r"\s+", " ", normalized).strip()
