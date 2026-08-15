import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

from app.config.settings import get_settings
from app.email.renderer import render_jobs_email
from app.logging import configure_logging
from app.services.pipeline import GreenhousePipeline


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="job-agent")
    subparsers = parser.add_subparsers(dest="command", required=True)
    collect = subparsers.add_parser(
        "collect-greenhouse",
        help="Collect all jobs from the configured Greenhouse boards",
    )
    collect.add_argument(
        "--send-email",
        action="store_true",
        help="Send the result using configured SMTP settings",
    )
    collect.add_argument(
        "--preview",
        type=Path,
        help="Write the generated HTML email to this local path",
    )
    return parser


async def _collect_greenhouse(*, send_email: bool, preview: Path | None) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    result = await GreenhousePipeline(settings).run(send_email=send_email)

    if preview is not None:
        html_body, _ = render_jobs_email(result.jobs, generated_at=datetime.now(UTC))
        resolved_preview = await asyncio.to_thread(_write_preview, preview, html_body)
        print(f"Email preview written to {resolved_preview}")

    healthy = sum(status.healthy for status in result.board_statuses)
    failed = len(result.board_statuses) - healthy
    print(
        f"Collected {len(result.jobs)} unique jobs from {healthy} board(s); "
        f"{failed} board(s) failed; email_sent={result.email_sent}."
    )
    return 1 if healthy == 0 else 0


def _write_preview(path: Path, html_body: str) -> Path:
    path.write_text(html_body, encoding="utf-8")
    return path.resolve()


def main() -> None:
    args = _build_parser().parse_args()
    if args.command == "collect-greenhouse":
        raise SystemExit(
            asyncio.run(_collect_greenhouse(send_email=args.send_email, preview=args.preview))
        )


if __name__ == "__main__":
    main()
