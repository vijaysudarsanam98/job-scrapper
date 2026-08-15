import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

from app.config.settings import get_settings
from app.email.renderer import render_jobs_email
from app.logging import configure_logging
from app.schemas.job import JobSource
from app.services.pipeline import JobDiscoveryPipeline


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="job-agent")
    subparsers = parser.add_subparsers(dest="command", required=True)

    greenhouse = subparsers.add_parser(
        "collect-greenhouse",
        help="Collect all jobs from configured Greenhouse boards",
    )
    _add_output_arguments(greenhouse)

    naukri = subparsers.add_parser(
        "collect-naukri",
        help="Collect from the configured authorized Naukri JSON feed",
    )
    _add_output_arguments(naukri)

    indeed = subparsers.add_parser(
        "collect-indeed",
        help="Collect from the configured authorized Indeed JSON feed",
    )
    _add_output_arguments(indeed)

    linkedin = subparsers.add_parser(
        "import-linkedin",
        help="Import a LinkedIn CSV or JSON export",
    )
    linkedin.add_argument("path", type=Path, help="Path to the LinkedIn export")
    _add_output_arguments(linkedin)

    collect_all = subparsers.add_parser(
        "collect-all",
        help="Run every source listed in ENABLED_SOURCES",
    )
    collect_all.add_argument(
        "--linkedin-file",
        type=Path,
        help="Override LINKEDIN_IMPORT_PATH for this run",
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


async def _run_pipeline(
    *,
    sources: set[JobSource] | None,
    linkedin_path: Path | None,
    send_email: bool,
    preview: Path | None,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    result = await JobDiscoveryPipeline(settings).run(
        sources=sources,
        linkedin_path=linkedin_path,
        send_email=send_email,
    )

    if preview is not None:
        html_body, _ = render_jobs_email(result.jobs, generated_at=datetime.now(UTC))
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
        f"Collected {len(result.jobs)} unique jobs from {healthy} operation(s); "
        f"{failed} operation(s) failed; email_sent={result.email_sent}."
    )
    return 1 if healthy == 0 else 0


def _write_preview(path: Path, html_body: str) -> Path:
    path.write_text(html_body, encoding="utf-8")
    return path.resolve()


def main() -> None:
    args = _build_parser().parse_args()
    source_map = {
        "collect-greenhouse": {JobSource.GREENHOUSE},
        "collect-naukri": {JobSource.NAUKRI},
        "collect-indeed": {JobSource.INDEED},
        "import-linkedin": {JobSource.LINKEDIN_IMPORT},
        "collect-all": None,
    }
    linkedin_path = getattr(args, "path", None) or getattr(args, "linkedin_file", None)
    raise SystemExit(
        asyncio.run(
            _run_pipeline(
                sources=source_map[args.command],
                linkedin_path=linkedin_path,
                send_email=args.send_email,
                preview=args.preview,
            )
        )
    )


if __name__ == "__main__":
    main()
