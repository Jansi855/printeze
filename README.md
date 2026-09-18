# Printezy

Printezy is a privacy-focused QR-based print request system. A customer opens a shop-specific link on their phone, uploads a document, chooses print settings, and receives a four-digit request code. Authorised shopkeepers can preview and print the document in the browser, then complete the request so the uploaded file is deleted.

## Platform features

- Mobile-first, account-free customer uploads
- PDF, JPG, JPEG, PNG, DOC, and DOCX validation (PDF/images receive browser preview support)
- Shop-specific QR codes and upload links
- Four-digit customer code plus internal UUID
- One shopkeeper account per store and protected dashboard
- Search, status filters, ordering, statistics, and 7-second queue polling
- Server-rendered, watermarked PDF/image preview pages behind shopkeeper authorization
- Print-only rendered document pages with application controls excluded from print output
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
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

   macOS/Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. Install dependencies and create local configuration.

   ```bash
   pip install -r requirements.txt
   cp .env.example .env
   ```

   On Windows, use `Copy-Item .env.example .env` instead of `cp`.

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
- `MAX_UPLOAD_SIZE_MB`: defaults to 20.
- `PRINT_JOB_EXPIRY_MINUTES`: defaults to 60.
- `DEFAULT_FROM_EMAIL`: sender used by approval, invitation, and password-reset messages.
- `EMAIL_BACKEND`: defaults to Django's console backend for local development.
- `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, and `EMAIL_USE_TLS`: production SMTP configuration.
- Secure-cookie and HTTPS redirect flags should be enabled behind production HTTPS.

Do not commit `.env` or real credentials.

## Secure preview architecture

Printezy never sends the original PDF to the browser's native PDF viewer. For an active, authorised request, PyMuPDF renders each PDF page on the server. The controlled preview interface receives temporary PNG pages with a subtle request watermark. Image uploads are decoded and re-rendered through Pillow before preview.

Preview page routes repeat all authorization checks on every request: an authenticated active shopkeeper, shop access to the PrintJob, an active non-expired job, and an existing source file. The rendered page URL becomes unusable as soon as the job completes, is cancelled, expires, or loses its source document. Responses use private `no-store`/`no-cache` headers, `nosniff`, and a restrictive content security policy. There is no public media route, original-file route, or document download endpoint.

Temporary watermarked preview artifacts use private storage keys under `printpreviews/<job-uuid>/`. They are regenerated when needed and removed when a request is completed, cancelled, or expired.

## Printing workflow

The job detail page prominently shows copies, colour mode, paper, sides, page range, and orientation. The shopkeeper then opens the print-only route. PDFs are rendered into one clean image per source page; image jobs use a dedicated aspect-ratio-preserving print layout. Print CSS removes Printezy navigation, instructions, buttons, and other application UI from physical output.

The application does not claim to force operating-system or printer-driver settings. Shopkeepers must match the customer's preferences in the system print dialog. Opening Preview or Print does not change the job to completed and does not delete any data. After verifying the physical output, the shopkeeper explicitly confirms **Mark as completed**.

## File storage and privacy

The database stores metadata, not file blobs. Uploads use random UUID paths such as `printjobs/<uuid>/document.pdf`; the original filename is retained only for display. Files are never exposed through a public media route. Authenticated, shop-authorised shopkeepers receive short-lived URLs only for rendered preview or print pages, never the original object.

The default local filesystem backend is for development. Production can switch to a private S3-compatible object storage backend through Django's storage API without changing print-job business logic. Configure that backend in `FILE_STORAGE_BACKEND` and provide its documented credentials as environment variables.

Completing, cancelling, or expiring a request first removes generated preview artifacts and then the original. The job reaches its terminal status only after deletion succeeds. Printezy removes intentional download paths and minimizes persistent document exposure during the printing workflow.

Browser security has real limits: screenshots, developer tools, browser internals, operating-system caches, print spool files, screen recording, virtual printers, and determined reproduction of visible information cannot be prevented by a normal web application. Printezy does not claim otherwise and does not rely on disabling right-click or keyboard shortcuts as a security boundary.

## Supported formats

- PDF: server-rendered preview and multi-page print output
- JPG, JPEG, PNG: protected preview and aspect-ratio-preserving print output
- DOC and DOCX: accepted for queueing, but the secure browser preview/print path asks the customer for a PDF because reliable Office conversion is outside the MVP

## Expiry cleanup

Run this command regularly (for example, every five minutes using the host scheduler):

```bash
python manage.py cleanup_expired_print_jobs
```

It safely deletes files for overdue pending, printing, or failed jobs and marks them expired. It is safe to run repeatedly and tolerates files that are already missing.

## Tests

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

The app is compatible with a standard Django host such as Render or Railway:

1. Provision PostgreSQL and private object storage.
2. Set production environment variables, HTTPS redirect, secure cookies, allowed hosts, and trusted origins.
3. Run `python manage.py migrate` and `python manage.py collectstatic --noinput`.
4. Start with `gunicorn printezy.wsgi:application`.
5. Schedule `cleanup_expired_print_jobs`.

Before production use, configure the chosen storage backend for private objects and least-privilege credentials. Never expose `MEDIA_ROOT` as a public web directory.
