import sys
import types
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.matching import resume_tailor
from app.schemas.job import JobSource, NormalizedJob
from app.schemas.matching import MatchResult, RankedJob

JD = "We need production LLM and RAG experience with LangGraph and vector databases. " * 12
RESUME = "Vijay Sudarsanam\nAI Engineer\n5 years building RAG pipelines and agents.\n"


def _job(company: str, external_id: str, *, description: str = JD, score: int = 70) -> RankedJob:
    return RankedJob(
        job=NormalizedJob(
            external_id=external_id,
            title="Software Engineer, AI Agents",
            company=company,
            description=description,
            job_url=f"https://boards.example.com/jobs/{external_id}",
            apply_url=f"https://boards.example.com/jobs/{external_id}",
            source=JobSource.GREENHOUSE,
            ats="greenhouse",
            posted_at=datetime(2026, 8, 16, tzinfo=UTC),
            scraped_at=datetime(2026, 8, 17, tzinfo=UTC),
        ),
        match=MatchResult(
            overall_score=score,
            technical_score=score,
            experience_score=score,
            domain_score=score,
            location_score=score,
        ),
    )


class _FakeInteractions:
    """Stands in for client.aio.interactions, recording the calls it receives."""

    def __init__(self, *, output: str = "SUMMARY\nAI engineer.\n", error: Exception | None = None):
        self.output = output
        self.error = error
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return types.SimpleNamespace(output_text=self.output)


@pytest.fixture
def fake_genai(monkeypatch: pytest.MonkeyPatch):
    """Install a stub `google.genai` module so no network call is possible."""
    interactions = _FakeInteractions()

    class FakeClient:
        def __init__(self, *, api_key: str) -> None:
            self.api_key = api_key
            self.aio = types.SimpleNamespace(interactions=interactions)

    google_pkg = types.ModuleType("google")
    genai_mod = types.ModuleType("google.genai")
    genai_mod.Client = FakeClient
    google_pkg.genai = genai_mod
    monkeypatch.setitem(sys.modules, "google", google_pkg)
    monkeypatch.setitem(sys.modules, "google.genai", genai_mod)
    return interactions


@pytest.mark.asyncio
async def test_writes_one_resume_per_job_and_caps_at_max_jobs(
    tmp_path: Path, fake_genai: _FakeInteractions
) -> None:
    jobs = [_job("Cloudflare", "1"), _job("Vanta", "2"), _job("Airbnb", "3")]

    summary = await resume_tailor.tailor_resumes_for_jobs(
        jobs,
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path / "out",
        max_jobs=2,
    )

    assert (summary.jobs_attempted, summary.resumes_written, summary.errors) == (2, 2, 0)
    written = sorted(path.name for path in (tmp_path / "out").iterdir())
    assert written == [
        "cloudflare-software-engineer-ai-agents.md",
        "vanta-software-engineer-ai-agents.md",
    ]
    # The third job is never sent, so it never spends free-tier quota.
    assert len(fake_genai.calls) == 2

    body = (tmp_path / "out" / "cloudflare-software-engineer-ai-agents.md").read_text()
    assert "Tailored for Software Engineer, AI Agents at Cloudflare" in body
    assert "Review before sending" in body
    assert "SUMMARY" in body


@pytest.mark.asyncio
async def test_prompt_carries_the_job_and_the_truthfulness_rules(
    tmp_path: Path, fake_genai: _FakeInteractions
) -> None:
    await resume_tailor.tailor_resumes_for_jobs(
        [_job("Cloudflare", "1")],
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path,
    )

    call = fake_genai.calls[0]
    assert call["model"] == "gemini-3.7-flash"
    assert "Never invent anything" in call["system_instruction"]
    assert "no tables, no columns" in call["system_instruction"].casefold()
    assert "Cloudflare" in call["input"]
    assert "LangGraph" in call["input"]
    assert RESUME.strip() in call["input"]


@pytest.mark.asyncio
async def test_jobs_without_a_description_are_skipped(
    tmp_path: Path, fake_genai: _FakeInteractions
) -> None:
    # No job description means nothing to tailor against; sending it would burn
    # quota to produce a generically reworded resume.
    summary = await resume_tailor.tailor_resumes_for_jobs(
        [_job("Cloudflare", "1", description="   ")],
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path,
    )

    assert (summary.jobs_attempted, summary.resumes_written) == (0, 0)
    assert fake_genai.calls == []


@pytest.mark.asyncio
async def test_api_failure_is_counted_and_never_raises(
    tmp_path: Path, fake_genai: _FakeInteractions
) -> None:
    fake_genai.error = RuntimeError("429 RESOURCE_EXHAUSTED")

    summary = await resume_tailor.tailor_resumes_for_jobs(
        [_job("Cloudflare", "1")],
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path,
    )

    assert (summary.resumes_written, summary.errors) == (0, 1)
    assert summary.written == []


@pytest.mark.asyncio
async def test_code_fenced_output_is_unwrapped(
    tmp_path: Path, fake_genai: _FakeInteractions
) -> None:
    fake_genai.output = "```markdown\nSUMMARY\nAI engineer.\n```"

    summary = await resume_tailor.tailor_resumes_for_jobs(
        [_job("Cloudflare", "1")],
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path,
    )

    body = summary.written[0].path.read_text()
    assert "```" not in body
    assert "SUMMARY" in body


@pytest.mark.asyncio
async def test_empty_resume_is_rejected(tmp_path: Path, fake_genai: _FakeInteractions) -> None:
    with pytest.raises(ValueError, match="resume text is empty"):
        await resume_tailor.tailor_resumes_for_jobs(
            [_job("Cloudflare", "1")],
            resume_text="   ",
            api_key="test-key",
            output_dir=tmp_path,
        )


@pytest.mark.asyncio
async def test_rate_limit_is_retried_using_the_server_delay_hint(
    tmp_path: Path, fake_genai: _FakeInteractions, monkeypatch: pytest.MonkeyPatch
) -> None:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(resume_tailor.asyncio, "sleep", fake_sleep)

    # Fail once with the real free-tier 429 shape, then succeed.
    calls = {"n": 0}
    original = fake_genai.create

    async def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError(
                "Error code: 429 - {'error': {'message': 'You exceeded your current "
                "quota... Please retry in 12.697143138s.', 'code': 'too_many_requests'}}"
            )
        return await original(**kwargs)

    fake_genai.create = flaky

    summary = await resume_tailor.tailor_resumes_for_jobs(
        [_job("Cloudflare", "1")],
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path,
    )

    assert (summary.resumes_written, summary.errors) == (1, 0)
    # Waited the hinted 12.697s plus a second of slack, not a guessed backoff.
    assert slept == [pytest.approx(13.697, abs=0.01)]


@pytest.mark.asyncio
async def test_rate_limit_gives_up_after_max_attempts(
    tmp_path: Path, fake_genai: _FakeInteractions, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(resume_tailor.asyncio, "sleep", fake_sleep)
    fake_genai.error = RuntimeError("Error code: 429 - too_many_requests")

    summary = await resume_tailor.tailor_resumes_for_jobs(
        [_job("Cloudflare", "1")],
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path,
    )

    assert (summary.resumes_written, summary.errors) == (0, 1)
    assert len(fake_genai.calls) == resume_tailor.MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_non_rate_limit_errors_are_not_retried(
    tmp_path: Path, fake_genai: _FakeInteractions
) -> None:
    fake_genai.error = RuntimeError("Error code: 403 - CONSUMER_SUSPENDED")

    summary = await resume_tailor.tailor_resumes_for_jobs(
        [_job("Cloudflare", "1")],
        resume_text=RESUME,
        api_key="test-key",
        output_dir=tmp_path,
    )

    assert (summary.resumes_written, summary.errors) == (0, 1)
    # A suspended key will not recover by waiting, so it must fail immediately.
    assert len(fake_genai.calls) == 1
