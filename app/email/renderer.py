from datetime import datetime
from html import escape

from app.job_filters import employment_label
from app.schemas.job import JobSource
from app.schemas.matching import RankedJob
from app.schemas.people import ContactType, PotentialContact


def render_jobs_email(
    jobs: list[RankedJob],
    *,
    generated_at: datetime,
    total_jobs: int | None = None,
) -> tuple[str, str]:
    """Return an escaped HTML body and a plain-text alternative for all collected jobs."""
    ordered = sorted(
        jobs,
        key=lambda item: (
            item.match is not None,
            item.match.overall_score if item.match else -1,
        ),
        reverse=True,
    )
    html_cards = "".join(_render_card(index, item) for index, item in enumerate(ordered, 1))
    plain_cards = "\n\n".join(
        _render_plain_card(index, item) for index, item in enumerate(ordered, 1)
    )
    run_total = max(len(ordered), total_jobs or 0)
    headline = (
        f"{len(ordered)} of {run_total} jobs in this run"
        if run_total > len(ordered)
        else f"{len(ordered)} jobs in this run"
    )
    coverage_note = (
        "AI-relevant engineering by title or job description · posted within 7 days · "
        "Bengaluru or remote · regular/full-time listings. "
        "Showing the configured email limit with jobs balanced across sources."
        if run_total > len(ordered)
        else (
            "AI-relevant engineering by title or job description · posted within 7 days · "
            "Bengaluru or remote · regular/full-time listings."
        )
    )
    if any(item.people for item in ordered):
        coverage_note += " Contact suggestions are research leads; drafts are not sent."

    html_body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Job discovery results</title>
</head>
<body style="margin:0;background:#f4f6f8;color:#17212b;font-family:Arial,sans-serif">
  <main style="max-width:760px;margin:0 auto;padding:24px">
    <header style="background:#17324d;color:white;padding:24px;border-radius:12px">
      <h1 style="margin:0 0 8px;font-size:24px">{headline}</h1>
      <p style="margin:0;color:#dbe7f2">{coverage_note}</p>
    </header>
    <p style="font-size:13px;color:#5f6b76">
      This agent stores no job history, so it cannot label jobs as newly discovered or previously
      seen. Generated {escape(generated_at.isoformat())}.
    </p>
    {html_cards or "<p>No jobs were returned by the configured boards.</p>"}
  </main>
</body>
</html>"""

    plain_body = (
        f"{headline}\n"
        f"{coverage_note}\n"
        "No job history is stored, so new and previously seen jobs cannot be separated.\n\n"
        f"{plain_cards or 'No jobs were returned by the configured boards.'}"
    )
    return html_body, plain_body


def _render_card(index: int, ranked_job: RankedJob) -> str:
    job = ranked_job.job
    match = ranked_job.match
    score = f"{match.overall_score}%" if match else "Not scored yet"
    strengths = _render_list(match.strengths if match else [], "Strong")
    gaps = _render_list(match.gaps if match else [], "Gaps")
    location = escape(job.location or "Location not specified")
    source_label = escape(_source_label(ranked_job))
    workplace = escape(job.workplace_type.value.title())
    posted = job.posted_at.strftime("%d %b %Y") if job.posted_at else "Unknown"
    employment = escape(employment_label(job))
    job_url = escape(str(job.job_url), quote=True)
    apply_url = escape(str(job.apply_url), quote=True)
    external_application = job.source_metadata.get("external_application") is True
    application_line = (
        '<p style="margin:5px 0"><strong>Application:</strong> External</p>'
        if external_application
        else ""
    )
    view_label = "View LinkedIn Job" if job.source is JobSource.LINKEDIN_IMPORT else "View Job"
    card_style = (
        "background:white;margin:16px 0;padding:20px;border-radius:12px;border:1px solid #dde3e9"
    )
    secondary_button_style = (
        "background:#edf2f7;color:#17324d;padding:10px 14px;text-decoration:none;border-radius:7px"
    )
    primary_button_style = (
        "background:#176b4d;color:white;padding:10px 14px;text-decoration:none;"
        "border-radius:7px;margin-left:8px"
    )
    people = _render_people(ranked_job.people)

    return f"""
    <section style="{card_style}">
      <h2 style="margin:0 0 10px;font-size:19px">
        {index}. {escape(job.title)} — {escape(job.company)}
      </h2>
      <p style="margin:5px 0"><strong>Match:</strong> {score}</p>
      <p style="margin:5px 0"><strong>Location:</strong> {location} · {workplace}</p>
      <p style="margin:5px 0">
        <strong>Posted:</strong> {posted} · <strong>Type:</strong> {employment}
      </p>
      <p style="margin:5px 0"><strong>Status:</strong> Active posting</p>
      <p style="margin:5px 0"><strong>Source:</strong> {source_label}</p>
      {application_line}
      {strengths}{gaps}
      <p style="margin:18px 0 0">
        <a href="{job_url}" style="{secondary_button_style}">{view_label}</a>
        <a href="{apply_url}" style="{primary_button_style}">Apply</a>
      </p>
      {people}
    </section>"""


def _render_list(items: list[str], label: str) -> str:
    if not items:
        return ""
    list_items = "".join(f"<li>{escape(item)}</li>" for item in items)
    return f'<div><strong>{label}:</strong><ul style="margin-top:6px">{list_items}</ul></div>'


def _render_people(people: list[PotentialContact]) -> str:
    if not people:
        return ""
    cards = "".join(_render_person(person) for person in people)
    return f"""
      <div style="margin-top:20px;padding-top:16px;border-top:1px solid #dde3e9">
        <h3 style="margin:0 0 10px;font-size:16px">People to contact</h3>
        {cards}
      </div>"""


def _render_person(person: PotentialContact) -> str:
    linkedin_url = escape(str(person.linkedin_url), quote=True)
    evidence = " · ".join(
        f'<a href="{escape(str(url), quote=True)}">Evidence {index}</a>'
        for index, url in enumerate(person.evidence_urls, 1)
    )
    evidence_line = (
        f'<p style="margin:6px 0"><strong>Sources:</strong> {evidence}</p>' if evidence else ""
    )
    location = f" · {escape(person.location)}" if person.location else ""
    return f"""
        <article style="margin:10px 0;padding:12px;background:#f7f9fb;border-radius:8px">
          <p style="margin:0 0 6px">
            <strong>{escape(person.name)} — {escape(person.title)}</strong>
            · {escape(_contact_type_label(person.contact_type))}{location}
          </p>
          <p style="margin:6px 0"><strong>Why relevant:</strong>
            {escape(person.why_relevant)}</p>
          <p style="margin:6px 0"><strong>Research:</strong>
            {escape(person.research_summary)}</p>
          <p style="margin:6px 0"><strong>Confidence:</strong>
            {escape(person.confidence.value.title())}</p>
          <p style="margin:6px 0"><a href="{linkedin_url}">View LinkedIn profile</a></p>
          {evidence_line}
          <div style="margin-top:9px;padding:10px;border-left:3px solid #176b4d;background:white">
            <strong>Message draft (not sent):</strong><br>
            {escape(person.message_draft)}
          </div>
        </article>"""


def _render_plain_card(index: int, ranked_job: RankedJob) -> str:
    job = ranked_job.job
    match = ranked_job.match
    score = f"{match.overall_score}%" if match else "Not scored yet"
    lines = [
        f"{index}. {job.title} — {job.company}",
        f"Match: {score}",
        f"Location: {job.location or 'Location not specified'}",
        f"Posted: {job.posted_at.strftime('%d %b %Y') if job.posted_at else 'Unknown'}",
        f"Type: {employment_label(job)}",
        "Status: Active posting",
        f"Source: {_source_label(ranked_job)}",
    ]
    if job.source_metadata.get("external_application") is True:
        lines.append("Application: External")
    if match and match.strengths:
        lines.append(f"Strong: {', '.join(match.strengths)}")
    if match and match.gaps:
        lines.append(f"Gaps: {', '.join(match.gaps)}")
    lines.extend([f"View: {job.job_url}", f"Apply: {job.apply_url}"])
    if ranked_job.people:
        lines.append("People to contact:")
        lines.extend(_render_plain_person(person) for person in ranked_job.people)
    return "\n".join(lines)


def _render_plain_person(person: PotentialContact) -> str:
    lines = [
        f"- {person.name} — {person.title} ({_contact_type_label(person.contact_type)})",
        f"  Why relevant: {person.why_relevant}",
        f"  Research: {person.research_summary}",
        f"  Confidence: {person.confidence.value.title()}",
        f"  LinkedIn: {person.linkedin_url}",
    ]
    if person.evidence_urls:
        lines.append("  Sources: " + ", ".join(str(url) for url in person.evidence_urls))
    lines.append(f"  Message draft (not sent): {person.message_draft}")
    return "\n".join(lines)


def _contact_type_label(contact_type: ContactType) -> str:
    labels = {
        ContactType.RECRUITER: "Recruiter",
        ContactType.ENGINEERING_LEADER: "Engineering leader",
        ContactType.TEAM_MEMBER: "Team member",
    }
    return labels[contact_type]


def _source_label(ranked_job: RankedJob) -> str:
    if ranked_job.job.source is JobSource.GOOGLE_JOBS:
        publisher = ranked_job.job.source_metadata.get("publisher")
        if isinstance(publisher, str) and publisher.strip():
            return f"{publisher.strip()} via Google Jobs"
    labels = {
        JobSource.LINKEDIN_IMPORT: "LinkedIn",
    }
    sources = list(
        dict.fromkeys(reference.source for reference in ranked_job.job.source_references)
    )
    return " · ".join(
        labels.get(source, source.value.replace("_", " ").title()) for source in sources
    )
