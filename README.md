# AI Job Discovery Agent

A stateless job-discovery pipeline that collects jobs, normalizes them into one schema,
deduplicates within the current run, and sends every result in an HTML email. A match score can
order jobs when matching is added, but it never removes a job.

Implemented sources:

- Greenhouse public Job Board API
- Naukri authorized JSON feed/export adapter
- Indeed authorized JSON feed/partner-export adapter
- LinkedIn CSV/JSON import (no LinkedIn browser automation)

No jobs are persisted. Every email therefore contains all jobs collected in that run; the system
cannot distinguish newly discovered jobs from previously seen jobs.

See [docs/architecture.md](docs/architecture.md) for architecture and access decisions.

## Why Naukri and Indeed require configured feeds

Naukri and Indeed do not offer a general public server-side job-search API for this use case.
Indeed's supported APIs are partner/employer integrations, while its publisher search integration
is a front-end JavaScript plugin. Naukri's documented integrations focus on recruiters, job
posting, and ATS partners.

The application does not call reverse-engineered private endpoints or bypass bot protections.
`NAUKRI_FEED_URL` and `INDEED_FEED_URL` must point to JSON endpoints you are authorized to use,
such as an approved partner export or your own adapter. An unavailable or blocked source is marked
unhealthy while other sources continue.

Official references:

- [Indeed job posting integrations](https://docs.indeed.com/job-postings/)
- [Indeed authentication and partner access](https://docs.indeed.com/authentication)
- [Naukri XML/ATS posting integration](https://recruiterzone.naukri.com/now-job-postings-using-xml-feeds/)

## Local setup

Python 3.12 or newer is required.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

Configure sources in `.env`:

```dotenv
ENABLED_SOURCES=greenhouse,linkedin
GREENHOUSE_BOARD_TOKENS=turing
LINKEDIN_IMPORT_PATH=./linkedin-jobs.csv

SEARCH_KEYWORDS=AI Engineer,Applied AI Engineer,GenAI Engineer
SEARCH_LOCATIONS=Bengaluru,Remote

# Only when authorized feed endpoints are available:
NAUKRI_FEED_URL=
NAUKRI_FEED_TOKEN=
INDEED_FEED_URL=
INDEED_FEED_TOKEN=
```

Search keywords and locations are passed to authorized JSON feeds as the `keywords` and
`locations` query parameters. Each is a comma-separated value. Your adapter can ignore them or
translate them into its approved provider contract.

## CLI

Test each source independently:

```bash
python -m app.cli collect-greenhouse
python -m app.cli collect-naukri
python -m app.cli collect-indeed
python -m app.cli import-linkedin ./linkedin-jobs.csv
python -m app.cli import-linkedin ./linkedin-jobs.json
```

An illustrative file is available at `examples/linkedin_jobs.example.csv`.

Run all sources listed in `ENABLED_SOURCES` and write an email preview without sending:

```bash
python -m app.cli collect-all --preview job-email-preview.html
```

After configuring `SMTP_*`, `EMAIL_FROM`, and `EMAIL_RECIPIENTS`:

```bash
python -m app.cli collect-all --send-email
```

Every command reports per-source health, valid jobs, malformed skipped records, and exact import
duplicates. A command returns a non-zero exit status only when every selected operation fails.

## LinkedIn export contract

CSV and JSON exports can use common aliases, including:

```text
title / job_title / jobTitle
company / company_name / companyName
description / job_description / jobDescription
job_url / url / linkedin_url / detailUrl
apply_url / applyUrl / external_apply_url
job_id / jobId / id
posted_at / postedAt / date
```

JSON can be a top-level list or contain a list under `jobs`, `results`, `items`, or `data`.
`title`, `company`, and a job URL are required. Missing descriptions are allowed. If an apply URL
is absent, the LinkedIn URL is used for both View and Apply. Malformed records are skipped without
discarding valid rows.

## Authorized JSON feed contract

Naukri and Indeed adapters accept a top-level JSON list or a list under `jobs`, `results`, `items`,
or `data`. Field aliases are source-specific and tolerate common camelCase and snake_case names.
For example:

```json
{
  "jobs": [
    {
      "jobId": "123",
      "jobTitle": "AI Engineer",
      "companyName": "Example",
      "jobLocation": "Bengaluru",
      "jobDescription": "Build production AI systems",
      "jobUrl": "https://provider.example/jobs/123",
      "applyUrl": "https://company.example/jobs/123/apply",
      "postedAt": "2026-08-15T10:00:00Z"
    }
  ]
}
```

Feed tokens are sent in `Authorization: Bearer <token>`. HTTP 429, 5xx, timeouts, and network
failures receive bounded retries. HTTP 401/403 and malformed payloads fail immediately.

## API and scheduler

```bash
uvicorn app.main:app --reload
curl http://127.0.0.1:8000/health
curl -X POST http://127.0.0.1:8000/api/v1/runs/greenhouse
curl -X POST http://127.0.0.1:8000/api/v1/runs/all
```

If `API_KEY` is configured, add `X-API-Key` to manual run requests. Add `?send_email=true` only
after SMTP is configured.

The optional in-process scheduler runs `collect-all` and is disabled by default. Use it only with
one application replica; multiple replicas would create duplicate emails.

## Tests and checks

Tests use local files and HTTPX's in-memory transport. They never call Greenhouse, Naukri, Indeed,
LinkedIn, or SMTP.

```bash
pytest
ruff check .
ruff format --check .
```

## Docker

```bash
cp .env.example .env
docker compose up --build
```
