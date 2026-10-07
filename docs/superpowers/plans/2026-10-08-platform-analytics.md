# Platform analytics implementation plan

Goal: Implement the approved conversation plan: platform-only visitor, shop usage and stage timing analytics backed by PostgreSQL, mirrored as bounded Grafana events, with a 500,000,000-byte analytics budget.

Architecture: Dedicated analytics app; normalized routes and confirmed anonymous browser digests; daily summaries updated atomically alongside detail; daily PostgreSQL partitions for detail; fail-open instrumentation outside document transactions; existing operational metadata supplies shop usage.

## Tasks
1. Tracking and data: models, migrations, admission controls, middleware and browser confirmation. Tests cover cookie refusal, deduplication, traffic exclusion, CSRF and fail-open behavior.
2. Stage measurements: shared instrumentation for batch/file/conversion, session-bound browser timing, direct and resumable clients. Tests cover retries, failures, missing timing and ordinary upload regressions.
3. Reports and page: cached report service, exact browser counts over complete windows, usage and turnaround, dates and pagination, responsive accessible charts/tables. Tests cover authorization, boundaries, batch counting and missing history.
4. Retention and Grafana: physical-size accounting, concurrent admission, pressure pruning, hourly maintenance, dashboard JSON and deployment wiring. PostgreSQL integration tests cover real partition creation/drop, concurrent writers and physical limits.
5. Verification: full Python/JS suites, migration/config checks, PostgreSQL behavior and request/dashboard performance, fresh review.

## Defaults and constraints
- Public/customer traffic combined, shopkeeper workspace separate, administrators excluded.
- Default seven days; Asia/Kolkata calendar boundaries; up to 90 days detail, 13 calendar months summaries.
- Browser counts refer to confirmed first-party cookies, never people; no raw identifiers, URLs, IPs, filenames or document contents stored.
- 350 MB warning; 400 MB prune; 450 MB admission stop; 500 MB total analytics limit including indexes and child tables.
- Grafana remains operational diagnostics, not a dependency of the platform page. Production deploy is a separate external write requiring a reviewable build first.
