import argparse
import asyncio
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from app.config.settings import get_settings
from app.email.renderer import render_jobs_email
from app.logging import configure_logging
from app.schemas.job import JobSource
from app.schemas.people import JobPeopleResearch, PeopleResearchEnvelope
from app.services.pipeline import JobDiscoveryPipeline, select_notification_jobs


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="job-agent")
    subparsers = parser.add_subparsers(dest="command", required=True)

    greenhouse = subparsers.add_parser(
        "collect-greenhouse",
        help="Collect all jobs from configured Greenhouse boards",
    )
    _add_output_arguments(greenhouse)

    for command, help_text in (
        ("collect-lever", "Collect jobs from configured Lever sites"),
        ("collect-ashby", "Collect jobs from configured Ashby boards"),
        (
            "collect-smartrecruiters",
            "Collect jobs from configured SmartRecruiters companies",
        ),
        (
            "collect-google-jobs",
            "Collect Google Jobs through the configured SerpApi account",
        ),
    ):
        source_parser = subparsers.add_parser(command, help=help_text)
        _add_output_arguments(source_parser)

    naukri = subparsers.add_parser(
        "collect-naukri",
        help="Collect from the configured Naukri import file or authorized JSON feed",
    )
    _add_output_arguments(naukri)

    naukri_import = subparsers.add_parser(
        "import-naukri",
        help="Import a Naukri CSV, JSON, or XLSX extension export",
    )
    naukri_import.add_argument(
        "naukri_path",
        metavar="FILE",
        type=Path,
        help="Path to the Naukri extension export",
    )
    _add_output_arguments(naukri_import)

    indeed = subparsers.add_parser(
        "collect-indeed",
        help="Collect from the configured Indeed import file or authorized JSON feed",
    )
    _add_output_arguments(indeed)

    indeed_import = subparsers.add_parser(
        "import-indeed",
        help="Import an Indeed CSV, JSON, or XLSX extension export",
    )
    indeed_import.add_argument(
        "indeed_path",
        metavar="FILE",
        type=Path,
        help="Path to the Indeed extension export",
    )
    _add_output_arguments(indeed_import)

    linkedin = subparsers.add_parser(
        "import-linkedin",
        help="Import a LinkedIn CSV, JSON, or XLSX export",
    )
    linkedin.add_argument(
        "linkedin_path",
        metavar="FILE",
        type=Path,
        help="Path to the LinkedIn export",
    )
    _add_output_arguments(linkedin)

    for command, destination, label in (
        ("import-wellfound", "wellfound_path", "Wellfound"),
        ("import-yc", "yc_jobs_path", "YC Work at a Startup"),
        ("import-instahyre", "instahyre_path", "Instahyre"),
        ("import-cutshort", "cutshort_path", "Cutshort"),
        ("import-hirist", "hirist_path", "Hirist"),
    ):
        import_parser = subparsers.add_parser(
            command,
            help=f"Import a {label} CSV, JSON, or XLSX export",
        )
        import_parser.add_argument(
            destination,
            metavar="FILE",
            type=Path,
            help=f"Path to the {label} export",
        )
        _add_output_arguments(import_parser)

    collect_all = subparsers.add_parser(
        "collect-all",
        help="Run every source listed in ENABLED_SOURCES",
    )
    collect_all.add_argument(
        "--naukri-file",
        dest="naukri_path",
        type=Path,
        help="Override NAUKRI_IMPORT_PATH for this run",
    )
    collect_all.add_argument(
        "--indeed-file",
        dest="indeed_path",
        type=Path,
        help="Override INDEED_IMPORT_PATH for this run",
    )
    collect_all.add_argument(
        "--linkedin-file",
        dest="linkedin_path",
        type=Path,
        help="Override LINKEDIN_IMPORT_PATH for this run",
    )
    for option, destination, setting in (
        ("--wellfound-file", "wellfound_path", "WELLFOUND_IMPORT_PATH"),
        ("--yc-file", "yc_jobs_path", "YC_JOBS_IMPORT_PATH"),
        ("--instahyre-file", "instahyre_path", "INSTAHYRE_IMPORT_PATH"),
        ("--cutshort-file", "cutshort_path", "CUTSHORT_IMPORT_PATH"),
        ("--hirist-file", "hirist_path", "HIRIST_IMPORT_PATH"),
    ):
        collect_all.add_argument(
            option,
            dest=destination,
            type=Path,
            help=f"Override {setting} for this run",
        )
    _add_output_arguments(collect_all)
    return parser


def _add_output_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--send-email",
        action="store_true",
        help="Send the result using configured SMTP settings",
    )
    parser.add_argument(
        "--preview",
        type=Path,
        help="Write the generated HTML email to this local path",
    )
    parser.add_argument(
        "--people-file",
        type=Path,
        help="Attach a stateless Apollo people-research JSON handoff",
    )
    parser.add_argument(
        "--research-request",
        type=Path,
        help="Write eligible jobs as a JSON request for Apollo people research",
    )
    parser.add_argument(
        "--apollo-csv",
        dest="apollo_csv",
        type=Path,
        help="Attach contacts from an Apollo web export (CSV or XLSX)",
    )
    apollo = parser.add_mutually_exclusive_group()
    apollo.add_argument(
        "--apollo",
        dest="apollo_research",
        action="store_true",
        default=None,
        help="Look up recruiter contacts through the Apollo API for this run",
    )
    apollo.add_argument(
        "--no-apollo",
        dest="apollo_research",
        action="store_false",
        default=None,
        help="Skip the Apollo contact lookup for this run",
    )


async def _run_pipeline(
    *,
    sources: set[JobSource] | None,
    naukri_path: Path | None,
    indeed_path: Path | None,
    linkedin_path: Path | None,
    wellfound_path: Path | None,
    yc_jobs_path: Path | None,
    instahyre_path: Path | None,
    cutshort_path: Path | None,
    hirist_path: Path | None,
    people_file: Path | None,
    research_request: Path | None,
    apollo_csv: Path | None,
    apollo_research: bool | None,
    send_email: bool,
    preview: Path | None,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    result = await JobDiscoveryPipeline(settings).run(
        sources=sources,
        naukri_path=naukri_path,
        indeed_path=indeed_path,
        linkedin_path=linkedin_path,
        wellfound_path=wellfound_path,
        yc_jobs_path=yc_jobs_path,
        instahyre_path=instahyre_path,
        cutshort_path=cutshort_path,
        hirist_path=hirist_path,
        people_research_path=people_file,
        apollo_csv_path=apollo_csv,
        apollo_research=apollo_research,
        send_email=send_email,
    )

    if research_request is not None:
        research_jobs = (
            select_notification_jobs(
                result.jobs,
                limit=min(settings.people_research_max_jobs, len(result.jobs)),
            )
            if result.jobs
            else []
        )
        envelope = PeopleResearchEnvelope(
            generated_at=datetime.now(UTC),
            jobs=[
                JobPeopleResearch(
                    job_url=item.job.job_url,
                    company=item.job.company,
                    job_title=item.job.title,
                    source=item.job.source,
                    external_id=item.job.external_id,
                )
                for item in research_jobs
            ],
        )
        resolved_request = await asyncio.to_thread(
            _write_research_request,
            research_request,
            envelope,
        )
        print(f"Apollo research request written to {resolved_request}")

    if preview is not None:
        preview_limit = settings.notification_max_jobs or len(result.jobs)
        preview_jobs = (
            select_notification_jobs(result.jobs, limit=preview_limit) if result.jobs else []
        )
        html_body, _ = render_jobs_email(
            preview_jobs,
            generated_at=datetime.now(UTC),
            total_jobs=len(result.jobs),
        )
        resolved_preview = await asyncio.to_thread(_write_preview, preview, html_body)
        print(f"Email preview written to {resolved_preview}")

    for source_status in result.source_statuses:
        state = "healthy" if source_status.healthy else "failed"
        details = (
            f"{source_status.source.value}: {state}, "
            f"jobs={source_status.jobs_collected}, "
            f"skipped={source_status.skipped_records}, "
            f"duplicates={source_status.duplicate_records}"
        )
        if source_status.error:
            details = f"{details}, error={source_status.error}"
        print(details)

    healthy = sum(status.healthy for status in result.source_statuses)
    failed = len(result.source_statuses) - healthy
    print(
        f"Collected {len(result.jobs)} eligible unique jobs from {healthy} operation(s); "
        f"{failed} operation(s) failed; email_sent={result.email_sent}."
    )
    if result.jobs_filtered_out:
        print(
            f"Filtered out {result.jobs_filtered_out} jobs: "
            + ", ".join(f"{reason}={count}" for reason, count in result.filter_reasons.items())
        )
    if result.email_skipped_reason:
        print(f"Email skipped: {result.email_skipped_reason}.")
    companies = Counter(item.job.company for item in result.jobs)
    if companies:
        ordered = sorted(companies.items(), key=lambda kv: (-kv[1], kv[0]))
        listing = ", ".join(f"{name} ({count})" for name, count in ordered)
        print(f"Companies hiring now ({len(companies)}): {listing}")
        without_contacts = sorted({item.job.company for item in result.jobs if not item.people})
        if without_contacts and (result.contacts_attached or people_file is not None):
            print("No contacts yet for: " + ", ".join(without_contacts))
    if result.resumes_tailored:
        print(f"Tailored {result.resumes_tailored} ATS resume(s):")
        for path in result.tailored_resume_paths:
            print(f"  {path}")
    if people_file is not None or result.contacts_attached:
        print(
            f"Attached {result.contacts_attached} researched contact(s) "
            f"to {result.jobs_with_contacts} job(s)."
        )
    return 1 if healthy == 0 else 0


def _write_preview(path: Path, html_body: str) -> Path:
    path.write_text(html_body, encoding="utf-8")
    return path.resolve()


def _write_research_request(path: Path, envelope: PeopleResearchEnvelope) -> Path:
    path.write_text(envelope.model_dump_json(indent=2), encoding="utf-8")
    return path.resolve()


def main() -> None:
    args = _build_parser().parse_args()
    source_map = {
        "collect-greenhouse": {JobSource.GREENHOUSE},
        "collect-lever": {JobSource.LEVER},
        "collect-ashby": {JobSource.ASHBY},
        "collect-smartrecruiters": {JobSource.SMARTRECRUITERS},
        "collect-google-jobs": {JobSource.GOOGLE_JOBS},
        "collect-naukri": {JobSource.NAUKRI},
        "import-naukri": {JobSource.NAUKRI},
        "collect-indeed": {JobSource.INDEED},
        "import-indeed": {JobSource.INDEED},
        "import-linkedin": {JobSource.LINKEDIN_IMPORT},
        "import-wellfound": {JobSource.WELLFOUND},
        "import-yc": {JobSource.YC_JOBS},
        "import-instahyre": {JobSource.INSTAHYRE},
        "import-cutshort": {JobSource.CUTSHORT},
        "import-hirist": {JobSource.HIRIST},
        "collect-all": None,
    }
    raise SystemExit(
        asyncio.run(
            _run_pipeline(
                sources=source_map[args.command],
                naukri_path=getattr(args, "naukri_path", None),
                indeed_path=getattr(args, "indeed_path", None),
                linkedin_path=getattr(args, "linkedin_path", None),
                wellfound_path=getattr(args, "wellfound_path", None),
                yc_jobs_path=getattr(args, "yc_jobs_path", None),
                instahyre_path=getattr(args, "instahyre_path", None),
                cutshort_path=getattr(args, "cutshort_path", None),
                hirist_path=getattr(args, "hirist_path", None),
                people_file=args.people_file,
                research_request=args.research_request,
                apollo_csv=args.apollo_csv,
                apollo_research=args.apollo_research,
                send_email=args.send_email,
                preview=args.preview,
            )
        )
    )


if __name__ == "__main__":
    main()
