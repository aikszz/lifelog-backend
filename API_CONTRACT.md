# LifeLog API contract

Base URL: `https://<host>/api/`. JSON uses UTF-8. Date-times are ISO 8601 (UTC
when returned); date-only values use `YYYY-MM-DD`. Authenticated requests use
`Authorization: Bearer <access>`. Send and securely persist the newest refresh
token returned by `/auth/refresh/`.

## Authentication and account security

| Method | Route | Request example | Response example | Authentication |
|---|---|---|---|---|
| POST | `/auth/register/` | `{"name":"Alex","email":"alex@example.com","password":"...","confirm_password":"...","device_id":"pixel-8","device_name":"Pixel 8","client_type":"mobile"}` | `201 {"id":7,"email":"alex@example.com","email_verified":false,"verification_required":true,"challenge_id":"<uuid>","client_type":"mobile"}` | Public |
| POST | `/auth/email/verify/` | `{"challenge_id":"<uuid>","code":"123456"}` for registration, or `{"email":"alex@example.com","code":"123456"}` after email-based resend | `200 {"access":"<jwt>","refresh":"<opaque-random-token>"}` | Public; code required |
| POST | `/auth/email/verification/resend/` | `{"email":"alex@example.com"}` | `{"message":"If the account needs verification, a code has been sent."}` | Public; response does not reveal account existence |
| POST | `/auth/code/resend/` | `{"challenge_id":"<uuid>"}` | `202 {"challenge_id":"<uuid>","expires_in_seconds":600}` | Public; UUID from a previously issued challenge |
| POST | `/auth/login/` | `{"email":"alex@example.com","password":"...","device_id":"pixel-8","device_name":"Pixel 8","client_type":"mobile"}` (legacy `username` is also accepted) | `200 {"access":"<jwt>","refresh":"<opaque-random-token>"}` or `202 {"verification_required":true,"challenge_id":"<uuid>","purpose":"login","email":"alex@example.com","client_type":"mobile"}` | Public |
| POST | `/auth/login/verify/` | `{"challenge_id":"<uuid>","code":"123456","client_type":"mobile"}` | `200 {"access":"<jwt>","refresh":"<opaque-random-token>"}` | Public; code required |
| POST | `/auth/refresh/` | `{"refresh":"<opaque-random-token>"}` (web may send the HttpOnly cookie) | `{"access":"<jwt>","refresh":"<rotated-opaque-random-token>"}` (web refresh is in the cookie) | Public; refresh token required |
| POST | `/auth/password-reset/` | `{"email":"alex@example.com"}` | `{"message":"If an account with that email exists, a reset code has been sent."}` | Public; response is identical whether the account exists |
| POST | `/auth/password-reset/confirm/` | `{"email":"alex@example.com","code":"123456","new_password":"..."}` | `{"password_reset":true}` | Public; code required |
| POST | `/auth/password/change/` | `{"current_password":"...","new_password":"..."}` | `{"password_changed":true,"sessions_revoked":true}` | Bearer |
| POST | `/auth/email/change/` | `{"new_email":"new@example.com","password":"..."}` | `202 {"challenge_id":"<uuid>","email":"new@example.com","expires_in_seconds":600}` | Bearer |
| POST | `/auth/email/change/confirm/` | `{"challenge_id":"<uuid>","code":"123456"}` | `{"email":"new@example.com","email_verified":true}` | Bearer; code required |
| POST | `/auth/2fa/setup/` | `{}` | `202 {"challenge_id":"<uuid>","expires_in_seconds":600}` | Bearer |
| POST | `/auth/2fa/confirm/` | `{"challenge_id":"<uuid>","code":"123456"}` | `{"two_factor_enabled":true}` | Bearer; code required |
| POST | `/auth/2fa/disable/` | `{"password":"..."}` | `202 {"challenge_id":"<uuid>","expires_in_seconds":600}` | Bearer |
| POST | `/auth/2fa/disable/confirm/` | `{"challenge_id":"<uuid>","code":"123456"}` | `{"two_factor_enabled":false}` | Bearer; code required |

Codes contain six digits, are stored only as password hashes, expire after 10
minutes, and permit at most five attempts. A new code cannot be sent more
often than once per 60 seconds. Resending replaces the previous code and
restarts that code's attempt counter. Email is delivered by Django's configured
email backend; a delivery error is not silently suppressed.
Password-reset resend uses `POST /auth/password-reset/` with the same email;
it intentionally does not return a challenge ID or disclose account state.

Successful password authentication is followed by email verification when
the user's recorded activity is older than 30 days. Confirmed email 2FA also
requires a code at every password login. No TOTP or push-notification
authentication is implemented.

## Profile, settings, sessions, and account data

| Method | Route | Request example | Response example | Authentication |
|---|---|---|---|---|
| GET, PATCH | `/auth/me/` | PATCH JSON `{"first_name":"Alex","bio":"..."}`; or multipart form with `profile_photo=<image>` | `{"id":7,"username":"alex","email":"alex@example.com","email_verified":true,"first_name":"Alex","last_name":"","bio":"...","profile_photo_url":"https://...","two_factor_enabled":false}` | Bearer |
| DELETE | `/auth/profile-photo/` | No body | `204` | Bearer |
| GET, PATCH | `/auth/settings/` | `{"email_notifications":true,"push_notifications":true,"in_app_notifications":true,"task_reminders":true,"daily_summary":false,"weekly_summary":true,"quiet_hours_start":"22:00:00","quiet_hours_end":"07:00:00","language":"en","time_zone":"America/Los_Angeles","date_format":"yyyy-mm-dd","time_format":"12h","week_start_day":0,"default_screen":"dashboard","font_size":"medium","appearance":"system"}` | `{"email_notifications":true,"push_notifications":true,"in_app_notifications":true,"task_reminders":true,"daily_summary":false,"weekly_summary":true,"quiet_hours_start":"22:00:00","quiet_hours_end":"07:00:00","language":"en","time_zone":"America/Los_Angeles","date_format":"yyyy-mm-dd","time_format":"12h","week_start_day":0,"default_screen":"dashboard","font_size":"medium","appearance":"system"}` | Bearer |
| GET | `/auth/sessions/` | No body | `[{"id":"<uuid>","device_id":"pixel-8","device_name":"Pixel 8","created_at":"...","last_activity_at":"...","expires_at":"...","current":true}]` | Bearer |
| DELETE | `/auth/sessions/{session_uuid}/` | No body | `204` | Bearer; only the caller's session can be revoked |
| POST | `/auth/sessions/revoke-all/` | `{}` | `{"revoked_sessions":2}` | Bearer; revokes the current session too |
| GET | `/auth/export/` | No body | Download `lifelog-export.json`; top-level shape: `{"format":"lifelog-json-v1","exported_at":"...","data":{...}}` | Bearer |
| DELETE | `/auth/account/` | `{"password":"..."}` | `204` | Bearer plus password confirmation |
| GET | `/ops/accounts/` | Header `X-Account-Export-Token: <temporary-secret>` | `{"accounts":[{"id":7,"username":"alex","email":"alex@example.com","is_active":true,"is_staff":false,"date_joined":"...","email_verified":true}]}` | Temporary credential header; endpoint returns `503` if the environment secret is unset |

`/auth/me/` accepts `bio` (maximum 500 characters), first and last name, and
an image upload. Email is read-only there and must be changed using the
verification flow above. Settings use IANA time-zone identifiers, week start
values `0` (Monday) through `6` (Sunday), `date_format` values
`yyyy-mm-dd`, `mm/dd/yyyy`, or `dd/mm/yyyy`, `time_format` values `12h` or
`24h`, `default_screen` values `dashboard`, `life_items`, `tasks`, or
`calendar`, `font_size` values `small`, `medium`, or `large`, and
`appearance` values `light`, `dark`, or `system`. Set both quiet-hours values
or neither.

Additional account actions:

| Method | Route | Request | Response | Authentication |
|---|---|---|---|---|
| POST | `/auth/logout/` | `{}` | `{"logged_out":true}` | Authenticated; revokes this device session |
| POST | `/auth/logout-all/` or `/auth/sessions/revoke-all/` | `{}` | `{"revoked_sessions":2}` | Authenticated; revokes all sessions, including current |
| POST | `/auth/account/restore/` | `{"email":"alex@example.com","password":"...","client_type":"mobile"}` | `200` with access and refresh tokens | Public; password required, within 30-day restore window |

Account deletion is initially a reversible soft deletion: it deactivates the
account, revokes its sessions, and starts a 30-day restore window. During that
window the account's records remain stored and the email cannot be reused.
After the window, `purge_expired_deleted_accounts` permanently deletes the
account and its cascading profile, sessions, challenges, Life Items, extracted
fields, tasks, reminders, subscriptions, and calendar events. Other users'
records are not affected. Export includes only the authenticated user's data.

## Dashboard and existing records

| Method | Route | Request example | Response example | Authentication |
|---|---|---|---|---|
| GET | `/dashboard/` | No body | `{"summary":{"life_items":4,"upcoming_life_items":2,"open_tasks":3,"completed_tasks":1,"upcoming_events":2,"upcoming_reminders":1,"active_subscriptions":2},"upcoming":{"life_items":[...],"tasks":{"open":[...],"completed":[...]},"calendar_events":[...],"reminders":[...],"subscriptions":[...]}}` | Bearer |
| GET, POST | `/life-items/` | POST `{"title":"Passport","category":"personal","source_type":"manual","summary":"..."}` | Paginated list or created item | Bearer |
| GET, PUT, PATCH, DELETE | `/life-items/{id}/` | Standard item representation for PUT/PATCH | Item or `204` for DELETE | Bearer |
| GET, POST | `/tasks/`, `/reminders/`, `/subscriptions/`, `/calendar-events/` | POST an object from that resource's representation below | Paginated list or created object | Bearer |
| GET, PUT, PATCH, DELETE | `/tasks/{id}/`, `/reminders/{id}/`, `/subscriptions/{id}/`, `/calendar-events/{id}/` | Standard resource representation | Object or `204` for DELETE | Bearer |
| POST | `/capture/analyze/` | `{"image_base64":"...","media_type":"image/jpeg"}` | AI extraction suggestion; does not save a record | Bearer |
| POST | `/voice/parse/` | `{"text":"Remind me next week to renew my passport"}` | Parsed task suggestion; does not save a record | Bearer |

Life Item objects contain `id`, `title`, `category`, `source_type`,
`original_file`, `summary`, `confidence`, `status`, `created_at`,
`updated_at`, and `extracted_fields`. Task objects contain `id`, `life_item`, `title`, `description`, `due_date`,
`priority`, `status`, and `source_life_item_id`. Reminder objects contain
`id`, `life_item`, `title`, `reminder_date`, `repeat_rule`,
`notification_time`, `status`, and `source_life_item_id`. Calendar event
objects contain `id`, `life_item`, `title`, `start_date`, `end_date`,
`external_calendar_id`, and `source_life_item_id`. Subscription objects
contain `id`, `life_item`, `provider`, `amount`, `billing_frequency`,
`next_renewal_date`, `status`, and `source_life_item_id`. The source ID is
`null` for standalone records. All resource querysets and linked Life Items
are scoped to the authenticated owner.

The dashboard reads the same existing tables as the CRUD endpoints. It returns
upcoming/expiring Life Items, all open and completed Tasks, future Calendar
Events, scheduled future Reminders, and future-dated active Subscriptions.
Reminder CRUD/list is available for client-side notification synchronization;
the server does **not** deliver device push notifications.

## Errors and client handling

Account/authentication errors use this shape:

```json
{
  "error": {
    "code": "resend_cooldown",
    "message": "Please wait before requesting another code.",
    "details": {"retry_after_seconds": 42}
  }
}
```

The `details` member is omitted when not applicable. Stable codes include
`invalid_credentials` (401), `wrong_password` (400), `invalid_code` (400),
`code_expired` (400), `attempts_exceeded` (429), `resend_cooldown` (429),
`email_unverified` (403), and `session_expired` (401). Validation failures
use DRF's field-keyed form, for example
`{"time_zone":["Enter a valid IANA time zone."]}`.
Email-backend failures return `email_delivery_failed` (503) and are logged by
the API; the code is not stored when delivery fails.

`GET /ops/accounts/` is a temporary, non-frontend endpoint for one-time
account inventory. Configure a unique high-entropy `ACCOUNT_LIST_EXPORT_TOKEN`
in Render, call it only over HTTPS using the `X-Account-Export-Token` header,
then immediately clear the Render variable and remove this endpoint. The
response never contains password hashes, challenge codes, tokens, or profile
data beyond email-verification status. The endpoint does not require JWT
authentication; the dedicated secret is its sole credential and must not be
placed in query parameters, source control, screenshots, or application logs.

## Compatibility notes

- Existing resource routes and successful CRUD representations remain
  available. New source-link fields are additive.
- `/auth/login/` still accepts `username` and `password`, and successful
  responses still include `access` and `refresh`. Unverified accounts and
  accounts needing step-up verification now receive an error or a `202`
  challenge response instead of tokens.
- Email is now read-only in `/auth/me/`; change it with the verified email
  endpoints. Existing accounts need one-time email verification after deploy.
- Existing stateless JWTs do not contain a device-session ID and are rejected
  after the session-aware authentication migration; users must sign in again.
- Refresh rotates refresh tokens. Clients must replace the stored refresh
  token with the one returned by each successful refresh.

## Migration and deployment safety

Migration files `api/migrations/0005_accountprofile_deleted_at_and_more.py`
and `0006_emailcode_device_id_emailcode_device_name.py` are additive and
compatible with SQLite and PostgreSQL. The data migration marks existing
accounts active and email-verified, and sets their last activity to migration
time so existing users are not immediately challenged for inactivity. It
normalizes emails only when doing so will not alter an existing
case-insensitive duplicate group. No unique lower(email) index is installed
until all duplicate groups are reviewed and resolved.

Before deployment, back up the database, check duplicates read-only with
`python manage.py check_auth_email_duplicates`, and inspect migration/table
counts on a copy. Apply migrations manually only after review and backup; do
not add `migrate` to Render's build or start command. Example PowerShell
commands for a local SQLite copy and manual Render command guidance are in
the README. Do not set a production `DATABASE_URL` when testing a copy.
