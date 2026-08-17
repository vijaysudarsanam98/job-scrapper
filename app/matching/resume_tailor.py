import asyncio
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import structlog

from app.schemas.job import NormalizedJob
from app.schemas.matching import RankedJob

logger = structlog.get_logger(__name__)

MAX_JOB_DESCRIPTION_CHARS = 12_000
MAX_RESUME_CHARS = 20_000
MAX_ATTEMPTS = 4

# The free tier meters requests per minute and reports how long to wait, e.g.
# "Please retry in 12.697143138s". Honouring that hint is far more reliable than
# guessing a backoff, because the quota window is shorter than most defaults.
_RETRY_AFTER_PATTERN = re.compile(r"retry in ([0-9.]+)s", re.IGNORECASE)
_RATE_LIMIT_MARKERS = (
    "429",
    "too_many_requests",
    "RESOURCE_EXHAUSTED",
    "exceeded your current quota",
)

# The truthfulness rules are the load-bearing part of this prompt. A resume that
# invents employers, dates, degrees, or metrics fails at the first interview and
# misrepresents the candidate to the employer, so the model is only ever allowed
# to reorder, reword, and re-emphasise what the source resume already contains.
SYSTEM_INSTRUCTION = """\
You rewrite an existing resume so it passes automated ATS keyword screening for one \
specific job, without ever misrepresenting the candidate.

Absolute rules, in priority order:
1. Never invent anything. Do not add employers, job titles, dates, degrees, \
certifications, metrics, or technologies the source resume does not already contain. \
If the job wants something the candidate lacks, leave it out entirely. Do not soften \
this by implying familiarity.
2. You may reorder sections and bullets, reword phrasing, promote buried details, \
merge or drop weaker bullets, and adopt the job description's exact terminology for \
skills the candidate genuinely has. ATS matching is literal string matching, so \
prefer the posting's spelling of a tool the candidate has used.
3. Keep every date, employer name, job title, and degree exactly as written in the \
source resume.

ATS-safe formatting requirements:
- Plain text structure only. No tables, no columns, no text boxes, no graphics, no \
icons, no headers or footers.
- Use these uppercase section headings, in this order, omitting any the source resume \
has no content for: SUMMARY, SKILLS, EXPERIENCE, PROJECTS, EDUCATION.
- Each EXPERIENCE entry starts with a single line: Job Title | Employer | Location | \
Start Date - End Date.
- Bullets start with "- " and lead with a strong past-tense verb.
- Spell out an acronym once with the acronym in parentheses, then reuse the acronym.
- Target one page of content. Never pad.

Output the finished resume as plain text or minimal Markdown. Output nothing else: no \
preamble, no explanation, no commentary, no code fences.
"""


@dataclass(slots=True)
class TailoredResume:
    company: str
    title: str
    path: Path


@dataclass(slots=True)
class TailoringSummary:
    resumes_written: int = 0
    jobs_attempted: int = 0
    errors: int = 0
    written: list[TailoredResume] = field(default_factory=list)


async def tailor_resumes_for_jobs(
    ranked_jobs: Sequence[RankedJob],
    *,
    resume_text: str,
    api_key: str,
    output_dir: Path,
    model: str = "gemini-3.7-flash",
    max_jobs: int = 5,
    max_concurrency: int = 1,
) -> TailoringSummary:
    """Write one ATS-tailored resume per job for the best-matching jobs in this run.

    Jobs are taken in the order given, so the caller decides ranking. Concurrency is
    deliberately low: the Gemini free tier allows only a few requests per minute, and
    a burst would be rejected rather than queued.
    """
    if not resume_text.strip():
        raise ValueError("resume text is empty")

    selected = [item for item in ranked_jobs if item.job.description.strip()][:max_jobs]
    if not selected:
        logger.info("resume_tailor_no_eligible_jobs")
        return TailoringSummary()

    try:
        from google import genai
    except ImportError as exc:  # pragma: no cover - dependency ships with the app
        raise ValueError("resume tailoring requires the google-genai package") from exc

    client = genai.Client(api_key=api_key)
    summary = TailoringSummary(jobs_attempted=len(selected))
    semaphore = asyncio.Semaphore(max(1, max_concurrency))
    trimmed_resume = resume_text[:MAX_RESUME_CHARS]

    async def tailor(ranked_job: RankedJob) -> None:
        job = ranked_job.job
        try:
            async with semaphore:
                body = await _generate(
                    client,
                    model=model,
                    prompt=_build_prompt(job, resume_text=trimmed_resume),
                    label=f"{job.company} / {job.title}",
                )
        except Exception as exc:
            summary.errors += 1
            logger.warning(
                "resume_tailor_failed",
                company=job.company,
                title=job.title,
                error=str(exc),
            )
            return

        path = await asyncio.to_thread(
            _write_resume,
            output_dir,
            job,
            _strip_code_fence(body),
        )
        summary.resumes_written += 1
        summary.written.append(TailoredResume(company=job.company, title=job.title, path=path))

    await asyncio.gather(*(tailor(item) for item in selected))
    logger.info(
        "resume_tailor_complete",
        jobs_attempted=summary.jobs_attempted,
        resumes_written=summary.resumes_written,
        errors=summary.errors,
        output_dir=str(output_dir),
    )
    return summary


async def _generate(client: object, *, model: str, prompt: str, label: str) -> str:
    """Call the model, waiting out free-tier rate limits rather than losing the job."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = await client.aio.interactions.create(
                model=model,
                system_instruction=SYSTEM_INSTRUCTION,
                input=prompt,
            )
        except Exception as exc:
            message = str(exc)
            rate_limited = any(marker in message for marker in _RATE_LIMIT_MARKERS)
            if not rate_limited or attempt == MAX_ATTEMPTS:
                raise
            match = _RETRY_AFTER_PATTERN.search(message)
            # Add a second of slack so the retry lands after the window resets.
            delay = float(match.group(1)) + 1.0 if match else min(15.0 * attempt, 60.0)
            logger.info(
                "resume_tailor_rate_limited",
                job=label,
                attempt=attempt,
                sleep_seconds=round(delay, 1),
            )
            await asyncio.sleep(delay)
            continue

        body = (response.output_text or "").strip()
        if not body:
            raise ValueError("model returned an empty resume")
        return body

    raise ValueError("retry loop exited without a resume")  # pragma: no cover


def _build_prompt(job: NormalizedJob, *, resume_text: str) -> str:
    description = job.description.strip()[:MAX_JOB_DESCRIPTION_CHARS]
    location = job.location or "Not specified"
    return (
        f"TARGET JOB\n"
        f"Title: {job.title}\n"
        f"Company: {job.company}\n"
        f"Location: {location}\n\n"
        f"JOB DESCRIPTION\n{description}\n\n"
        f"CANDIDATE'S CURRENT RESUME\n{resume_text}\n\n"
        f"Rewrite the resume above for this specific job, following every rule you were "
        f"given. Surface the skills and experience the candidate already has that this "
        f"posting asks for, using the posting's own terminology. Omit anything the "
        f"candidate cannot support."
    )


def _write_resume(output_dir: Path, job: NormalizedJob, body: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{_slug(job.company)}-{_slug(job.title)}.md"
    header = (
        f"<!-- Tailored for {job.title} at {job.company}\n"
        f"     Job: {job.job_url}\n"
        f"     Review before sending: verify every claim against your own history. -->\n\n"
    )
    path.write_text(header + body + "\n", encoding="utf-8")
    return path


def _strip_code_fence(value: str) -> str:
    """Drop a wrapping ``` fence if the model added one despite being told not to."""
    if not value.startswith("```"):
        return value
    lines = value.splitlines()
    if len(lines) < 2:
        return value
    body = lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]
    return "\n".join(body).strip()


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return slug[:60] or "job"
