# AI Job Discovery Agent

A stateless job-discovery pipeline that collects jobs, normalizes them into one schema, applies the
configured notification eligibility rules, deduplicates within the current run, and sends eligible
results in an HTML email. A match score can order eligible jobs, but it never removes one.

Implemented sources:

- Greenhouse public Job Board API
- Lever public Postings API
- Ashby public Job Postings API
- SmartRecruiters public Posting API
- Google Jobs through the documented SerpApi API, preserving publisher and apply links
- Naukri browser-extension CSV/JSON/XLSX import, with an authorized JSON feed fallback
- Indeed browser-extension CSV/JSON/XLSX import, with an authorized JSON feed fallback
- LinkedIn CSV/JSON/XLSX import (no LinkedIn browser automation)
- YC Work at a Startup public India pages, using structured JobPosting metadata
- Wellfound, Instahyre, Cutshort, and Hirist CSV/JSON/XLSX imports

No jobs are persisted. Every email therefore contains all jobs collected in that run; the system
cannot distinguish newly discovered jobs from previously seen jobs.

An optional Apollo/Codex research handoff can add up to two relevant professionals beneath each
job: normally a recruiter and an engineering leader or team member. It includes public profile
links, concise relevance evidence, and an unsent message draft. It does not collect phone numbers,
personal email addresses, or automatically contact anyone.

See [docs/architecture.md](docs/architecture.md) for architecture and access decisions.

## Source access model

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

Lever, Ashby, and SmartRecruiters are collected automatically using their documented public
company-board APIs. Configure the final identifier from each company's hosted board URL. These
APIs list one company at a time; they are not global keyword-search APIs.

YC's public India page and each public job's schema.org `JobPosting` metadata are collected
automatically. Wellfound, Instahyre, Cutshort, and Hirist use the same stateless local export
boundary as LinkedIn: provide a CSV, JSON, or XLSX file from an export you are authorized to use.
Wellfound currently rejects direct server requests, so the project does not bypass that control.
The project does not automate logins, CAPTCHAs, or reverse-engineered private endpoints.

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
ENABLED_SOURCES=greenhouse,lever,ashby,smartrecruiters,serpapi,naukri,indeed,linkedin,wellfound,yc,instahyre,cutshort,hirist
GREENHOUSE_BOARD_TOKENS=turing
LEVER_SITES=lever
ASHBY_BOARDS=Ashby
SMARTRECRUITERS_COMPANIES=smartrecruiters
SERPAPI_API_KEY=
SERPAPI_SEARCH_QUERIES=AI software engineer Bangalore;LLM GenAI agent engineer Bangalore;AI software engineer remote India
SERPAPI_LOCATION=Bengaluru, Karnataka, India
SERPAPI_COUNTRY=in
SERPAPI_PAGES_PER_QUERY=2
GOOGLE_JOBS_API_PROVIDER=serpapi
NAUKRI_IMPORT_PATH=./naukri-jobs.csv
INDEED_IMPORT_PATH=./indeed-jobs.json
LINKEDIN_IMPORT_PATH=./linkedin-jobs.csv
WELLFOUND_IMPORT_PATH=./wellfound-jobs.csv
YC_JOBS_IMPORT_PATH=./yc-jobs.csv
INSTAHYRE_IMPORT_PATH=./instahyre-jobs.csv
CUTSHORT_IMPORT_PATH=./cutshort-jobs.csv
HIRIST_IMPORT_PATH=./hirist-jobs.csv
IMPORT_MAX_FILE_SIZE_MB=25
NOTIFICATION_MIN_JOBS=20
NOTIFICATION_MAX_JOBS=0
NOTIFICATION_MAX_AGE_DAYS=7

SEARCH_KEYWORDS=AI Engineer,Applied AI Engineer,GenAI Engineer
SEARCH_LOCATIONS=Bengaluru,Remote
AI_JD_KEYWORDS=LangChain,LangGraph,LlamaIndex,chatbot,AI agent,agentic AI,Claude API,Claude model,Claude Code,OpenAI API,Azure OpenAI,ChatGPT,GPT,LLM,RAG,MCP,vector database,embedding,prompt engineering
NOTIFICATION_LOCATIONS=Bengaluru,Bangalore,Remote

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
python -m app.cli collect-lever
python -m app.cli collect-ashby
python -m app.cli collect-smartrecruiters
python -m app.cli collect-google-jobs
python -m app.cli collect-naukri
python -m app.cli collect-indeed
python -m app.cli import-naukri ./naukri-jobs.csv
python -m app.cli import-naukri ./naukri-jobs.xlsx
python -m app.cli import-indeed ./indeed-jobs.json
python -m app.cli import-indeed ./indeed-jobs.xlsx
python -m app.cli import-linkedin ./linkedin-jobs.csv
python -m app.cli import-linkedin ./linkedin-jobs.json
python -m app.cli import-wellfound ./wellfound-jobs.csv
python -m app.cli import-yc ./yc-jobs.csv
python -m app.cli import-instahyre ./instahyre-jobs.csv
python -m app.cli import-cutshort ./cutshort-jobs.csv
python -m app.cli import-hirist ./hirist-jobs.csv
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
  --wellfound-file ./wellfound-jobs.csv \
  --yc-file ./yc-jobs.csv \
  --instahyre-file ./instahyre-jobs.csv \
  --cutshort-file ./cutshort-jobs.csv \
  --hirist-file ./hirist-jobs.csv \
  --preview job-email-preview.html
```

After configuring `SMTP_*`, `EMAIL_FROM`, and `EMAIL_RECIPIENTS`:

```bash
python -m app.cli collect-all --send-email
```

## Apollo people research

There are two ways to attach contacts. A direct API lookup is the default when a key is
configured; the JSON handoff remains available for the Codex plugin workflow.

### Apollo web export (works on the free plan)

Apollo's REST API is not included in its Free plan, and returns HTTP 403 with `API_INACCESSIBLE`
even for a valid master key. The web app is not restricted the same way, so a manual export is
the free path to contacts:

1. In Apollo, search People, filter by company and by titles such as recruiter, technical
   recruiter, talent acquisition, or engineering manager.
2. Select the rows and use Export to CSV.
3. Attach the export to a run:

```bash
python -m app.cli collect-all --apollo-csv ~/Downloads/apollo-contacts.csv --send-email
```

`APOLLO_EXPORT_PATH` supplies the same file without the flag. CSV and XLSX are both accepted,
and column names are matched loosely, so `Person Linkedin Url`, `LinkedIn Url`, and `linkedin`
all work. Each row needs a name, a title, a company, and a person LinkedIn URL; rows without a
profile URL are skipped. Any email or phone column in the export is ignored on read, so the
same no-personal-contact-details boundary applies as everywhere else.

Contacts match jobs on a normalized company name, so one exported row for `Sarvam AI` covers
jobs listed under `Sarvam` and `Sarvam AI Technologies Pvt Ltd`. Recruiters sort ahead of
engineering leaders, and each job takes at most two.

### Direct Apollo API lookup

Set `APOLLO_API_KEY` and every run attaches up to two public profiles per job, normally a
recruiter and an engineering leader:

```dotenv
APOLLO_API_KEY=your_apollo_key
APOLLO_AUTO_RESEARCH=true
APOLLO_MAX_COMPANIES=25
APOLLO_PERSON_LOCATIONS=
```

```bash
python -m app.cli collect-all --send-email
python -m app.cli collect-all --no-apollo --preview preview.html
```

Only the documented People Search endpoint is called. Email unlock and enrichment endpoints
consume Apollo credits and return personal contact details, so they are never requested, and
masked email and phone fields are discarded on read. Contacts carry a public profile link,
relevance evidence, and an unsent draft, matching the same boundary as the file handoff.

Searches run once per company rather than once per job, so several roles at the same employer
cost one lookup. `APOLLO_MAX_COMPANIES` caps how many employers are searched in a run. Apollo
returns fuzzy employer matches, so a profile whose organization does not match the hiring
company is discarded rather than attached. An Apollo outage or rate limit is logged and the
email still sends without contacts.

A file supplied through `--people-file` always wins: jobs that already carry contacts are
skipped by the live lookup.

### Codex plugin handoff

The connected Apollo plugin is available to Codex, while this standalone Python process cannot
inherit that private plugin session. That integration uses a bounded, stateless JSON handoff:

1. Export up to 50 eligible jobs for research:

   ```bash
   python -m app.cli collect-all --research-request /tmp/jobs-for-apollo.json
   ```

2. Ask Codex to research the jobs in that file with the connected Apollo account. Codex searches
   for a relevant recruiter and engineering leader or team member, checks public role evidence,
   prepares a tailored message draft, and writes the completed JSON file. Any Apollo operation
   that consumes credits requires confirmation first.

3. Attach the completed handoff to the same job run and preview or send it:

   ```bash
   python -m app.cli collect-all \
     --people-file /tmp/apollo-people.json \
     --preview /tmp/job-email-with-people.html

   python -m app.cli collect-all \
     --people-file /tmp/apollo-people.json \
     --send-email
   ```

`PEOPLE_RESEARCH_PATH` can supply the JSON path without `--people-file`. The file is validated,
limited to 5 MB and 50 jobs by default, read for the current run, and never copied or retained by
the application. Contacts match by exact source ID first and normalized public job URL second.
Each job accepts at most two contacts and five evidence links per contact. Invalid research files
stop the run instead of silently sending an unenriched email.

The connected-plugin workflow is interactive, because plugin credentials are not exposed to the
scheduler. Unattended scheduled runs should use the direct API lookup above instead.

Every command reports per-source health, valid jobs, malformed skipped records, and exact import
duplicates. A command returns a non-zero exit status only when every selected operation fails.
When email is enabled, a run below `NOTIFICATION_MIN_JOBS` is reported but not sent.
`NOTIFICATION_MAX_JOBS=0` means there is no maximum; a positive value applies that cap. Eligible
jobs remain in the in-memory/API result and rejection counts are returned by reason. Jobs are
selected round-robin across sources, even when the maximum is unlimited, so one large company board
does not crowd every other source out of the message.

Before deduplication and email, the notification gate keeps engineering roles posted within
`NOTIFICATION_MAX_AGE_DAYS` (7 by default) when either the title is explicitly AI/ML/LLM-related or
the job description contains a configured `AI_JD_KEYWORDS` skill. This allows titles such as
Software Engineer, Forward Deployed Engineer, Solutions Architect, and Software Developer when the
JD mentions relevant work such as LangChain, LangGraph, RAG, chatbots, AI agents, Claude, MCP,
embeddings, or vector databases. `NOTIFICATION_LOCATIONS` limits delivery to Bengaluru/Bangalore or
roles identified as remote, including remote roles at US-based startups. It still excludes
Solutions Architect, DevOps, SRE, cloud/infrastructure, platform,
frontend/backend/full-stack, support, QA, security, sales, product-management, data-engineering,
firmware, embedded, electrical, mechanical, and hardware titles. Listings explicitly marked
part-time, internship, contract, temporary, freelance, or apprenticeship are also excluded.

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
all extension/export adapters except LinkedIn; `LINKEDIN_MAX_FILE_SIZE_MB` remains available for
LinkedIn.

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
