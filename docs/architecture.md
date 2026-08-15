# V1 architecture

## Flow

V1 remains one maintainable Python application:

```text
Greenhouse API ───────────────┐
Naukri local export/feed ─────┤
Indeed local export/feed ─────┤
LinkedIn local export ────────┘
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

### LinkedIn

LinkedIn uses the same bounded offline CSV/JSON/XLSX import layer. Common column aliases are
normalized, malformed rows are counted and skipped, exact duplicate rows are counted, external ATS
apply links are preserved, and the LinkedIn job URL is the fallback apply link. No LinkedIn
automation is present.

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

## Operational boundaries

- SMTP secrets, feed tokens, and API keys are environment settings and are never logged.
- Feed URL query strings are omitted from source status identifiers to avoid leaking credentials.
- HTTP 429, 5xx, timeouts, and network errors are retryable; 4xx authorization/access failures are
  not.
- Malformed individual records do not discard valid records from the same response.
- User-controlled text is escaped before HTML email rendering.
- The in-process scheduler is safe for one replica only.
