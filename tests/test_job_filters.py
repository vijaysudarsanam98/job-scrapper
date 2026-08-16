from datetime import UTC, datetime, timedelta

import pytest

from app.job_filters import filter_notification_jobs, is_ai_engineering_title
from app.schemas.job import JobSource, NormalizedJob, WorkplaceType

NOW = datetime(2026, 8, 16, 12, tzinfo=UTC)


def _job(
    title: str,
    *,
    posted_at: datetime | None = None,
    employment_type: str = "Full-time",
    description: str = "Build production LLM applications",
    location: str = "",
    workplace_type: WorkplaceType = WorkplaceType.UNKNOWN,
) -> NormalizedJob:
    return NormalizedJob(
        external_id=title,
        title=title,
        company="Acme AI",
        location=location,
        remote=workplace_type is WorkplaceType.REMOTE,
        workplace_type=workplace_type,
        description=description,
        job_url="https://example.test/jobs/1",
        apply_url="https://example.test/jobs/1",
        source=JobSource.LEVER,
        ats="lever",
        posted_at=posted_at,
        source_metadata={"employment_type": employment_type, "active": True},
    )


@pytest.mark.parametrize(
    "title",
    [
        "AI Engineer",
        "Senior Machine Learning Engineer",
        "Generative AI Engineer",
        "Applied AI & NLP Engineer",
        "Applied Scientist",
    ],
)
def test_accepts_close_ai_engineering_titles(title: str) -> None:
    assert is_ai_engineering_title(title, context="Develop machine learning systems")


@pytest.mark.parametrize(
    "title",
    [
        "DevOps Engineer - AI Platform",
        "Cloud AI Engineer",
        "AI Platform Engineer",
        "AI Support Engineer",
        "Backend Engineer, AI Products",
        "Data Engineer - AI",
        "Embedded AI Engineer",
        "Hardware Engineer, AI Systems",
        "Network Engineer, AI Systems",
        "Developer Relations Engineer",
        "Finance Systems Engineer",
        "AV Engineer",
        "Research Scientist, Life Sciences (Chemistry)",
        "Solutions Architect, Generative AI",
    ],
)
def test_rejects_adjacent_but_unwanted_titles(title: str) -> None:
    assert not is_ai_engineering_title(title, context="AI and LLM systems")


@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("Software Engineer", "Build production chatbots with LangChain and Claude."),
        ("Forward Deployed Engineer", "Deploy RAG and agentic AI workflows for customers."),
        ("Software Developer", "Build services using the model context protocol (MCP)."),
        ("Software Engineer", "Integrate the Claude API into an enterprise chatbot."),
    ],
)
def test_accepts_general_engineering_titles_when_jd_matches_ai_experience(
    title: str,
    description: str,
) -> None:
    assert is_ai_engineering_title(title, context=description)


def test_does_not_accept_general_engineering_from_generic_ai_boilerplate() -> None:
    assert not is_ai_engineering_title(
        "Software Engineer",
        context="We are an AI company building innovative products.",
    )


def test_does_not_accept_claude_company_boilerplate_without_matching_work() -> None:
    assert not is_ai_engineering_title(
        "Software Engineer",
        context="We are Anthropic, the company that created Claude.",
    )


def test_custom_jd_keyword_can_match_candidate_experience() -> None:
    assert is_ai_engineering_title(
        "Software Engineer",
        context="Build orchestration flows with PydanticAI.",
        jd_keywords=["PydanticAI"],
    )


def test_unwanted_title_stays_excluded_even_when_jd_matches_ai_stack() -> None:
    assert not is_ai_engineering_title(
        "DevOps Engineer",
        context="Operate LangGraph, RAG, Claude, and vector database workloads.",
    )


def test_location_gate_accepts_bengaluru_and_remote_but_rejects_other_onsite() -> None:
    bengaluru = _job(
        "Software Engineer",
        posted_at=NOW - timedelta(days=1),
        location="Bengaluru, Karnataka, India",
    )
    us_startup_remote = _job(
        "Software Engineer",
        posted_at=NOW - timedelta(days=1),
        location="Remote - US startup",
        workplace_type=WorkplaceType.REMOTE,
    )
    san_francisco_onsite = _job(
        "Software Engineer",
        posted_at=NOW - timedelta(days=1),
        location="San Francisco, California",
        workplace_type=WorkplaceType.ONSITE,
    )
    san_francisco_hybrid_with_remote_flag = _job(
        "Software Engineer",
        posted_at=NOW - timedelta(days=1),
        location="San Francisco, California",
        workplace_type=WorkplaceType.HYBRID,
    ).model_copy(update={"remote": True})

    result = filter_notification_jobs(
        [
            bengaluru,
            us_startup_remote,
            san_francisco_onsite,
            san_francisco_hybrid_with_remote_flag,
        ],
        now=NOW,
        allowed_locations=["Bengaluru", "Bangalore", "Remote"],
    )

    assert result.jobs == [bengaluru, us_startup_remote]
    assert result.reasons == {"location_not_allowed": 2}


def test_filters_old_unknown_date_and_non_full_time_jobs() -> None:
    recent = _job("AI Engineer", posted_at=NOW - timedelta(days=1))
    old = _job("ML Engineer", posted_at=NOW - timedelta(days=8))
    unknown_date = _job("LLM Engineer")
    part_time = _job(
        "Generative AI Engineer",
        posted_at=NOW - timedelta(days=1),
        employment_type="Part-time",
    )

    result = filter_notification_jobs(
        [old, part_time, recent, unknown_date], now=NOW, max_age_days=7
    )

    assert result.jobs == [recent]
    assert result.reasons == {
        "missing_posted_date": 1,
        "not_full_time": 1,
        "older_than_7_days": 1,
    }
