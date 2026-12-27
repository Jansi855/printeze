# Printeze

## Shop location registration

Shop setup and owner settings now support optional current-location address autofill. Existing `address`, `city`, `state`, and `pin_code` fields are reused. Migration `printing/0007_shop_location` adds optional `locality`, `district`, `country` (default India), and nullable six-decimal `latitude`/`longitude`. Existing shops do not need coordinates. Setup still creates a pending shop; settings changes retain the existing approval status.

Only a click on **Use My Current Location** requests browser permission. HTTPS (or localhost) is required. Coordinates are sent with a CSRF-protected authenticated POST to `/api/location/reverse/`; this endpoint returns an address and never updates a shop. The form stores coordinates only when submitted. Coordinates survive manual address edits. Owners can access their own location, and superusers can review it with an explicit OpenStreetMap link. Customer pages do not expose coordinates. Location is self-reported, not proof of identity or shop existence.

`business/geocoding.py` normalizes Nominatim responses: locality uses neighbourhood/suburb/quarter/residential; city uses city/town/municipality/village; district uses county/state_district/district. Missing components do not block manual entry. Provider failures/timeouts, denied browser permission, unavailable GPS, and JavaScript-disabled browsers all retain manual registration.

Nominatim is a donated, limited public service. Follow its [usage policy](https://operations.osmfoundation.org/policies/nominatim/): user-triggered light use only, application-identifying User-Agent, attribution, caching, and an application-wide maximum of one request per second. Lookups have a six-second timeout, 24-hour bounded result cache, per-user request throttling, and a cross-process nonblocking file lock with a persistent request interval. Busy requests fail gracefully instead of queuing workers. No account details or shop names are sent to the provider. Do not use detection from a private/confidential location.

Optional environment settings: `NOMINATIM_URL`, `NOMINATIM_USER_AGENT`, `GEOCODING_CACHE_DIR`. Defaults point to Nominatim and identify Printeze. The cache directory defaults to `.geocoding-cache` beside the application and must be private, writable, persistent, and shared by all Gunicorn workers on the same EC2 host. Do not serve it through Nginx/static/media. For multiple application hosts, centralize lookup/rate limiting or change provider before scaling; separate directories or hosts do not share this gate. Provider switching requires an environment update and service restart, not registration changes.

Deploy this feature with `python manage.py migrate` and `python manage.py collectstatic --noinput` before restarting the app. No additional Python dependencies are required. Actual device permission/GPS behavior and physical-location accuracy should be checked on Android Chrome, iPhone Safari, desktop Chrome, and Edge during rollout.

Printeze is a privacy-focused QR-based print request system. A customer opens a shop-specific link on their phone, uploads a document, chooses print settings, and receives a four-digit request code. Authorised shopkeepers can preview and print the document in the browser, then complete the request so the uploaded file is deleted.

## Platform features

- Mobile-first, account-free customer uploads
- PDF, JPG, JPEG, PNG, DOC, DOCX, PPT, and PPTX validation; Office files are converted to PDF for browser preview and printing
- Shop-specific QR codes and upload links
- Four-digit customer code plus internal UUID
- One shopkeeper account per store and protected dashboard
- Search, status filters, ordering, statistics, and 7-second queue polling
- Server-rendered, watermarked PDF/image preview pages behind shopkeeper authorization
- Authorized inline PDF responses and dedicated print-only image pages
- Protected page routes and private no-store/no-cache responses
- Immediate file deletion on completion or cancellation
- Idempotent expiry cleanup command
- Superuser-only Platform Dashboard for approvals, shops, and metadata reports
- Django Admin retained separately for technical recovery and advanced maintenance
- Responsive public, upload, and shopkeeper interfaces
- Self-service shop-owner registration with immediate local account activation
- Draft, pending approval, active, suspended, and rejected shop lifecycle
- Django Admin approval, rejection, suspension, and reactivation actions with owner email notifications
- Dedicated responsive owner workspace for store settings, capabilities, opening hours, QR, analytics, activity, and account details
- Database-enforced single-store ownership and server-side shop authorization
- Password reset through Django's signed one-time reset links
- Shop-scoped audit history for sensitive account and printing actions

## Technology

Python, Django, Django templates, SQLite for local development, PostgreSQL-compatible database configuration, Django storage abstraction, vanilla JavaScript, and custom CSS. No React, payment system, or printer agent is included.

## Local setup

1. Install Python 3.11 or newer.
2. Create and activate a virtual environment.

   Windows:

   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   ```

   macOS/Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. Install dependencies and create local configuration.

   ```powershell
   pip install -r requirements.txt
   copy .env.example .env
   ```

   In PowerShell, `Copy-Item .env.example .env` is equivalent. On macOS/Linux, use `cp .env.example .env`.

4. Prepare the database and create an administrator.

   ```bash
   python manage.py migrate
   python manage.py createsuperuser
   ```

5. Run the application.

   ```bash
   python manage.py runserver
   ```

Visit `http://127.0.0.1:8000/register/` to run the self-service Shopkeeper flow. Registration signs the new Shopkeeper in immediately and opens store setup. Submit the store, then sign in through `http://127.0.0.1:8000/login/` as a superuser. Superusers are redirected to the Platform Dashboard at `/platform/`, where pending stores can be reviewed and approved. The Shopkeeper can then generate the QR and operate the store without using Django Admin.

Create local superusers only through Django's trusted management command:

```bash
python manage.py createsuperuser
```

Do not hardcode or automatically provision predictable production superuser credentials. Use the deployment provider's secure management-command mechanism. Django Admin remains available at `/admin/` for technical administration, but `/platform/` is the normal operational interface.

Existing shops, users, print jobs, and historical role records are preserved. Migration 0006 copies existing active owner memberships into Shop.owner. Historical StaffProfile, ShopMembership, and StaffInvitation tables are retained but are not used for authorization and are no longer exposed in Admin. Ambiguous ownership stops migration for explicit resolution.

## Environment variables

Copy `.env.example` to `.env`. Important settings include:

- `DJANGO_SECRET_KEY`: required secret in production.
- `DJANGO_DEBUG`: set to `False` in production.
- `DATABASE_URL`: PostgreSQL URL in production; blank uses SQLite.
- `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`: comma-separated deployment hosts/origins.
- `FILE_STORAGE_BACKEND`: Django storage backend import path. Local filesystem is the default.
- `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_STORAGE_BUCKET_NAME`, `AWS_S3_ENDPOINT_URL`, `AWS_S3_REGION_NAME`, and `AWS_S3_ADDRESSING_STYLE`: supplied by the chosen private S3-compatible storage provider.
- `MAX_UPLOAD_SIZE_MB`: defaults to 200; the browser checks each selected file before PDF inspection or upload. File sizes use 1024 × 1024 bytes per MB.
- `MAX_UPLOAD_FILES`: defaults to 10 files in one request.
- `PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS`: maximum preparation budget for one upload batch; defaults to 90 seconds.
- `RESUMABLE_UPLOADS_ENABLED`: defaults to `False`; enable it only after bucket CORS is configured.
- `PRINT_JOB_EXPIRY_MINUTES`: defaults to 60.
- `DEFAULT_FROM_EMAIL`: sender used by approval, invitation, and password-reset messages.
- `EMAIL_BACKEND`: defaults to Django's console backend for local development.
- `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, and `EMAIL_USE_TLS`: production SMTP configuration.
- Secure-cookie and HTTPS redirect flags should be enabled behind production HTTPS.

Do not commit `.env` or real credentials.

## Secure preview architecture

For an active, authorised request, the controlled preview interface receives temporary PNG pages with a subtle request watermark. Image uploads are decoded and re-rendered through Pillow before preview. The original PDF is available only through the separately authorized print route. With S3-compatible storage, an authorized request is redirected to a short-lived signed object URL so document bytes travel directly from storage to the browser and support byte-range reads; the bucket remains private.

Preview and print routes repeat all authorization checks on every application request: an authenticated active shopkeeper, shop access to the PrintJob, an active non-expired job, and an existing source file. Signed object URLs expire after `DOCUMENT_URL_TTL_SECONDS` (never later than the job), use inline/no-store response overrides, and do not make the bucket public. Responses use private `no-store`/`no-cache` headers, `nosniff`, and a restrictive content security policy. There is no public media route or attachment-style document download endpoint.

Temporary watermarked preview artifacts use private storage keys under `printpreviews/<job-uuid>/`. They are regenerated when needed and removed when a request is completed, cancelled, or expired.

## Printing workflow

The job detail page prominently shows copies, colour mode, paper, sides, page range, and orientation. The shopkeeper then opens the print route. PDFs are returned as an authorized `application/pdf` response with private no-store headers and an inline disposition; image jobs use a dedicated aspect-ratio-preserving print layout. Print CSS removes Printeze navigation, instructions, buttons, and other application UI from physical output.

The application does not claim to force operating-system or printer-driver settings. Shopkeepers must match the customer's preferences in the system print dialog. Opening Preview or Print does not change the job to completed and does not delete any data. After verifying the physical output, the shopkeeper selects **Done** to complete the job and delete its temporary files.

## File storage and privacy

The database stores metadata, not file blobs. Uploads use random UUID paths such as `printjobs/<uuid>/document.pdf`; the original filename is retained only for display. Files are never exposed through a public media route. Authenticated, shop-authorised shopkeepers receive a short-lived signed original-object URL only when they initiate PDF printing. Watermarked preview artifacts use the same signed delivery mechanism.

The default local filesystem backend is for development. Production can switch to a private S3-compatible object storage backend through Django's storage API without changing print-job business logic. Configure that backend in `FILE_STORAGE_BACKEND` and provide its documented credentials as environment variables. Run `python manage.py configure_upload_cors` once after setting `SITE_URL` and `CSRF_TRUSTED_ORIGINS`; the storage credential needs permission to update bucket CORS. Then set `RESUMABLE_UPLOADS_ENABLED=True` to use resumable 5 MiB multipart transfers directly from the browser. Until both steps are complete, the original server upload remains active.

Completing and cancelling a request remove generated preview artifacts and the original before changing the status. Expiration revokes a job as soon as its deadline passes, then cleanup removes the artifacts and retries failed deletions. Expired jobs remain unavailable while storage cleanup is retrying.

Browser security has real limits: screenshots, developer tools, browser internals, operating-system caches, print spool files, screen recording, virtual printers, and determined reproduction of visible information cannot be prevented by a normal web application. Printeze does not claim otherwise and does not rely on disabling right-click or keyboard shortcuts as a security boundary.

## Supported formats

- PDF: server-rendered preview and multi-page print output
- JPG, JPEG, PNG: protected preview and aspect-ratio-preserving print output
- DOC, DOCX, PPT, and PPTX: converted to PDF on upload, then use the protected PDF preview and print routes. The original filename remains visible on the request; the uploaded Office source is removed after conversion.

Office conversion requires LibreOffice Writer and Impress (`soffice` or `libreoffice`) on every application worker. Set `SOFFICE_BINARY` to an executable path if it is not on `PATH`. Each conversion has a 60-second timeout by default (`OFFICE_CONVERSION_TIMEOUT_SECONDS`), and the full file preparation batch has a shared 90-second budget by default (`PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS`). Conversion uses a temporary profile per request and rejects empty or oversized PDF output. The deployment script checks that the binary is present before updating the service.

## Expiry cleanup

Print jobs expire after 60 minutes by default (`PRINT_JOB_EXPIRY_MINUTES`). The EC2 deployment installs a systemd timer that runs cleanup every five minutes, deleting expired files and marking their jobs expired. Expired jobs become unavailable at the 60-minute mark; their files are removed on the next cleanup run. Local development and other hosts must schedule this command themselves:

```bash
python manage.py cleanup_expired_print_jobs
```

It safely deletes files for overdue pending, printing, or failed jobs and marks them expired. It is safe to run repeatedly and tolerates files that are already missing.

## Public website content

Superusers manage public content at **Platform Dashboard → Site Settings** (`/platform/site-settings/`). This edits one database-constrained global record; shopkeepers and anonymous visitors cannot access it. Apply the additive `core/0001_initial` migration with `python manage.py migrate`. It creates only the website settings table and does not change printing data or workflows.

The editor supports the tagline, support email/phone, LinkedIn, Instagram, X/Twitter, YouTube, Facebook, optional ZaraIT URL, About title/preview/body, Terms title/introduction, effective date, and governing-law wording. Public branding stays Printeze. Blank social links are hidden, and ZaraIT stays plain text without a configured URL. Public pages share one settings query per request and use application defaults when no record exists.

`/about/` and the homepage preview use escaped plain text. `/terms/` retains its standard legal sections while allowing custom introductory/business content; `/privacy/` remains separate. About is included in the public sitemap. The owner must supply real social/contact/ZaraIT values, choose a Terms effective date, and arrange professional legal review (including governing law and liability wording) before large-scale commercial launch. Existing environment support/governing-law values are copied when the editor first creates the record; afterwards the database values are authoritative.

## Running tests

```bash
python manage.py test
```

Coverage includes immediate owner account creation and validation, unique store slugs, approval/rejection/suspension transitions, owner authorization, single-store constraints, legacy-role denial, superuser-only administration, QR safety, password reset, paused stores, uploads, customer success, shopkeeper authentication, shop isolation, protected PDF/image rendering, no-store headers, print-only output, inactive/expired/cancelled/completed access denial, source and artifact deletion, expiry cleanup, public-storage rejection, and homepage/dashboard/search/filter/QR/admin regressions.

## Roles and onboarding

- **Customer:** No account. Opens an active shop's QR link, uploads a document, chooses settings, and receives a code.
- **Shopkeeper:** Registers at /register/, signs in immediately, and submits one store as PENDING_APPROVAL. Only after superuser approval can the shopkeeper access that store's QR, queue, secure preview/print, completion/cancellation, and reports. Cannot access platform Admin or another store.
- **Superuser:** Signs in through `/login/` and is redirected to `/platform/`. The Platform Dashboard manages shop approval/rejection, suspension/reactivation, shopkeeper metadata, and platform reports. `/admin/` remains available only as a technical interface.

Shop.owner is a nullable OneToOne relationship to Django User, protected against account deletion. Null allows existing platform-managed shops such as Main Library to stay intact; a superuser can assign their shopkeeper in Admin. The database permits at most one owner per store and one store per owner. New registrations always assign ownership server-side.

Email verification remains deferred. Store decisions and password resets still use Django email settings. Staff management, invitation acceptance, and SHOP_ADMIN/SUPERADMIN profile-based permissions have been retired. Existing /staff/ print URLs are compatibility routes for shopkeepers and actual superusers, not a separate business role.

Only ACTIVE, enabled stores accepting requests receive uploads. Pending/rejected/suspended stores cannot receive customer documents. The secure deletion lifecycle remains in effect.

## Audit and analytics

`AuditLog` records the actor, shop, action, safe object identifier, and timestamp for onboarding, approval, preview/print initiation, completion/cancellation/expiry, and file-deletion outcomes. It never stores passwords, document content, storage credentials, or document URLs. Owner analytics query only that owner's shop and use retained `PrintJob` metadata—not document contents.

## Local acceptance sequence

1. Register at http://127.0.0.1:8000/register/ and complete /business/setup/.
2. Confirm the store shows Pending Approval and cannot receive uploads.
3. Create a trusted superuser with `python manage.py createsuperuser`, sign in at `/login/`, and approve the pending shop from `/platform/approvals/`.
4. Sign in as the shopkeeper at /login/; open /business/qr/ and display the poster.
5. As a customer, upload a PDF through /s/<shop-slug>/.
6. As the shopkeeper, preview, print, and complete the request from the print queue.
7. Confirm the document and preview artifacts are deleted and reports remain scoped to the store.

Useful URLs: `/register/`, `/login/`, `/forgot-password/`, `/business/dashboard/`, `/business/qr/`, `/business/analytics/`, `/staff/dashboard/`, `/platform/`, `/platform/shops/`, `/platform/approvals/`, `/platform/reports/`, and `/admin/`.

## Deployment overview

Printeze is prepared for a provider-portable showcase deployment. The web app is Django served by Gunicorn; PostgreSQL is configured solely through `DATABASE_URL`; customer documents use private S3-compatible object storage; and public CSS, JavaScript, and images are collected and served by WhiteNoise. Customer documents are not static files and must never be exposed as a public media directory.

The Linux build command is:

```bash
bash build.sh
```

The script installs dependencies, collects static assets, and applies migrations. The production start command is:

```bash
gunicorn printezy.wsgi:application
```

The anonymous health-check URL is `/health/`. It returns only `{"status": "ok"}`. A reverse proxy may terminate HTTPS and forward `X-Forwarded-Proto: https`; Django trusts only that exact header/value pair through `SECURE_PROXY_SSL_HEADER`.

### Local environment example

Create `.env` from `.env.example`; `.env` is ignored by Git. This is an example only:

```dotenv
DJANGO_SECRET_KEY=<generated-local-secret>
DJANGO_DEBUG=True
DATABASE_URL=
ALLOWED_HOSTS=localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000
FILE_STORAGE_BACKEND=django.core.files.storage.FileSystemStorage
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
AWS_STORAGE_BUCKET_NAME=
AWS_S3_ENDPOINT_URL=
AWS_S3_REGION_NAME=auto
AWS_S3_ADDRESSING_STYLE=path
MAX_UPLOAD_SIZE_MB=200
MAX_UPLOAD_FILES=10
PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS=90
RESUMABLE_UPLOADS_ENABLED=False
PRINT_JOB_EXPIRY_MINUTES=60
SECURE_SSL_REDIRECT=False
SESSION_COOKIE_SECURE=False
CSRF_COOKIE_SECURE=False
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
EMAIL_HOST=
EMAIL_PORT=
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
EMAIL_USE_TLS=True
DEFAULT_FROM_EMAIL=noreply@printezy.local
```

An empty `DATABASE_URL` uses `db.sqlite3`, and the default `FileSystemStorage` stores private documents under the local `media/` directory. The console email backend requires no SMTP account and keeps registration and password-reset development flows local.

### Production environment

Create a PostgreSQL database, copy its connection URL, and set `DATABASE_URL=<postgres-url>`. No provider-specific database integration is used. Create the production secret without committing it:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Use this conceptual production shape, replacing every angle-bracket placeholder in the hosting provider's environment settings:

```dotenv
DJANGO_SECRET_KEY=<strong-secret>
DJANGO_DEBUG=False
DATABASE_URL=<postgres-url>
ALLOWED_HOSTS=<production-host>
CSRF_TRUSTED_ORIGINS=https://<production-host>
FILE_STORAGE_BACKEND=storages.backends.s3.S3Storage
AWS_ACCESS_KEY_ID=<storage-access-key>
AWS_SECRET_ACCESS_KEY=<storage-secret-key>
AWS_STORAGE_BUCKET_NAME=<private-bucket>
AWS_S3_ENDPOINT_URL=<s3-endpoint>
AWS_S3_REGION_NAME=auto
AWS_S3_ADDRESSING_STYLE=path
MAX_UPLOAD_SIZE_MB=200
MAX_UPLOAD_FILES=10
PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS=90
RESUMABLE_UPLOADS_ENABLED=True
PRINT_JOB_EXPIRY_MINUTES=60
DIRECT_OBJECT_DELIVERY_ENABLED=True
DOCUMENT_URL_TTL_SECONDS=300
# Set True only when FileSystemStorage is behind deploy/nginx/printezy.conf.
PROTECTED_MEDIA_ACCEL_REDIRECT=False
SECURE_SSL_REDIRECT=True
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=<smtp-host>
EMAIL_PORT=587
EMAIL_HOST_USER=<smtp-user>
EMAIL_HOST_PASSWORD=<smtp-password>
EMAIL_USE_TLS=True
DEFAULT_FROM_EMAIL=<production-email>
```

The S3 backend is configured with no public ACL, authenticated query strings, and no file overwrites. Keep the bucket private; do not create anonymous access or a public `MEDIA_URL`. S3 settings are validated only when the S3 backend is selected, so local development needs no cloud credentials. With `DJANGO_DEBUG=False`, startup fails clearly if the Django secret is missing or still a known placeholder. Invalid boolean and integer settings also fail clearly.

Production password reset and operational emails require working SMTP values. Email verification is intentionally deferred; it has not been re-enabled by deployment preparation. Create the production superuser after deployment through the host's secure shell or management-command facility:

```bash
python manage.py createsuperuser
```

If the hosting tier has no interactive shell, the build runs the private `bootstrap_superuser` management command after migrations. It does nothing unless explicitly enabled. For the first deployment only, set these environment variables in the hosting provider—not in source code:

```dotenv
CREATE_SUPERUSER=True
DJANGO_SUPERUSER_USERNAME=<production-admin-username>
DJANGO_SUPERUSER_EMAIL=<production-admin-email>
DJANGO_SUPERUSER_PASSWORD=<strong-production-password>
```

After the first successful deployment, remove `DJANGO_SUPERUSER_PASSWORD` and set `CREATE_SUPERUSER=False` (or remove it). Later builds remain safe: when disabled the command does nothing, and when the requested superuser already exists it exits successfully without changing the password. No web bootstrap route exists.

The EC2 deploy script installs and starts `printezy-cleanup.timer`. To run cleanup on local development or another host, schedule:

```bash
python manage.py cleanup_expired_print_jobs
```

The command is safe to run repeatedly and is the authoritative cleanup process for expired documents and preview artifacts. On EC2, inspect the schedule with `systemctl list-timers printezy-cleanup.timer` and command output with `journalctl -u printezy-cleanup.service`.

### External services still to create

After the code is pushed, the developer must create: a Render-compatible Django web service, a PostgreSQL database, a private Cloudflare R2 (or another S3-compatible) bucket and least-privilege credentials, and an SMTP account if production email is required. Then supply the environment variables above. This repository contains no real cloud account IDs, credentials, database URLs, or production secrets.

Free showcase tiers may sleep and have cold starts, retention or expiry policies, resource limits, and request/storage quotas. Review the selected providers' current terms before relying on the deployment for production traffic.

## AWS production launch notes

Keep Cloudflare SSL/TLS mode at **Full (strict)** and retain the working origin certificate. Gunicorn must bind only to `127.0.0.1:8000`; do not add port 8000 to the EC2 Security Group. Public inbound traffic should be limited to HTTP 80 and HTTPS 443. Restrict SSH 22 to the administrator's trusted IP or range once access is stable.

If the instance still has an ephemeral public IPv4 address, associate an Elastic IP and then point the Cloudflare A record to it. This infrastructure change is intentionally not performed by Django.

The preferred host is `printeze.in`. Add this separate Nginx server block so `www` redirects permanently while preserving the complete path and query string:

```nginx
server {
    listen 80;
    listen 443 ssl;
    server_name www.printeze.in;

    # Reuse the existing Full (strict) origin-certificate directives here.
    return 301 https://printeze.in$request_uri;
}
```

The primary HTTPS server block should proxy to `http://127.0.0.1:8000`, pass `Host $host` and `X-Forwarded-Proto $scheme`, and must not expose a public `/media/` location. Nginx must be tested with `sudo nginx -t` before restart. HSTS remains environment-configurable and defaults to disabled; enable it only after HTTPS and subdomain behavior are confirmed.

Deployments to the existing AWS server are handled by
`.github/workflows/deploy.yml`. Pull requests and pushes to `main` or `prod`
run the Django and browser-side tests. Only a successful push to `prod` uses
`appleboy/ssh-action` to fetch that exact commit on EC2, apply migrations,
collect static assets, restart `printezy.service`, and check the private
`/health/` endpoint. The server checkout must have read-only SSH access to the
private GitHub repository.

Create a protected GitHub environment named `production` and add these
environment secrets:

- `EC2_HOST`: the instance hostname or Elastic IP.
- `EC2_USER`: normally `ec2-user` on Amazon Linux.
- `EC2_SSH_PRIVATE_KEY`: a dedicated private deploy key whose public key is in
  the deploy user's `~/.ssh/authorized_keys`.

The EC2 host fingerprint is pinned in the workflow through Appleboy's
`fingerprint` input, so a separate `EC2_KNOWN_HOSTS` secret is not required.

The deployment preserves `.env`, `.venv`, `media/`, `staticfiles/`, and the
geocoding cache on EC2. The deploy user needs passwordless `sudo` access to
install the cleanup systemd units, reload systemd, enable/check the cleanup
timer, run `nginx -t`, and restart/check the `printezy` systemd service. The
workflow serializes production deployments so two releases cannot overlap;
the server script also takes a host-side lock. Deployment stops if the server
checkout is dirty or the requested release is not a fast-forward.

Local uploads and other media are ignored by Git and are excluded from the
application code sync. To copy the local `media/` directory to EC2 from
Windows, run this from the repository root after adding the files:

```powershell
.\scripts\upload-media.ps1
```

The script uses the SSH key at `C:\Users\HP\.ssh\jansi` and defaults to
`ec2-user@3.25.27.130`, uploading into `/printeze-shop/media/`. It merges files
without deleting existing remote media. If the app is deployed at the path used
by this repository's deployment workflow instead, pass
`-RemoteAppDir /home/ec2-user/printez`.

For an emergency manual deployment, first upload the reviewed source to a
staging directory on the host, then run:

```bash
APP_DIR=/home/ec2-user/printez \
  bash /path/to/staged-release/scripts/deploy.sh /path/to/staged-release
```

Do not overwrite the production `.env`. Production still needs owner-supplied SMTP credentials, `SUPPORT_EMAIL`, governing-law/legal-review content, Cloudflare DNS verification, Search Console verification, and the infrastructure actions above. An empty `DATABASE_URL` means SQLite; migrating a production SQLite database to PostgreSQL is a separate backup-and-restore project.

## Intentionally retained legacy technical identifiers

The internal Django package remains `printezy` (`printezy.settings`, `printezy.wsgi`, and `printezy.asgi`) to avoid breaking imports and service configuration. Historical migration state and the `printezy_actions` related name are also retained. Internal cache keys, local test prefixes, sample database names, the existing `printezy` systemd unit, and the legacy QR download filename remain compatible technical identifiers; customer-facing branding is **Printeze**.

## Shop settings improvements (issue #21)

Operating hours include a **Copy to all** button on each day. It copies that
day's closed/open state and opening/closing times to the other days; changes
take effect when **Save changes** is pressed. Desktop settings navigation and
navigation stays visible while scrolling the page. All settings sections appear
in one continuous page without internal scroll panes. The header's save button
applies every section, and successful saves show a dismissible toast.

New primary, alternate, registration, and account contact entries require
exactly ten ASCII digits, without spaces or a country code. Alternate contact
is optional and must differ from the primary shop contact. Existing Indian
contacts are shown as ten local digits when editing. Registered mobile login
identifiers retain their existing canonical storage and accepted login formats.
Legacy contacts that cannot be displayed as ten local digits must be corrected
when editing the settings; existing records are not silently rewritten.

Pricing tiers can be default rates for all prints or rates for a specific
BW/Colour and A4/A3 combination. Select both dimensions for a specific schedule.
Every schedule starts at one chargeable page and can contain up to twenty
quantity tiers. A specific schedule replaces the entire default schedule for
that combination; its tiers are never mixed with default volume discounts.
Without a matching specific schedule, default rates apply. Without either,
the price remains unknown. Saved job quotes are preserved, while explicit
quantity/page corrections use the job's print mode and paper size.

Migration `printing/0017` adds the pricing dimensions with empty defaults, so
all existing tiers continue to apply to all print combinations. Deploy with
`python manage.py migrate` and `python manage.py collectstatic --noinput` before
restarting the application.

## Actual print quantities and completed accounting

`PrintJob.copies` remains the customer's original requested quantity. `actual_copies`
records what the operator printed, defaults to the request, and is backfilled by
`printing/0014`. The existing `document_page_count`, `billable_pages`,
`rate_per_page`, and `estimated_price` fields retain document pages, physical
printed pages, applied rate, and the completed charge. No separate dashboard
counters or pricing engine are introduced.

All current completion buttons show a server-rendered quantity/charge review
before completion. Quantity changes use the existing shop pricing tiers and
respect selected page ranges and manual chargeable-page corrections. For all
pages, printed volume is document pages multiplied by actual copies; for a
selection it is selected pages multiplied by actual copies. Duplex does not
halve this printed-page count. Existing quotes are retained when quantity is
unchanged. Changed quantities use the shop's configured tiers at correction time.

Completed jobs expose **Adjust Print Details** for 24 hours from `printed_at`.
The action supports actual copies and optional correction of pages printed per
copy, replacing unrestricted post-completion price edits. It records the old/new
copies, old/new pages and amount, reason, actor, and time in the existing
`AuditLog`. The customer request and completion timestamp remain unchanged.
Signed reviews expire after 15 minutes and must be reviewed again if job details
or the calculated charge change. Completion/correction locks the persisted job;
repeated completion cannot add another completed event or change its date.
Legacy clients omitting actual copies continue to complete using the stored
requested/default quantity.

Dashboard and report totals are database aggregates scoped to the current shop.
Copies, pages, documents and earnings include completed jobs only. Report date,
range, month and year filters use completion dates for completed jobs; other
statuses retain their received date. Historical completed jobs lacking a
completion timestamp retain their received date in reports. Missing historical
page counts/prices are labelled unknown and excluded from their respective
sums; the application never invents a charge or reopens deleted uploads.
PDF and the existing Excel-compatible CSV exports include retained filenames,
requested/actual copies, document/printed pages, settings, and amounts.

Apply `python manage.py migrate` and `python manage.py collectstatic --noinput`
as part of the normal deployment. The migration adds one nullable quantity field,
its positive-value constraint, a completion lookup index, and a copy backfill.
The existing document deletion lifecycle, database backend, and technology stack
are preserved.

### Concurrent uploads and document cleanup

Browser-to-object-storage multipart transfers remain independent of document
processing. Only DOC/DOCX/PPT/PPTX files enter LibreOffice. PDF inspection and
rendering share a nonblocking host-wide processing limit; the conservative
one-slot default suits the current 1 GB instance. Busy requests return HTTP 503
with `Retry-After: 5`, leaving resumable objects available for retry.

`PRINT_PROCESSING_ROOT` defaults to `tmp/processing` inside the application
checkout and must live on a private, writable **disk** filesystem. Django upload
bodies and bounded object-storage download buffers spill there. Inspection uses
local paths; converted outputs use anonymous disk files and are closed after
storage saves. No persistent local document cache is retained. An active job can
fetch its source from object storage again when needed; cached page previews and
known page counts avoid redundant source reads. Terminal or expired jobs are
checked under a database row lock before any preview retrieval, so stale model
instances cannot recreate deleted previews.

Configure `MAX_DOCUMENT_PROCESSING_CONCURRENCY`,
`MAX_OFFICE_CONVERSION_CONCURRENCY`, `MIN_PROCESSING_FREE_MEMORY_MB`, and
`MIN_PROCESSING_FREE_DISK_MB` for a larger host. Limits are shared only across
processes on the same host and processing directory. Converters run in their
own process groups, killed on timeout. PDF page/raster and image pixel budgets
reject oversized work before allocating raster buffers. MuPDF's native cache is
released at the end of processing.

The cleanup timer runs every minute. `cleanup_expired_print_jobs` deletes expired
job documents/previews, retries cancelled or failed cleanup, aborts expired
multipart sessions, retries removal of converted Office originals, and removes
abandoned local workspaces/upload files after
`PROCESSING_WORKSPACE_TTL_SECONDS`. File leases protect live work even if it is
old. Completion records print accounting only after deletion succeeds;
cancellation revokes access even if deletion must be retried. Storage outages
can delay physical deletion, but revoked jobs are never fetched by the app.

For a local test run, explicitly select local storage and a disposable database
so `.env` production credentials are never used:

```sh
FILE_STORAGE_BACKEND=django.core.files.storage.FileSystemStorage \
RESUMABLE_UPLOADS_ENABLED=False DIRECT_OBJECT_DELIVERY_ENABLED=False \
DATABASE_URL=sqlite:///:memory: .venv/bin/python manage.py test --noinput
```

A separate deadline supervisor retains conversion and workspace leases even if
a web worker is killed abruptly. Its deadline terminates the entire Office
process group before the slots become available again. Allocation checks also
reserve headroom for the actual pixel-buffer size, and upload handlers enforce
disk admission before writing chunks.

Storage writes are journaled before uploading under the private processing
root's `deletions` directory. Failed deletion attempts become eligible for the
next cleaner run; abandoned write intents become eligible after the workspace
TTL. The cleaner checks current database ownership before deleting a key, so a
crash after commit cannot cause removal of an active job. Journal metadata is
retained until deletion is confirmed; it contains storage keys, never document
contents. Deployments preserve the processing directory.

### Production logging and Grafana

Printeze emits JSON to stdout/stderr, retained by systemd-journald and forwarded
by Grafana Alloy. Each request returns `X-Request-ID`; app logs use the same UUID
for upload, conversion, preview, printing, authentication and error events.
Routes use view names rather than URLs. Query strings, bodies, cookies, IPs,
customer names, OTPs, payment addresses, storage keys and document filenames are
not logging fields. Exceptions include their type and stack locations without
exception values, SQL parameters, source lines or local variables.

`LOG_ENVIRONMENT` defaults to `production` when Django debug is disabled. Keep
DEBUG disabled in production. Successful `/health/` checks are quiet. Request
timing measures the response headers; Nginx logs include the transfer duration.
Streaming failures retain the request ID. Expected 4xx exceptions are warnings;
unexpected exceptions and failed cleanup summaries are errors.

The EC2 deployment runs `scripts/setup_logging.sh` before restarting the web
service. It reuses the existing `loki.write "grafana_cloud_loki"` credentials in
`/etc/alloy/config.alloy` and preserves host metrics. It creates dedicated
`job="printeze"` streams for the application, cleanup timer and privacy-safe
Nginx access logs. Request/job IDs stay in JSON and are not stream labels.
The generic system journal stream excludes these services to prevent duplicate
ingestion. The setup is repeatable and validates Alloy before replacing its
configuration; credential-bearing backups and validation diagnostics remain
private on the server. Ingestion tokens must have only the needed permissions
and must never be committed to this repository.

Local journal retention is bounded to 128 MB on disk, 32 MB in RAM and seven
days. Alloy has a 288 MB memory ceiling, a 224 MB soft limit, a 128 MiB Go memory
limit and a 25% CPU quota. Limits protect the app but sustained overload can
still cause delayed or dropped logs; monitor the collector's retry/drop metrics.
Grafana Cloud retention and ingestion limits are configured separately.

To inspect without dumping authentication configuration:

```bash
sudo systemctl is-active printezy nginx alloy printezy-cleanup.timer
sudo journalctl -u printezy.service -n 20 --no-pager
sudo journalctl -u printezy-cleanup.service -n 20 --no-pager
sudo journalctl -t printeze_nginx -n 20 --no-pager
curl -fsS http://127.0.0.1:12345/-/ready
```

Import `deploy/grafana/printeze-dashboard.json` into Grafana and choose the stack's
Loki datasource. The dashboard shows request rates/5xx/p95, conversion failures,
resource-pressure rejections, cleanup summaries, authentication failures and
correlated request/job logs. Paste a UUID into its investigation textbox; `.*`
shows all records. Useful Explore queries:

The production dashboard is [Printeze operations](https://ivorycushion1229.grafana.net/d/printeze-operations/printeze-operations).
Nginx's local syslog destination uses `nohostname` so journald parses
`SYSLOG_IDENTIFIER=printeze_nginx` correctly for the dedicated Alloy reader.

```logql
{job="printeze", environment="production"} | json | level="ERROR"
{job="printeze"} | json | event="cleanup.summary"
{job="printeze"} | json | request_id="PASTE-REQUEST-UUID"
{job="printeze"} | json | event="processing.rejected"
```

Configure alerts in the Grafana stack for sustained 5xx responses, cleanup
failures (`deletion_failed`, `upload_failed`, `orphan_failed`), missing cleanup
summaries for more than five minutes, low available RAM/disk and collector log
drops. Contact points and dashboard publication require access to the Grafana
stack; local configuration alone does not create cloud alerts or notifications.

## Platform analytics

Superusers can open `/platform/analytics/` for public/customer page views and confirmed anonymous-browser counts, popular pages, per-shop submission batches/files/pages/copies, and upload/preparation/conversion/turnaround timings. Shopkeeper workspace traffic has its own audience filter; administrator visits, polling, assets and known bots are excluded. Browser identifiers use a 90-day Secure/HttpOnly first-party cookie on HTTPS; only an HMAC digest is stored. Confirmation is CSRF-protected and cookie-bound. No IPs, raw URLs, names, filenames or document contents are collected. Update the published privacy policy with this collection before enabling it.

Apply migrations before setting `ANALYTICS_ENABLED=True`; default is disabled. PostgreSQL detail tables are partitioned by local calendar date. `ANALYTICS_BUDGET_BYTES=500000000` budgets analytics relations including indexes/child partitions, separately from existing application tables. Collection is serialized through a nonblocking database advisory lock. Detailed records last up to 90 days, daily summaries 13 calendar months. Pressure pruning starts at 400 MB, collection warns at 350 MB and stops at 450 MB, leaving allocation headroom. Actual coverage and pauses appear on the page. Unique-browser counts and preparation percentiles are unavailable for incomplete/expired intervals; daily unique counts are never summed. Daily summary totals/averages survive partition pruning. Database backups/WAL and Grafana storage are outside this relation-size budget.

`python manage.py maintain_analytics` reconciles storage and retention; EC2 deployment installs `printezy-analytics.timer` hourly. Confirm it with `systemctl is-active printezy-analytics.timer`. Pressure also triggers pruning at collection admission, so hourly intervals do not permit unchecked detail growth. Analytics storage failures never roll back print jobs. To disable collection, set `ANALYTICS_ENABLED=False` and restart the application; the page retains existing reports.

Shop usage uses existing metadata and requires no backfill copies. Submitted batches count distinct upload batches (legacy jobs with no batch count individually). Completed usage and turnaround use completion dates. Upload modes are reliably known only for newly measured attempts, so the mode filter applies to timings, not historical usage. Browser upload timing is optional/client-reported and includes retries/offline pauses; missing samples are not zero. Per-file preparation includes conversion, so overlapping stage totals are not additive. Turnaround includes queue/operator time and does not measure physical printer execution.

`deploy/grafana/printeze-dashboard.json` includes analytics preparation/upload/conversion panels grouped by shop and mode. Import/update this dashboard through Grafana's authenticated UI using the existing Loki data source. Analytics identifiers are JSON fields, not stream labels. The platform page reads PostgreSQL and does not require Grafana query credentials. Ingestion tokens must stay in the server's existing private Alloy configuration; rotate any exposed token through Grafana Cloud before deployment. No ingestion secrets belong in Django/browser settings.

Verification: `python manage.py check`, `python manage.py makemigrations --check --dry-run`, `python manage.py test`, and `node --test core/*.test.cjs business/*.test.cjs printing/*.test.cjs analytics/*.test.cjs`. Run `python manage.py test analytics.tests` with a disposable PostgreSQL `DATABASE_URL` to exercise physical partition reclamation and cross-worker admission. CI runs both SQLite and PostgreSQL checks.
