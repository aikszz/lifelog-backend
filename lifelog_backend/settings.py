"""
Django settings for lifelog_backend.

Reads configuration from environment variables (.env locally, real
env vars on Render/Railway) so nothing sensitive is hardcoded.
"""
import os
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv
from .admin_theme import UNFOLD  # noqa: E402,F401  (look of the owner admin)

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv("SECRET_KEY", "insecure-dev-key-change-me")
DEBUG = os.getenv("DEBUG", "True") == "True"
if not DEBUG and SECRET_KEY == "insecure-dev-key-change-me":
    raise ImproperlyConfigured("Set a real SECRET_KEY when DEBUG is False.")

# Where the owner admin panel lives. Set ADMIN_URL on Render (e.g. "owner-9f3k/")
# to move it off the well-known /admin/ address.
ADMIN_URL = os.getenv("ADMIN_URL", "admin/").strip("/") + "/"

ALLOWED_HOSTS = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
# Render/Railway provide their host via this env var — trust it automatically.
RENDER_EXTERNAL_HOSTNAME = os.getenv("RENDER_EXTERNAL_HOSTNAME")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

INSTALLED_APPS = [
    "unfold",  # admin theme; must come before django.contrib.admin
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "corsheaders",
    "api",
      
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "lifelog_backend.urls"

# Firebase owns login; this local model just mirrors the Firebase uid.
AUTH_USER_MODEL = "api.User"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "lifelog_backend.wsgi.application"

# --- Database (Neon Postgres) ---
# DATABASE_URL  : Neon POOLED connection string (host has "-pooler") — used
#                 by the running app.
# DATABASE_URL_UNPOOLED : Neon DIRECT string — used automatically for
#                 migrate/makemigrations when set (migrations don't like
#                 transaction-mode poolers).
# Neither set -> local SQLite so you can start with zero setup.
DATABASE_URL = os.getenv("DATABASE_URL")
_is_migration = len(sys.argv) > 1 and sys.argv[1] in {"migrate", "makemigrations", "sqlmigrate"}
if _is_migration and os.getenv("DATABASE_URL_UNPOOLED"):
    DATABASE_URL = os.getenv("DATABASE_URL_UNPOOLED")

if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=0,          # let Neon's pooler manage connections
            ssl_require=True,
        )
    }
    if "-pooler" in DATABASE_URL:
        # Required when going through PgBouncer in transaction mode.
        DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
elif not DEBUG:
    raise ImproperlyConfigured("DATABASE_URL (Neon) must be set when DEBUG is False.")
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Behind Render's HTTPS proxy.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    CSRF_TRUSTED_ORIGINS = [
        o.strip() for o in os.getenv("CSRF_TRUSTED_ORIGINS", "https://*.onrender.com").split(",") if o.strip()
    ]

# Local/dev media storage for uploaded document images. On Render's free
# tier this is ephemeral (wiped on redeploy) — swap for S3/Cloudinary
# storage before relying on this for real user uploads.
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Base64 photos from a phone easily exceed Django's 2.5MB default.
DATA_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- CORS ---
CORS_ALLOWED_ORIGINS = [o.strip() for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()]

# --- DRF / Firebase auth ---
FIREBASE_CHECK_REVOKED = os.getenv("FIREBASE_CHECK_REVOKED", "False") == "True"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "api.authentication.FirebaseAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
    ),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.UserRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "user": "1000/hour",
        "ai": "30/hour",   # Gemini-backed endpoints (capture/voice) cost money
        "export": "5/hour",  # data export builds a big response
        "search": "120/hour",  # ?q= meaning-search embeds the query (Gemini call)
    },
}

# --- Gemini API (server-side only — never exposed to the Flutter app) ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "api": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}

# --- Semantic search / duplicate detection (embeddings) ---
# text-embedding-004 was retired by Google in January 2026; its replacement is
# gemini-embedding-001, asked for at 768 dimensions to match the database column.
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")