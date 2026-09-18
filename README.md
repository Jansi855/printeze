# Printezy

Printezy is a privacy-focused QR-based print request system. A customer opens a shop-specific link on their phone, uploads a document, chooses print settings, and receives a four-digit request code. Authorised shop staff can preview and print the document in the browser, then complete the request so the uploaded file is deleted.

## MVP features

- Mobile-first, account-free customer uploads
- PDF, JPG, JPEG, PNG, DOC, and DOCX validation (PDF/images receive browser preview support)
- Shop-specific QR codes and upload links
- Four-digit customer code plus internal UUID
- Shop-scoped staff accounts and protected dashboard
- Search, status filters, ordering, statistics, and 7-second queue polling
- Private, five-minute signed preview links served inline with no-store headers
- Browser-native printing; no silent printer integration or deliberate download
- Immediate file deletion on completion or cancellation
- Idempotent expiry cleanup command
- Django Admin for shops, staff profiles, and job metadata
- Responsive public, upload, and staff interfaces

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

Visit `http://127.0.0.1:8000/admin/`, create a `Shop`, create a staff user with `is_staff` enabled, and add a `StaffProfile` assigning that user to the shop. The customer upload URL is `/s/<shop-slug>/`.

## Environment variables

Copy `.env.example` to `.env`. Important settings include:

- `DJANGO_SECRET_KEY`: required secret in production.
- `DJANGO_DEBUG`: set to `False` in production.
- `DATABASE_URL`: PostgreSQL URL in production; blank uses SQLite.
- `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`: comma-separated deployment hosts/origins.
- `FILE_STORAGE_BACKEND`: Django storage backend import path. Local filesystem is the default.
- `MAX_UPLOAD_SIZE_MB`: defaults to 20.
- `PRINT_JOB_EXPIRY_MINUTES`: defaults to 60.
- `SIGNED_PREVIEW_MAX_AGE_SECONDS`: defaults to 300.
- Secure-cookie and HTTPS redirect flags should be enabled behind production HTTPS.

Do not commit `.env` or real credentials.

## File storage and privacy

The database stores metadata, not file blobs. Uploads use random UUID paths such as `printjobs/<uuid>/document.pdf`; the original filename is retained only for display. Files are never exposed through a public media route. Authenticated, shop-authorised staff receive a short-lived signed preview URL.

The default local filesystem backend is for development. Production can switch to a private S3-compatible object storage backend through Django's storage API without changing print-job business logic. Configure that backend in `FILE_STORAGE_BACKEND` and provide its documented credentials as environment variables.

Completing or cancelling a request first attempts storage deletion. The status changes only after deletion succeeds. Browser/OS caches and print spooling are outside Printezy's control, but the application does not deliberately save files to the operator's Downloads folder.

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

Coverage includes valid PDF/image uploads, size/type rejection, inactive shops, staff authentication and shop isolation, completion/cancellation deletion, expiry cleanup, and already-missing files.

## Deployment overview

The app is compatible with a standard Django host such as Render or Railway:

1. Provision PostgreSQL and private object storage.
2. Set production environment variables, HTTPS redirect, secure cookies, allowed hosts, and trusted origins.
3. Run `python manage.py migrate` and `python manage.py collectstatic --noinput`.
4. Start with `gunicorn printezy.wsgi:application`.
5. Schedule `cleanup_expired_print_jobs`.

Before production use, configure the chosen storage backend for private objects and least-privilege credentials. Never expose `MEDIA_ROOT` as a public web directory.
