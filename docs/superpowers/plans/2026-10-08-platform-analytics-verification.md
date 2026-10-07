# Analytics verification

Implementation base: production commit `6bdce128fdeb88bf1a96381ee2bf461fe62e6b7e` on `feature/platform-analytics`. The original checkout had existing line-ending changes and was left untouched. Production application, database and Grafana were not modified.

Verified with Python 3.14, Django 5.2.18 and a disposable PostgreSQL 18 cluster. CI repeats the suite on Python 3.12 with PostgreSQL 18.

- Full Python suite: 412 tests passed (four PostgreSQL-only checks skipped on SQLite and covered by the PostgreSQL run).
- PostgreSQL analytics suite: 33 tests passed, including physical partition reclamation, cross-connection nonblocking admission, retry timing rebinding, cookie-bound confirmation, capped confirmation writes, paused-state write suppression, and collection-gap coverage.
- JavaScript: all 41 tests passed.
- Django configuration and migration drift checks passed; deployment shell syntax and dashboard JSON validated.
- Partition migration reverse/forward round trip preserved 5,060 page-view records.
- Deployment helper exercised with temporary unit files and mocked systemctl; rendered application user/path, enabled hourly timer, and ran maintenance against the disposable database.
- Independent code review identified concurrency/coverage and retry edge cases. Regression tests reproduced the failures before corrections. The full suite also caught an ORM import dependency in the standalone Office supervisor; lazy instrumentation imports preserve that process.
- Chromium desktop (1440px) and mobile (390px) checks passed. Grid overflow found during visual inspection was corrected; wide tables scroll inside their panels and the mobile grid stays within its 366px content area.

Local performance fixture: 18 shops, 2,000 jobs and 5,000 page views. Django test client after warm-up, 60 public requests per collection mode, 50 cached dashboard requests. Public request p95: 20.31ms without collection, 31.30ms with collection (10.99ms added). Cold dashboard: 161.96ms; cached p95: 49.32ms. These are local measurements, not EC2 capacity predictions.

Deployment: review and merge to `prod`, apply migrations, enable `ANALYTICS_ENABLED=True`, verify `printezy-analytics.timer`, and import the updated Grafana dashboard using authenticated stack access. Update the site's privacy notice for browser analytics. The previously exposed Alloy ingestion token needs rotation in Grafana Cloud; no credential is included in this branch. Browser counts and new preparation timings begin when enabled; historical traffic is unavailable.
