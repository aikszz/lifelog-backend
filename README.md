# LifeLog Backend

Django REST Framework API for the LifeLog Flutter app. It stores Life Items,
Tasks, Reminders, Subscriptions, and Calendar Events; provides account and
settings APIs; and offers server-side AI capture/voice parsing.

## Local development

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py runserver
```

The example `.env` configures Django's console email backend; verification and
reset codes appear in the development server output. For SMTP, set
`EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`,
`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`,
`EMAIL_USE_TLS`, `EMAIL_USE_SSL`, and `DEFAULT_FROM_EMAIL` in the environment.
Use TLS or SSL according to the provider; do not enable both. Never commit
SMTP credentials. Delivery errors are surfaced rather than silently ignored.

No `DATABASE_URL` uses local SQLite. Set it to a PostgreSQL connection URL for
PostgreSQL. `GEMINI_API_KEY` is optional for AI endpoints and must only be
configured server-side.

## API contract

See [API_CONTRACT.md](./API_CONTRACT.md) for the Flutter-facing endpoint
table, exact request/response shapes, authentication requirements, supported
settings values, error codes, export format, and compatibility notes.

All data and settings APIs require a Bearer access token. Registration and
password reset are public. Codes are emailed by Django's configured email
backend; email verification is mandatory before login. Device sessions are
revocable and expire after 30 days of inactivity, with activity extending the
expiry. Email-code two-factor authentication is available; TOTP is not
implemented.

Reminders are stored and can be listed for client-side notification
synchronization. The backend does not schedule or send device push
notifications.

## Deployment and database migrations

Configure `SECRET_KEY` (unique, at least 32 characters), `DATABASE_URL`,
allowed hosts, and SMTP environment variables through the hosting provider's
secret/environment settings. The Render blueprint intentionally has no
automatic database migration command. The service owner must back up and
apply migrations manually; never run the commands below against production
until its backup and duplicate-email preflight have been reviewed.

For Gmail SMTP, use a Google App Password (not the Google account password)
and configure `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, and
`DEFAULT_FROM_EMAIL` as private Render environment variables. Local
development may use `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend`
so codes are printed to the runserver console. In all environments, email is
sent synchronously in the API request, so registration/login/reset returns an
explicit delivery error when SMTP fails. No background worker is configured.

Migration `0005` and `0006` only add fields/tables and backfill account
metadata. They are intended for SQLite and PostgreSQL. The backfill leaves
case-insensitive duplicate email values unchanged; do not add the deferred
unique index until those accounts are reviewed. Test and compare table counts
on a copy before applying to the real database.

### Safe local SQLite copy check (PowerShell)

Run from the repository root after stopping the local development server.
These commands create a separate copy and point Django at that copy for
read-only duplicate checking, table counts, and migrations; they do not use
the live `db.sqlite3` for migrations:

```powershell
$source = (Resolve-Path .\db.sqlite3).Path
$copy = Join-Path $PWD "db-auth-migration-test.sqlite3"
Copy-Item $source $copy -Force
$env:DATABASE_URL = ""
$env:LIFELOG_SQLITE_PATH = $copy
python manage.py check_auth_email_duplicates
python manage.py shell -c "from django.db import connection; c=connection.cursor(); print({t: c.execute('SELECT COUNT(*) FROM ' + connection.ops.quote_name(t)).fetchone()[0] for t in connection.introspection.table_names()})"
python manage.py migrate --plan
python manage.py migrate
python manage.py shell -c "from django.db import connection; c=connection.cursor(); print({t: c.execute('SELECT COUNT(*) FROM ' + connection.ops.quote_name(t)).fetchone()[0] for t in connection.introspection.table_names()})"
Remove-Item Env:\LIFELOG_SQLITE_PATH
Remove-Item Env:\DATABASE_URL
```

Keep the `db-auth-migration-test.sqlite3` copy until its before/after counts
and migration output have been reviewed; remove it manually when no longer
needed. If `db.sqlite3` is absent, do not run this example unchanged.

### Render manual procedure

1. In Render's PostgreSQL dashboard, create/download a restorable backup
   before changing the database. For a CLI backup, install PostgreSQL client
   tools, set `DATABASE_URL` from a secure prompt without echoing it, then run:

   ```powershell
   $env:DATABASE_URL = [System.Net.NetworkCredential]::new("", (Read-Host -AsSecureString "Render External Database URL")).Password
   pg_dump --format=custom --no-owner --no-acl --file=lifelog-pre-auth.dump "$env:DATABASE_URL"
   ```

   Keep the dump in a secure location and verify that `pg_dump` exits
   successfully and the resulting file is non-empty. The Render dashboard's
   backup facility is preferred when an external connection is unavailable.
2. On a staging/copy database, run the duplicate preflight before migration.
   With this repository's environment/dependencies and the intended database
   URL available only in the process environment:

   ```powershell
   python manage.py check_auth_email_duplicates
   ```

   If it reports duplicates, stop and resolve them with the account owner; do
   not merge or delete them automatically. Local SQLite already has duplicate
   normalized emails for account IDs 1 and 3, which are preserved by the
   migration. Check the production database separately.
3. After confirming the backup and clean preflight on the actual target, run:

   ```powershell
   python manage.py migrate --plan
   ```

   Review the plan, then apply only after explicit operator approval:

   ```powershell
   python manage.py migrate
   python manage.py showmigrations api
   ```

   Do not put migrations in Render build/start commands. Clear the
   `DATABASE_URL` environment variable after the command completes.

Profile photos and Life Item uploads use local media storage by default. Use a
persistent/object storage backend before relying on uploads in deployments
with ephemeral disks.

## Existing clients/accounts

Successful resource routes remain in place. Existing JWTs without a device
session are no longer accepted and require a fresh sign-in. The additive account migration marks existing users active and email-verified,
and backfills last activity at migration time so existing users are not forced
through an inactivity challenge immediately. New registrations must verify
their email. Email changes require verification through the dedicated
change-email flow instead of PATCHing `/api/auth/me/`.
