# V1 architecture

## Flow

V1 remains one maintainable Python application:

```text
Greenhouse API ───────────────┐
Lever/Ashby/SmartRecruiters ──┤
Naukri/Indeed export/feed ────┤
Other local job exports ──────┘
          │
          ▼
  NormalizedJob[]
          │
          ▼
 Conservative in-run deduplication
          │
          ▼
 Rank when matching is available
          │
          ▼
 Optional Apollo/Codex people handoff
          │
          ▼
 HTML + plain-text email
          │
          ▼
 Discard in-memory run data
```

FastAPI provides health and manual-run endpoints, APScheduler can run the same unified pipeline
daily, and the CLI can exercise each source independently. A failure in one source operation is
converted into a health status and does not cancel other operations.

## Stateless constraint

Jobs exist only for one pipeline run. This was an explicit product choice and means:

- Each email contains the complete current result set.
- First-seen and previously-seen jobs cannot be distinguished.
- Cross-run incremental collection and application tracking are unavailable.
- Health information is per-run rather than historical.

If "new today" becomes necessary, the smallest safe change is a durable set of source identifiers
and first-seen timestamps. The collectors and normalized schemas do not need to change.

## Source contracts

### Greenhouse

Greenhouse Job Board GET endpoints are public. The collector obtains the company name and calls
`GET /v1/boards/{board_token}/jobs?content=true`. It preserves `updated_at` separately and does not
mislabel it as a posting date.

### Naukri and Indeed

Neither platform documents a general public server-side job-search API for this job-seeker use
case. Employer/ATS posting APIs and Indeed's publisher JavaScript plugin do not provide an
appropriate backend collection contract. Calling reverse-engineered private endpoints would be
brittle and conflict with the project's compliance requirements.

The default Naukri and Indeed path is an offline import from a browser extension selected and run by
the user. CSV, JSON, and XLSX records share a bounded parser, then use source-specific aliases for
normalization. File size and record limits constrain resource use. Invalid rows and exact import
duplicates are reported independently. The input file is not copied or persisted.

Explicitly configured, authorized JSON feeds remain supported as a fallback. Their HTTP transport
has timeouts, bounded retry behavior, bearer-token support, tolerant response envelopes, and
source-specific field aliases. A configured local file takes precedence over a feed. Missing both
configurations becomes an unhealthy source status. No Playwright, CAPTCHA bypass, stealth, or proxy
rotation is included.

### Lever, Ashby, and SmartRecruiters

These collectors use documented, unauthenticated, company-scoped posting APIs. Identifiers are
strictly validated before being inserted into URL paths. Requests use timeouts and bounded retries
for network errors, HTTP 429, and 5xx responses. Lever and SmartRecruiters pagination is bounded;
SmartRecruiters detail failures fall back to the corresponding list record.

### LinkedIn

LinkedIn uses the same bounded offline CSV/JSON/XLSX import layer. Common column aliases are
normalized, malformed rows are counted and skipped, exact duplicate rows are counted, external ATS
apply links are preserved, and the LinkedIn job URL is the fallback apply link. No LinkedIn
automation is present.

### Wellfound, YC Jobs, Instahyre, Cutshort, and Hirist

YC Jobs reads its public India listing and the schema.org `JobPosting` metadata on linked public job
pages. That supplies stable title, company, location, employment type, and posted date fields.
Wellfound, Instahyre, Cutshort, and Hirist use the bounded local CSV/JSON/XLSX import layer. They
share tolerant common field aliases and retain their own source identity. Import files are read for
one run and never copied or persisted. Wellfound's HTTP 403 response is treated as an access
boundary rather than bypassed.

## Notification eligibility

The notification pipeline applies an explicit deterministic gate before in-run deduplication. It
keeps recent engineering roles when the title is explicitly AI-related or the job description
matches a configurable candidate-experience keyword such as LangChain, LangGraph, RAG, chatbot,
AI agent, Claude, LLM, MCP, embedding, or vector database. It still rejects adjacent DevOps,
infrastructure, general web, support, QA, security, sales, product, data-engineering, and hardware
titles. Jobs older than seven days or missing a posted date are rejected. Explicit part-time,
internship, contract, temporary, freelance, and apprenticeship markers are rejected. Per-reason
counts are returned in every run.

The notification location allowlist keeps Bengaluru/Bangalore and remote roles. Remote status may
come from the source's structured workplace type, its remote boolean, or an explicit remote marker
in the location string. Other onsite locations are rejected.

Notifications require at least 20 eligible jobs by default. A zero maximum means every eligible job
is included, while source-aware round-robin ordering interleaves the available boards in the email.

## Deduplication

The deduplicator checks, in order:

1. exact `source + external_id`;
2. normalized apply URL;
3. normalized job URL;
4. exact normalized company, title, location, and a substantial identical description.

The last check intentionally requires an exact rich signature. Title/company/location alone are
not enough because two genuine openings can share those values. When a duplicate is combined, all
source references are retained for email and diagnostics.

## Matching boundary

Candidate-profile, extracted-JD, and match-result Pydantic contracts exist, but the matcher is not
implemented in this source-extension milestone. When added, scores only affect ordering. The
pipeline contains no score threshold and never discards jobs based on match quality.

## People-research boundary

People research is an optional two-pass boundary. A collection run emits a JSON envelope containing
up to 50 eligible job URLs and source identifiers. Codex can use its connected Apollo plugin plus
public evidence to fill at most two professional contacts per job. A later run validates that
envelope, attaches contacts by exact source identifier or normalized job URL, renders their public
LinkedIn links and unsent message drafts, then discards the in-memory data.

The schema intentionally has no email-address or phone-number field, and the application never
sends outreach. Apollo actions that spend enrichment credits remain an explicit interactive
approval step. The plugin's private authentication is not available to the standalone Python
scheduler; unattended enrichment would require a separately authorized API adapter.

## Operational boundaries

- SMTP secrets, feed tokens, and API keys are environment settings and are never logged.
- Feed URL query strings are omitted from source status identifiers to avoid leaking credentials.
- HTTP 429, 5xx, timeouts, and network errors are retryable; 4xx authorization/access failures are
  not.
- Malformed individual records do not discard valid records from the same response.
- User-controlled text is escaped before HTML email rendering.
- The in-process scheduler is safe for one replica only.
