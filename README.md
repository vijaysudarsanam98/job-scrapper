# AI Job Discovery Agent

A stateless job-discovery pipeline that collects jobs, normalizes them into one schema,
deduplicates within the current run, and sends every result in an HTML email. A match score can
order jobs when matching is added, but it never removes a job.

Implemented sources:

- Greenhouse public Job Board API
- Naukri browser-extension CSV/JSON/XLSX import, with an authorized JSON feed fallback
- Indeed browser-extension CSV/JSON/XLSX import, with an authorized JSON feed fallback
- LinkedIn CSV/JSON/XLSX import (no LinkedIn browser automation)

No jobs are persisted. Every email therefore contains all jobs collected in that run; the system
cannot distinguish newly discovered jobs from previously seen jobs.

See [docs/architecture.md](docs/architecture.md) for architecture and access decisions.

## Naukri and Indeed access model

Naukri and Indeed do not offer a general public server-side job-search API for this use case.
Indeed's supported APIs are partner/employer integrations, while its publisher search integration
is a front-end JavaScript plugin. Naukri's documented integrations focus on recruiters, job
posting, and ATS partners.

The supported default workflow is manual, local export: use the selected Chrome extension on a
search-results page, export the results, then give that file to this application. The file is read
for the current run, normalized, emailed, and not copied into a database. The application does not
control the extension, call reverse-engineered private endpoints, or bypass bot protections.

Authorized JSON endpoints remain available as an optional fallback. `NAUKRI_FEED_URL` and
`INDEED_FEED_URL` must point to an endpoint you are authorized to use, such as an approved partner
export or your own adapter. A local import path takes precedence when both are configured. An
unavailable or malformed source is marked unhealthy while other sources continue.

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
ENABLED_SOURCES=greenhouse,naukri,indeed,linkedin
GREENHOUSE_BOARD_TOKENS=turing
NAUKRI_IMPORT_PATH=./naukri-jobs.csv
INDEED_IMPORT_PATH=./indeed-jobs.json
LINKEDIN_IMPORT_PATH=./linkedin-jobs.csv
IMPORT_MAX_FILE_SIZE_MB=25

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
python -m app.cli import-naukri ./naukri-jobs.csv
python -m app.cli import-naukri ./naukri-jobs.xlsx
python -m app.cli import-indeed ./indeed-jobs.json
python -m app.cli import-indeed ./indeed-jobs.xlsx
python -m app.cli import-linkedin ./linkedin-jobs.csv
python -m app.cli import-linkedin ./linkedin-jobs.json
```

Illustrative exports are available in `examples/` for Naukri, Indeed, and LinkedIn.

Run all sources listed in `ENABLED_SOURCES` and write an email preview without sending:

```bash
python -m app.cli collect-all --preview job-email-preview.html
```

Paths can also be supplied for one combined run:

```bash
python -m app.cli collect-all \
  --naukri-file ./naukri-jobs.csv \
  --indeed-file ./indeed-jobs.json \
  --linkedin-file ./linkedin-jobs.csv \
  --preview job-email-preview.html
```

After configuring `SMTP_*`, `EMAIL_FROM`, and `EMAIL_RECIPIENTS`:

```bash
python -m app.cli collect-all --send-email
```

Every command reports per-source health, valid jobs, malformed skipped records, and exact import
duplicates. A command returns a non-zero exit status only when every selected operation fails.

## Extension export contract

CSV, JSON, and XLSX exports can use common aliases. Header matching ignores spaces, hyphens,
underscores, and letter case. Supported examples include:

```text
title / job_title / jobTitle
company / company_name / companyName
job_url / url / link / jobLink / detailUrl
apply_url / applyUrl / external_apply_url / External Apply Link
job_id / jobId / id
posted_at / Posted At / date / Posted Date
description / Description Text / Description HTML
```

JSON can be a top-level list or contain a list under `jobs`, `results`, `items`, or `data`.
`title`, `company`, and a job URL are required. Missing descriptions are allowed. If an apply URL
is absent, the source job URL is used for both View and Apply. The first active XLSX sheet is read.
Malformed records are skipped without discarding valid rows. Exact duplicate IDs or URLs are
counted and removed within the import.

The default safety limits are 25 MB and 25,000 records per file. `IMPORT_MAX_FILE_SIZE_MB` controls
the Naukri and Indeed file-size limit; `LINKEDIN_MAX_FILE_SIZE_MB` remains available for LinkedIn.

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
