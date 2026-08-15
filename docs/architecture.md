# V1 architecture

## Decisions and constraints

V1 is deliberately a single Python application. FastAPI provides health and manual-run
endpoints, APScheduler can run the same pipeline daily, and a CLI makes local debugging easy.
Collectors are adapters around public or official source endpoints. Playwright is reserved for a
future source that has no realistic structured interface.

The application is stateless by request. Jobs exist only for the lifetime of one pipeline run:

```text
Greenhouse API -> normalize -> in-memory deduplicate -> rank (later) -> HTML email
```

Consequences of not retaining any state:

- Each run emails the full current result set.
- The application cannot distinguish first-seen jobs from previously seen jobs.
- Cross-run incremental collection, application tracking, and historical source health are not
  possible.
- Retries during a run are safe, but a process restart loses run information.

If the product later needs "new today", the smallest change is a durable set of source identifiers
with first-seen timestamps. A relational job history can still be added later without changing the
collector or normalized schemas.

## Components

- `app/collectors`: source-specific HTTP clients and normalization. A failure is represented as a
  typed collector error.
- `app/schemas`: normalized job, candidate, extracted JD, and match result contracts.
- `app/services/pipeline.py`: failure isolation by board, in-memory deduplication, email rendering,
  and delivery orchestration.
- `app/email`: safe HTML rendering and SMTP delivery.
- `app/api`: health and an optional API-key-protected manual trigger.
- `app/scheduler.py`: optional daily in-process schedule. It is suitable for one application
  replica only; multiple replicas would send duplicate emails.

## Greenhouse contract

Greenhouse Job Board GET endpoints are public. V1 calls the board endpoint to obtain the canonical
company name and `GET /v1/boards/{board_token}/jobs?content=true` to obtain every published job and
its description. A board token is configuration, not a search query.

The list response exposes `updated_at`, not a reliable posting date, so V1 preserves it as
`source_updated_at` and leaves `posted_at` empty. It does not mislabel an update time as a posting
time. Greenhouse salary metadata is not consistently present in the list response, so normalized
salary fields remain empty unless a trustworthy value is supplied by a later collector enhancement.

## Matching boundary

The Pydantic contracts for candidate profiles, structured job descriptions, and match results are
included now. The LLM provider and semantic matcher are intentionally postponed until the
Greenhouse ingestion slice is verified. Match scores will only control ordering; they will never be
used as an exclusion gate.

## Security and operations

- SMTP secrets and API keys come from environment variables and are never logged.
- HTTP requests have explicit timeouts and bounded retry attempts.
- Retries apply only to network failures, timeouts, HTTP 429, and HTTP 5xx responses.
- Board runs are concurrency-limited; failure of one board does not stop other boards.
- User/API content is escaped in generated email HTML.
- The manual run endpoint should be exposed publicly only when `API_KEY` is configured.

