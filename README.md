# LifeLog Backend — Django + DRF (Phase 2)

REST API backend for LifeLog. Handles auth, storing LifeItems/Reminders/
Tasks/Subscriptions/CalendarEvents, and AI document understanding via
Claude's vision API (called server-side — no API key ever ships to the app).

## Local setup

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env            # then edit .env and set ANTHROPIC_API_KEY
python manage.py migrate
python manage.py createsuperuser   # optional, for /admin/
python manage.py runserver
```

API is now live at `http://127.0.0.1:8000/api/`. Admin panel (to eyeball
captured data while testing) at `http://127.0.0.1:8000/admin/`.

No `DATABASE_URL` set → falls back to local SQLite automatically, so you
can start developing with zero database setup.

## Endpoints

| Method | Path                        | Purpose                                 |
|--------|-----------------------------|------------------------------------------|
| POST   | `/api/auth/register/`       | Create a user                           |
| POST   | `/api/auth/login/`          | Get JWT access + refresh tokens         |
| POST   | `/api/auth/refresh/`        | Refresh an expired access token         |
| POST   | `/api/capture/analyze/`     | Send an image, get AI-extracted fields (does NOT save) |
| GET/POST | `/api/life-items/`         | List / create captured items            |
| GET/PATCH/DELETE | `/api/life-items/{id}/` | Read / edit / delete one item      |
| ...    | `/api/reminders/`, `/api/tasks/`, `/api/subscriptions/`, `/api/calendar-events/` | Standard CRUD, all scoped to the logged-in user |

All endpoints except register/login require a `Authorization: Bearer <access_token>` header.

### Example: the capture → confirm flow against this API

1. Flutter app takes a photo, base64-encodes it.
2. `POST /api/capture/analyze/` with `{ "image_base64": "..." }` → Claude
   returns structured JSON (document type, dates, amount, category, etc).
3. App shows this in the "AI Found" confirmation sheet (already built in
   Phase 1's Capture screen) — user can edit before saving.
4. On Confirm, app calls `POST /api/life-items/` with the (possibly
   edited) fields to actually persist it.

This matches the spec's "never silently save based on uncertain AI
extraction" requirement (section 3, Step 4) — analysis and saving are
two separate calls.

## Deploying to Render (free tier)

1. Push this backend folder to its own GitHub repo (or a subfolder of
   your monorepo — set Render's "Root Directory" accordingly).
2. In Render: **New > Blueprint**, point it at the repo — it reads
   `render.yaml` and provisions both the web service and a free Postgres
   database automatically.
3. In the Render dashboard, set `ANTHROPIC_API_KEY` manually (left out of
   the blueprint on purpose so it's never committed to git).
4. Once deployed, Render gives you a URL like
   `https://lifelog-backend.onrender.com` — point the Flutter app's API
   base URL at that.

**Free-tier notes:** Render's free web service spins down after 15 min of
inactivity (first request after that takes ~30-60s to wake up), and the
free Postgres database expires after 90 days unless upgraded. Fine for
development/demo; revisit before relying on this for real users.

## Next steps

- Wire the Flutter app's Capture screen to actually call `/api/capture/analyze/`
  instead of showing mocked data, and Confirm to `POST /api/life-items/`
- Add push notifications (currently reminders are just DB rows — nothing
  triggers a device notification yet)
- Swap local media storage for S3/Cloudinary before relying on file
  uploads in production (Render's free-tier disk is ephemeral)
