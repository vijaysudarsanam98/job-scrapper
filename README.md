# AI Job Discovery Agent

A portfolio-quality, stateless V1 of a job discovery pipeline. The first implemented source is
Greenhouse. It uses Greenhouse's public Job Board API, normalizes every published job, deduplicates
within the current run, and can send the full result set as an HTML email.

No jobs are filtered by score and no jobs are stored. Because there is no persistent state, every
email contains all jobs collected in that run; "new" versus "previously seen" is intentionally not
claimed.

See [docs/architecture.md](docs/architecture.md) for architecture decisions and limitations.

## Local setup

Python 3.12 or newer is required.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

Set `GREENHOUSE_BOARD_TOKENS` in `.env` to one or more comma-separated tokens. For example, the
token is `example` for a board URL ending in `/example`.

Collect jobs and write a safe local email preview without sending anything:

```bash
python -m app.cli collect-greenhouse --preview job-email-preview.html
```

Configure the `SMTP_*`, `EMAIL_FROM`, and `EMAIL_RECIPIENTS` values in `.env`, then send:

```bash
python -m app.cli collect-greenhouse --send-email
```

Start the API:

```bash
uvicorn app.main:app --reload
curl http://127.0.0.1:8000/health
curl -X POST http://127.0.0.1:8000/api/v1/runs/greenhouse
```

If `API_KEY` is configured, add `-H 'X-API-Key: your-key'` to the manual run request. Add
`?send_email=true` only after SMTP is configured.

## Tests and checks

Tests use HTTPX's in-memory transport and do not call Greenhouse or an SMTP server.

```bash
pytest
ruff check .
```

## Docker

```bash
cp .env.example .env
docker compose up --build
```

The optional in-process scheduler is disabled by default. Set `SCHEDULER_ENABLED=true` and the
schedule settings in `.env` for a single-replica deployment. For production, an external cron that
runs the CLI is easier to reason about and cannot accidentally duplicate schedules across replicas.

