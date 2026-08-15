from datetime import datetime
from html import escape

from app.schemas.matching import RankedJob


def render_jobs_email(jobs: list[RankedJob], *, generated_at: datetime) -> tuple[str, str]:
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
      <h1 style="margin:0 0 8px;font-size:24px">{len(ordered)} jobs in this run</h1>
      <p style="margin:0;color:#dbe7f2">Complete current results; no score-based filtering.</p>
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
        f"{len(ordered)} jobs in this run\n"
        "Complete current results; no score-based filtering.\n"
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
    source_label = escape(job.source.value.replace("_", " ").title())
    workplace = escape(job.workplace_type.value.title())
    job_url = escape(str(job.job_url), quote=True)
    apply_url = escape(str(job.apply_url), quote=True)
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

    return f"""
    <section style="{card_style}">
      <h2 style="margin:0 0 10px;font-size:19px">
        {index}. {escape(job.title)} — {escape(job.company)}
      </h2>
      <p style="margin:5px 0"><strong>Match:</strong> {score}</p>
      <p style="margin:5px 0"><strong>Location:</strong> {location} · {workplace}</p>
      <p style="margin:5px 0"><strong>Source:</strong> {source_label}</p>
      {strengths}{gaps}
      <p style="margin:18px 0 0">
        <a href="{job_url}" style="{secondary_button_style}">View Job</a>
        <a href="{apply_url}" style="{primary_button_style}">Apply</a>
      </p>
    </section>"""


def _render_list(items: list[str], label: str) -> str:
    if not items:
        return ""
    list_items = "".join(f"<li>{escape(item)}</li>" for item in items)
    return f'<div><strong>{label}:</strong><ul style="margin-top:6px">{list_items}</ul></div>'


def _render_plain_card(index: int, ranked_job: RankedJob) -> str:
    job = ranked_job.job
    match = ranked_job.match
    score = f"{match.overall_score}%" if match else "Not scored yet"
    lines = [
        f"{index}. {job.title} — {job.company}",
        f"Match: {score}",
        f"Location: {job.location or 'Location not specified'}",
        f"Source: {job.source.value}",
    ]
    if match and match.strengths:
        lines.append(f"Strong: {', '.join(match.strengths)}")
    if match and match.gaps:
        lines.append(f"Gaps: {', '.join(match.gaps)}")
    lines.extend([f"View: {job.job_url}", f"Apply: {job.apply_url}"])
    return "\n".join(lines)
