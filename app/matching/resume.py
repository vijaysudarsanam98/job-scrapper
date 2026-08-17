import asyncio
import re
from pathlib import Path

import structlog

from app.schemas.candidate import CandidateProfile
from app.schemas.job import NormalizedJob, WorkplaceType
from app.schemas.matching import MatchConfidence, MatchResult

logger = structlog.get_logger(__name__)

MAX_RESUME_SIZE_BYTES = 5 * 1024 * 1024

# Fewest skills a posting must name before its overlap ratio is taken at face value.
# See the smoothing floor in score_job.
MIN_EVIDENCE = 4

# Canonical skill -> spellings that should count as the same skill. Matching is done on
# whole words against normalized text, so "go" cannot match inside "algorithm".
SKILL_VOCABULARY: dict[str, tuple[str, ...]] = {
    "python": ("python",),
    "node.js": ("node js", "nodejs", "node"),
    "typescript": ("typescript",),
    "javascript": ("javascript",),
    "java": ("java",),
    "go": ("golang", "go"),
    "rust": ("rust",),
    "express": ("express", "expressjs"),
    "fastapi": ("fastapi",),
    "django": ("django",),
    "flask": ("flask",),
    "postgresql": ("postgresql", "postgres"),
    "mongodb": ("mongodb", "mongo"),
    "redis": ("redis",),
    "mysql": ("mysql",),
    "elasticsearch": ("elasticsearch", "opensearch"),
    "rabbitmq": ("rabbitmq",),
    "kafka": ("kafka",),
    "aws": ("aws", "amazon web services"),
    "lambda": ("aws lambda", "lambda"),
    "s3": ("s3",),
    "gcp": ("gcp", "google cloud"),
    "azure": ("azure",),
    "docker": ("docker",),
    "kubernetes": ("kubernetes", "k8s"),
    "ci/cd": ("ci cd", "cicd", "github actions", "jenkins"),
    "microservices": ("microservice", "microservices"),
    "rest api": ("rest api", "rest apis", "restful"),
    "graphql": ("graphql",),
    "websocket": ("websocket", "websockets"),
    "event-driven": ("event driven", "event driven architecture"),
    "sql": ("sql",),
    "llm": ("llm", "llms", "large language model", "large language models"),
    "rag": ("rag", "retrieval augmented generation"),
    "langchain": ("langchain",),
    "langgraph": ("langgraph",),
    "llamaindex": ("llamaindex", "llama index"),
    "embeddings": ("embedding", "embeddings"),
    "vector database": ("vector database", "vector store", "pinecone", "weaviate", "qdrant"),
    "prompt engineering": ("prompt engineering", "prompting"),
    "ai agents": ("ai agent", "ai agents", "agentic", "agent framework"),
    "mcp": ("mcp", "model context protocol"),
    "openai": ("openai", "gpt", "chatgpt"),
    "anthropic": ("anthropic", "claude"),
    "chatbot": ("chatbot", "conversational ai"),
    "fine tuning": ("fine tuning", "finetuning"),
    "semantic search": ("semantic search", "document question answering", "question answering"),
    # Present so a job can be scored on them and counted as a gap, never as a strength
    # unless the resume genuinely shows them.
    "pytorch": ("pytorch",),
    "tensorflow": ("tensorflow",),
    "model training": ("model training", "train models", "training pipeline"),
    "mlops": ("mlops",),
    "computer vision": ("computer vision", "opencv"),
    "data science": ("data science", "pandas", "numpy", "scikit"),
}

AI_SKILLS = frozenset(
    {
        "llm",
        "rag",
        "langchain",
        "langgraph",
        "llamaindex",
        "embeddings",
        "vector database",
        "prompt engineering",
        "ai agents",
        "mcp",
        "openai",
        "anthropic",
        "chatbot",
        "fine tuning",
        "semantic search",
    }
)

_YEARS_REQUIRED_PATTERN = re.compile(
    r"(\d+)\s*(?:\+|plus)?\s*(?:-|to)?\s*(?:\d+)?\s*years?(?:\s+of)?\s+(?:relevant\s+)?experience",
    flags=re.IGNORECASE,
)
_YEARS_RESUME_PATTERN = re.compile(r"(\d+)\s*\+?\s*years?", flags=re.IGNORECASE)


async def load_candidate_profile(
    path: Path,
    *,
    preferred_locations: tuple[str, ...] = (),
) -> CandidateProfile:
    """Read a resume (PDF, TXT, or MD) into a skill profile used for scoring."""
    return await asyncio.to_thread(_load_candidate_profile, path, preferred_locations)


async def load_resume_text(path: Path) -> str:
    """Read the resume's raw text, for callers that need the prose and not just skills."""
    return await asyncio.to_thread(_load_resume_text, path)


def _load_resume_text(path: Path) -> str:
    if not path.exists() or not path.is_file():
        raise ValueError(f"resume file does not exist: {path}")
    if path.stat().st_size > MAX_RESUME_SIZE_BYTES:
        raise ValueError("resume file exceeds the 5 MB limit")
    text = _extract_text(path)
    if not text.strip():
        raise ValueError(f"no readable text found in resume: {path}")
    return text


def _load_candidate_profile(
    path: Path,
    preferred_locations: tuple[str, ...],
) -> CandidateProfile:
    if not path.exists() or not path.is_file():
        raise ValueError(f"resume file does not exist: {path}")
    if path.stat().st_size > MAX_RESUME_SIZE_BYTES:
        raise ValueError("resume file exceeds the 5 MB limit")

    text = _extract_text(path)
    if not text.strip():
        raise ValueError(f"no readable text found in resume: {path}")

    skills = sorted(detect_skills(text))
    profile = CandidateProfile(
        years_experience=_resume_years(text),
        skills=skills,
        technologies=skills,
        preferred_locations=list(preferred_locations),
    )
    logger.info(
        "resume_profile_loaded",
        path=str(path),
        skills=len(skills),
        ai_skills=len(set(skills) & AI_SKILLS),
        years_experience=profile.years_experience,
    )
    return profile


def _extract_text(path: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix != ".pdf":
        raise ValueError("resume must be a .pdf, .txt, or .md file")
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency ships with the app
        raise ValueError("PDF resumes require the pypdf package") from exc
    try:
        reader = PdfReader(path)
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as exc:
        raise ValueError(f"could not read resume PDF: {exc}") from exc


def detect_skills(text: str) -> set[str]:
    normalized = _normalize(text)
    found: set[str] = set()
    for canonical, spellings in SKILL_VOCABULARY.items():
        for spelling in spellings:
            if re.search(rf"(?<!\w){re.escape(spelling)}(?!\w)", normalized):
                found.add(canonical)
                break
    return found


def score_job(job: NormalizedJob, profile: CandidateProfile) -> MatchResult:
    """Score one job against the resume. Ranking only; this never rejects a job."""
    resume_skills = set(profile.skills)
    job_text = f"{job.title}\n{job.description}"
    job_skills = detect_skills(job_text)

    strengths = sorted(job_skills & resume_skills)
    gaps = sorted(job_skills - resume_skills)

    # Smoothing floor: a posting naming one skill you happen to have is weak evidence,
    # not a perfect match, so ratios are taken against at least MIN_EVIDENCE skills.
    technical_score = _ratio(len(strengths), max(len(job_skills), MIN_EVIDENCE), default=50)
    domain_score = _domain_score(job_skills, resume_skills)
    experience_score = _experience_score(job.description, profile.years_experience)
    location_score = _location_score(job, profile.preferred_locations)

    overall = round(
        technical_score * 0.45
        + domain_score * 0.30
        + experience_score * 0.15
        + location_score * 0.10
    )
    overall = max(0, min(100, overall))

    return MatchResult(
        overall_score=overall,
        technical_score=technical_score,
        experience_score=experience_score,
        domain_score=domain_score,
        location_score=location_score,
        strengths=strengths[:10],
        partial_matches=sorted(job_skills & AI_SKILLS & resume_skills)[:10],
        gaps=gaps[:10],
        reason=_reason(strengths, gaps, job_skills),
        confidence=_confidence(len(job_skills)),
    )


def _domain_score(job_skills: set[str], resume_skills: set[str]) -> int:
    """Weight the AI/LLM overlap that the search is actually about."""
    job_ai = job_skills & AI_SKILLS
    if not job_ai:
        return 40
    return _ratio(len(job_ai & resume_skills), len(job_ai), default=40)


def _experience_score(description: str, years: float | None) -> int:
    if years is None:
        return 50
    match = _YEARS_REQUIRED_PATTERN.search(description)
    if not match:
        return 70
    required = int(match.group(1))
    if years >= required:
        return 100
    if years >= required - 1:
        return 75
    if years >= required - 2:
        return 55
    return 30


def _location_score(job: NormalizedJob, preferred: list[str]) -> int:
    if not preferred:
        return 50
    if job.workplace_type is WorkplaceType.REMOTE or job.remote:
        return 100
    location = _normalize(job.location)
    for item in preferred:
        candidate = _normalize(item).strip()
        if candidate and candidate != "remote" and candidate in location:
            return 100
    return 30


def _reason(strengths: list[str], gaps: list[str], job_skills: set[str]) -> str:
    if not job_skills:
        return "The posting lists no recognizable technical skills, so this is ranked neutrally."
    if not strengths:
        return f"No overlap with your resume. The posting asks for {', '.join(gaps[:4])}."
    text = f"Matches your experience with {', '.join(strengths[:4])}."
    if gaps:
        text += f" Less familiar: {', '.join(gaps[:3])}."
    return text[:2000]


def _confidence(job_skill_count: int) -> MatchConfidence:
    if job_skill_count >= 8:
        return MatchConfidence.HIGH
    if job_skill_count >= 3:
        return MatchConfidence.MEDIUM
    return MatchConfidence.LOW


def _resume_years(text: str) -> float | None:
    matches = [int(value) for value in _YEARS_RESUME_PATTERN.findall(text)]
    plausible = [value for value in matches if 1 <= value <= 40]
    return float(max(plausible)) if plausible else None


def _ratio(matched: int, total: int, *, default: int) -> int:
    if total <= 0:
        return default
    return round(100 * matched / total)


def _normalize(value: str) -> str:
    # PDF extraction drops the hyphen in constructions like "LLM-based", leaving "LLMbased".
    # Splitting an uppercase run from a trailing lowercase word recovers the acronym.
    spaced = re.sub(r"([A-Z]{2,})([a-z])", r"\1 \2", value)
    return re.sub(r"[\s_\-/(),]+", " ", spaced.casefold())
