import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.schemas.job import NormalizedJob, WorkplaceType

DEFAULT_AI_JD_KEYWORDS = (
    "LangChain",
    "LangGraph",
    "LlamaIndex",
    "chatbot",
    "AI agent",
    "agentic AI",
    "Claude API",
    "Claude model",
    "Claude Code",
    "Claude integration",
    "Claude agent",
    "OpenAI API",
    "Azure OpenAI",
    "ChatGPT",
    "GPT",
    "LLM",
    "large language model",
    "RAG",
    "retrieval augmented generation",
    "MCP",
    "model context protocol",
    "vector database",
    "vector store",
    "embedding",
    "prompt engineering",
    "fine tuning",
)

AI_ROLE_PATTERN = re.compile(
    r"\b(?:ai|artificial intelligence|machine learning|ml|llm|nlp|generative ai|genai|"
    r"applied ai|agentic ai)\b",
    flags=re.IGNORECASE,
)
ENGINEERING_PATTERN = re.compile(
    r"\b(?:engineer|engineering|scientist|researcher|architect|developer)\b",
    flags=re.IGNORECASE,
)
SPECIAL_AI_ROLE_PATTERN = re.compile(
    r"\b(?:applied scientist|research engineer)\b",
    flags=re.IGNORECASE,
)
EXCLUDED_TITLE_PATTERN = re.compile(
    r"\b(?:devops|site reliability|sre|cloud|infrastructure|platform|front[ -]?end|"
    r"back[ -]?end|full[ -]?stack|mobile|android|ios|qa|quality assurance|support|"
    r"security|sales|product manager|data engineer|firmware|embedded|electrical|mechanical|"
    r"hardware|cyber(?:security)?|network(?:ing)?|optical|actuator|developer relations|"
    r"finance systems|enterprise technology|it software|audio[ -]?visual|av engineer|"
    r"life sciences?|chemistry|biology|solutions? architect)\b",
    flags=re.IGNORECASE,
)
NON_FULL_TIME_PATTERN = re.compile(
    r"\b(?:part[ -]?time|intern(?:ship)?|contract(?:or)?|temporary|freelance|apprentice)\b",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class FilteredJobs:
    jobs: list[NormalizedJob]
    reasons: dict[str, int]


def filter_notification_jobs(
    jobs: list[NormalizedJob],
    *,
    now: datetime | None = None,
    max_age_days: int = 7,
    ai_jd_keywords: list[str] | None = None,
    allowed_locations: list[str] | None = None,
) -> FilteredJobs:
    """Keep recent engineering roles matched by AI title or relevant JD skills."""
    current_time = now or datetime.now(UTC)
    cutoff = current_time - timedelta(days=max_age_days)
    accepted: list[NormalizedJob] = []
    reasons: Counter[str] = Counter()

    for job in jobs:
        reason = ineligibility_reason(
            job,
            cutoff=cutoff,
            ai_jd_keywords=ai_jd_keywords,
            allowed_locations=allowed_locations,
        )
        if reason:
            reasons[reason] += 1
        else:
            accepted.append(job)

    accepted.sort(key=lambda job: job.posted_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    return FilteredJobs(jobs=accepted, reasons=dict(sorted(reasons.items())))


def ineligibility_reason(
    job: NormalizedJob,
    *,
    cutoff: datetime,
    ai_jd_keywords: list[str] | None = None,
    allowed_locations: list[str] | None = None,
) -> str | None:
    if not is_ai_engineering_title(
        job.title,
        context=job.description,
        jd_keywords=ai_jd_keywords,
    ):
        return "not_ai_engineering"
    if job.posted_at is None:
        return "missing_posted_date"
    posted_at = job.posted_at if job.posted_at.tzinfo else job.posted_at.replace(tzinfo=UTC)
    if posted_at < cutoff:
        return "older_than_7_days"
    if job.source_metadata.get("active") is False:
        return "not_active"
    if not _location_is_allowed(job, allowed_locations or []):
        return "location_not_allowed"
    employment_context = " ".join(
        (
            job.title,
            _metadata_text(job.source_metadata),
            job.description[:500],
        )
    )
    if NON_FULL_TIME_PATTERN.search(employment_context):
        return "not_full_time"
    return None


def is_ai_engineering_title(
    title: str,
    *,
    context: str = "",
    jd_keywords: list[str] | None = None,
) -> bool:
    if EXCLUDED_TITLE_PATTERN.search(title):
        return False
    if AI_ROLE_PATTERN.search(title) and ENGINEERING_PATTERN.search(title):
        return True
    if SPECIAL_AI_ROLE_PATTERN.search(title) and AI_ROLE_PATTERN.search(context):
        return True
    if not ENGINEERING_PATTERN.search(title):
        return False
    return _matches_ai_experience(context, jd_keywords or list(DEFAULT_AI_JD_KEYWORDS))


def employment_label(job: NormalizedJob) -> str:
    for key in ("employment_type", "commitment"):
        value = job.source_metadata.get(key)
        if isinstance(value, str) and value.strip():
            normalized = value.replace("_", " ").replace("FullTime", "Full time").strip()
            if normalized.casefold() in {"full time", "full-time"}:
                return "Full-time"
            if normalized.casefold() == "permanent":
                return "Permanent / full-time"
            return normalized
    return "Regular (not marked part-time)"


def _metadata_text(metadata: dict[str, object]) -> str:
    try:
        return json.dumps(metadata, default=str)
    except (TypeError, ValueError):
        return ""


def _matches_ai_experience(context: str, keywords: list[str]) -> bool:
    normalized_context = _normalize_keyword_text(context)
    for keyword in keywords:
        normalized_keyword = _normalize_keyword_text(keyword).strip()
        if not normalized_keyword:
            continue
        pattern = rf"(?<!\w){re.escape(normalized_keyword)}(?:s)?(?!\w)"
        if re.search(pattern, normalized_context):
            return True
    return False


def _normalize_keyword_text(value: str) -> str:
    return re.sub(r"[\s_\-/]+", " ", value.casefold())


def _location_is_allowed(job: NormalizedJob, allowed_locations: list[str]) -> bool:
    if not allowed_locations:
        return True
    normalized_location = _normalize_keyword_text(job.location)
    for allowed in allowed_locations:
        normalized_allowed = _normalize_keyword_text(allowed).strip()
        if not normalized_allowed:
            continue
        if normalized_allowed == "remote":
            if job.workplace_type is WorkplaceType.REMOTE:
                return True
            if job.workplace_type is WorkplaceType.UNKNOWN and (
                job.remote or "remote" in normalized_location
            ):
                return True
            continue
        if normalized_allowed in normalized_location:
            return True
    return False
