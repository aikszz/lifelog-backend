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

## Deployment

Apply migrations during deployment with `python manage.py migrate`. Configure
`SECRET_KEY` (unique, at least 32 characters), `DATABASE_URL`, allowed hosts, and SMTP environment variables
through the hosting provider's secret/environment settings. The Render
blueprint declares the required mail environment variables but intentionally
does not contain credentials. Set these before allowing user registration or
password resets.

Profile photos and Life Item uploads use local media storage by default. Use a
persistent/object storage backend before relying on uploads in deployments
with ephemeral disks.

## Existing clients/accounts

Successful resource routes remain in place. Existing JWTs without a device
session are no longer accepted and require a fresh sign-in. Previously
registered accounts must verify their email once; `/api/auth/email/verification/resend/`
allows them to request that verification without being logged in. Email changes
now require verification through the dedicated change-email flow instead of
PATCHing `/api/auth/me/`.
