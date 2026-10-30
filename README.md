# LifeLog Backend — Django + DRF

REST API for LifeLog.

- **Firebase Auth** — authentication only. Flutter signs the user in and
  sends the Firebase ID token; this API verifies it.
- **Neon Postgres** — all app data (LifeItems, Reminders, Tasks,
  Subscriptions, CalendarEvents, Notifications).
- **Gemini** — document / voice understanding, called server-side.

```
Flutter ── sign in ──▶ Firebase Auth ──▶ ID token
Flutter ── Authorization: Bearer <ID token> ──▶ Django API
Django: verify_id_token ─▶ find/create local user by firebase uid ─▶ Neon
```

## Local setup

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env            # then fill it in
python manage.py migrate
python manage.py runserver
```

With no `DATABASE_URL` it uses local SQLite. To use Neon locally put the
Neon string in `DATABASE_URL`. `FIREBASE_SERVICE_ACCOUNT_JSON` is only needed
when a request actually has to verify a token (the tests mock it).

`python manage.py createsuperuser` works for `/admin/`; those admin users log
in with a normal password and have no Firebase uid.

## Endpoints

All endpoints need `Authorization: Bearer <firebase_id_token>`.

| Method | Path | Purpose |
|--------|------|---------|
| GET/PATCH/DELETE | `/api/auth/me/` | Profile; DELETE removes the Firebase login + all data |
| POST | `/api/capture/analyze/` | Image → AI-extracted fields (does NOT save) |
| POST | `/api/voice/parse/` | Voice text → task suggestion (`today` optional, phone's date) |
| CRUD | `/api/life-items/` | `?status=` `?category=`; accepts nested `extracted_fields` |
| CRUD | `/api/reminders/`, `/api/tasks/`, `/api/subscriptions/`, `/api/calendar-events/` | Scoped to the logged-in user |
| GET | `/api/notifications/` | List (paginated) |
| PATCH | `/api/notifications/<id>/read/` | Mark one read |
| POST | `/api/notifications/read-all/` | Mark all read |
| DELETE | `/api/notifications/<id>/` | Delete one |

There is no register / login / refresh endpoint any more — Firebase does that.

## Deploying (Render + Neon)

1. Create the Neon project. Copy both connection strings: **pooled**
   (`-pooler` host) and **direct**.
2. Firebase console → Project settings → Service accounts → generate a key.
   Paste the JSON, collapsed to one line, into Render.
3. Render: **New > Blueprint** from this repo, then set these env vars:
   `DATABASE_URL` (pooled), `DATABASE_URL_UNPOOLED` (direct),
   `FIREBASE_SERVICE_ACCOUNT_JSON`, `GEMINI_API_KEY`.
4. Point the Flutter app's API base URL at the Render URL.

Free-tier notes: Render's free web service sleeps after 15 min idle and Neon
also auto-suspends, so the first request after a pause can take a while.
Uploaded files (`original_file`) go to local disk, which is ephemeral on
Render — move them to object storage before relying on them.

## Flutter side

```dart
final token = await FirebaseAuth.instance.currentUser!.getIdToken();
headers['Authorization'] = 'Bearer $token';   // getIdToken() auto-refreshes
```

## Tests

```bash
python manage.py test
```
