from datetime import UTC, datetime

from app.email.renderer import render_jobs_email
from app.schemas.job import JobSource, NormalizedJob
from app.schemas.matching import RankedJob
from app.schemas.people import PotentialContact


def test_renderer_escapes_source_content_and_includes_every_job() -> None:
    jobs = [
        RankedJob(
            job=NormalizedJob(
                external_id=str(index),
                title=f"AI Engineer {index} <script>alert(1)</script>",
                company="A&B",
                job_url=f"https://example.com/jobs/{index}",
                apply_url=f"https://example.com/jobs/{index}/apply",
                source=JobSource.GREENHOUSE,
                ats="greenhouse",
            )
        )
        for index in range(2)
    ]

    html_body, plain_body = render_jobs_email(
        jobs,
        generated_at=datetime(2026, 8, 15, tzinfo=UTC),
    )

    assert "2 jobs in this run" in html_body
    assert "<script>alert(1)</script>" not in html_body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_body
    assert "A&amp;B" in html_body
    assert html_body.count("Not scored yet") == 2
    assert "No job history is stored" in plain_body


def test_linkedin_external_application_is_labeled() -> None:
    job = RankedJob(
        job=NormalizedJob(
            external_id="li-1",
            title="AI Engineer",
            company="Acme",
            job_url="https://linkedin.com/jobs/view/li-1",
            apply_url="https://careers.acme.test/jobs/1",
            source=JobSource.LINKEDIN_IMPORT,
            ats="linkedin",
            source_metadata={"external_application": True},
        )
    )

    html_body, plain_body = render_jobs_email(
        [job],
        generated_at=datetime(2026, 8, 16, tzinfo=UTC),
    )

    assert "Source:</strong> LinkedIn" in html_body
    assert "Application:</strong> External" in html_body
    assert "View LinkedIn Job" in html_body
    assert "Application: External" in plain_body


def test_contact_research_is_escaped_and_rendered_below_job() -> None:
    job = RankedJob(
        job=NormalizedJob(
            external_id="gh-1",
            title="AI Engineer",
            company="Acme",
            job_url="https://example.com/jobs/1",
            apply_url="https://example.com/jobs/1/apply",
            source=JobSource.GREENHOUSE,
            ats="greenhouse",
        ),
        people=[
            PotentialContact(
                name="Ada <Recruiter>",
                title="Senior Technical Recruiter",
                organization="Acme",
                contact_type="recruiter",
                linkedin_url="https://www.linkedin.com/in/ada-recruiter",
                why_relevant="Recruits for <AI> roles.",
                research_summary="Public profile lists AI hiring at Acme.",
                evidence_urls=["https://example.com/team?from=research&role=ai"],
                confidence="high",
                message_draft="Hi Ada, I build <production AI> systems.",
            )
        ],
    )

    html_body, plain_body = render_jobs_email(
        [job],
        generated_at=datetime(2026, 8, 16, tzinfo=UTC),
    )

    assert html_body.index("People to contact") > html_body.index("Apply")
    assert "Ada &lt;Recruiter&gt;" in html_body
    assert "Recruits for &lt;AI&gt; roles." in html_body
    assert "build &lt;production AI&gt; systems" in html_body
    assert "from=research&amp;role=ai" in html_body
    assert "drafts are not sent" in html_body
    assert "People to contact:" in plain_body
    assert "Message draft (not sent):" in plain_body
