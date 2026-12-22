"""
Base Django settings shared by every environment.

Environment-specific modules (dev / staging / production / test) import from here and
override. Nothing environment-specific belongs in this file.
"""

from datetime import timedelta
from pathlib import Path

import environ
from corsheaders.defaults import default_headers

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
env.read_env(BASE_DIR / ".env")

# --------------------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY", default="insecure-dev-key-override-in-every-real-env")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

# Fernet key protecting Aadhaar / PAN / bank columns at rest. Losing it makes those
# columns permanently unreadable — see docs/DEPLOYMENT.md.
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", default="")

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "django_filters",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "django_celery_beat",
    "django_celery_results",
]

LOCAL_APPS = [
    "apps.core",
    "apps.accounts",
    "apps.masterdata",
    "apps.animals",
    "apps.inventory",
    "apps.ai_events",
    "apps.payments",
    "apps.indents",
    "apps.stores",
    "apps.zonal",
    "apps.pregnancy",
    "apps.dashboard",
    "apps.service_requests",
    "apps.sync_feed",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# The portal sends this on every request (admin-web/assets/js/api.js), and the mobile client
# has always sent it too. It is meaningless to this API and everything to a tunnel in front of
# it: without it, ngrok's free tier answers anything browser-shaped with an HTML interstitial
# that arrives at the client as a JSON parse failure.
#
# It has to be allowed explicitly. A header outside the default list turns every cross-origin
# call into a preflight the browser then refuses — which is not a visible failure anywhere, it
# is simply every screen reporting that the server could not be reached. That is exactly what
# happened on the two-origin development path, where the portal is served on :8080 and this API
# on :8000; behind nginx or a tunnel the two share an origin and no preflight is involved.
CORS_ALLOW_HEADERS = (*default_headers, "ngrok-skip-browser-warning")

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.RequestIDMiddleware",
    "apps.core.middleware.MinimumAppVersionMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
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

# --------------------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------------------
# utf8mb4 throughout: member and village names carry Devanagari.
DATABASES = {
    "default": {
        **env.db("DATABASE_URL", default="mysql://root:root@127.0.0.1:3306/maitai"),
        "ATOMIC_REQUESTS": False,
        "CONN_MAX_AGE": env.int("DB_CONN_MAX_AGE", default=60),
        "OPTIONS": {
            "charset": "utf8mb4",
            # STRICT_TRANS_TABLES makes MySQL reject bad data instead of silently
            # truncating it — non-negotiable when the data is member PII.
            "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
        },
    }
}

# Read replica for dashboard/report queries (SRS §7 Scalability).
if env("DATABASE_REPLICA_URL", default=""):
    DATABASES["replica"] = {
        **env.db("DATABASE_REPLICA_URL"),
        "CONN_MAX_AGE": env.int("DB_CONN_MAX_AGE", default=60),
        "OPTIONS": {"charset": "utf8mb4"},
    }
    DATABASE_ROUTERS = ["apps.core.db_routers.ReplicaRouter"]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --------------------------------------------------------------------------------------
# Internationalisation
# --------------------------------------------------------------------------------------
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

LANGUAGES = [("en", "English"), ("hi", "हिन्दी")]
LOCALE_PATHS = [BASE_DIR / "locale"]

# --------------------------------------------------------------------------------------
# Static & media
# --------------------------------------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --------------------------------------------------------------------------------------
# Django REST Framework
# --------------------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    # Default-deny. Every endpoint opts in to its audience explicitly (SECURITY.md). Signed in
    # as an admin or a Mait, not merely signed in: the views that lean on this default scope
    # by those two roles and nothing else — see `IsKnownRole`.
    "DEFAULT_PERMISSION_CLASSES": ["apps.core.permissions.IsKnownRole"],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.StandardLimitOffsetPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.core.exceptions.problem_details_handler",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        # OTP endpoints are the fraud surface — throttled hardest (SRS §16).
        "otp_send": "5/hour",
        # The sign-in screen's "is this number registered?" check, asked as the 10th digit is
        # typed. Looser than a send (no SMS goes out) but bounded so the roster cannot be walked.
        "mobile_check": "30/hour",
        # Revealing one member's full Aadhaar on the portal. Generous for a day on the phones,
        # nowhere near enough to read the 105,000-row roll through it.
        "aadhaar_reveal": "300/hour",
        "otp_verify": "10/hour",
        # Asking the office for a sign-in code. Each ask puts a row in front of a person, so it
        # is throttled like the SMS it stands in for.
        "super_otp_request": "5/hour",
        "login": "20/hour",
        # Password reset is an OTP door onto an office account, so it is throttled like the OTP
        # endpoints rather than like login — tighter, because each request sends an SMS.
        "password_reset_request": "5/hour",
        "password_reset_verify": "10/hour",
        "upload": "10/hour",
        "burst": "120/min",
    },
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_MINUTES", default=15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_DAYS", default=7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": env("JWT_SIGNING_KEY", default=SECRET_KEY),
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Mait AI Platform API",
    "DESCRIPTION": (
        "Artificial Insemination field operations platform for Shwetdhara Milk Producer "
        "Company. Serves the Mait mobile app, the store keeper's app and the admin web "
        "portal."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
    # Must stay True. The generated schema is committed and CI diffs it to catch contract
    # drift, so the output has to be byte-identical between machines. Left unsorted, the
    # operation order follows introspection order and differs between environments — the
    # drift check then fails on a file whose content is identical, which trains everyone to
    # ignore it.
    "SORT_OPERATIONS": True,
    "TAGS": [
        {"name": "auth", "description": "Authentication and session management"},
        {"name": "master-data", "description": "SAP-sourced MPP, Mait and Member data"},
        {"name": "animals", "description": "Animal registry and breed configuration"},
        {"name": "inventory", "description": "Semen batches and Mait stock"},
        {"name": "ai-events", "description": "The AI event capture state machine"},
        {"name": "payments", "description": "Payment collection and OTP verification"},
        {"name": "indents", "description": "Stock requests and the counter they are collected at"},
        {"name": "dashboard", "description": "Aggregated reporting and exports"},
    ],
}

# --------------------------------------------------------------------------------------
# Celery
# --------------------------------------------------------------------------------------
CELERY_BROKER_URL = env("REDIS_URL", default="redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = "django-db"
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
# SAP imports of 100k+ rows are long-running; a soft limit lets them clean up first.
CELERY_TASK_SOFT_TIME_LIMIT = 60 * 25
CELERY_TASK_TIME_LIMIT = 60 * 30
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": env("REDIS_URL", default="redis://127.0.0.1:6379/1"),
        "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
    }
}

# --------------------------------------------------------------------------------------
# Domain configuration
# --------------------------------------------------------------------------------------
OTP_LENGTH = env.int("OTP_LENGTH", default=6)
OTP_EXPIRY_SECONDS = env.int("OTP_EXPIRY_SECONDS", default=300)  # SRS §6.5.1 — 5 minutes

# A sign-in code generated on the portal when the SMS did not arrive (accounts.SuperOTP).
# Longer-lived than an SMS code because it is read out over a phone call, and a call can drop;
# fewer than ten minutes and a Mait reading it back slowly in a yard can run out of time.
SUPER_OTP_EXPIRY_SECONDS = env.int("SUPER_OTP_EXPIRY_SECONDS", default=600)
SUPER_OTP_MAX_ATTEMPTS = env.int("SUPER_OTP_MAX_ATTEMPTS", default=5)
# An ask nobody answered within this long leaves the queue.
SUPER_OTP_REQUEST_TTL_HOURS = env.int("SUPER_OTP_REQUEST_TTL_HOURS", default=24)
# The number a Mait with no signal rings for a farmer's code (accounts.field_codes). Shown on
# the phone with a button to dial it; blank, and the phone says "call the office" without one.
FIELD_OFFICE_PHONE = env("FIELD_OFFICE_PHONE", default="")
OTP_MAX_ATTEMPTS = env.int("OTP_MAX_ATTEMPTS", default=3)  # SRS §6.5.1

# The mobile app version the server expects. `latest` is what a fresh install carries; a handset
# on an older build is nudged to update, and one older than `min` is told it must. Bumped when a
# release adds something the app itself has to carry (e.g. the procurement pill and code gate).
# The app checks these at startup and shows a bilingual "please install the new version" prompt.
MOBILE_LATEST_VERSION = env("MOBILE_LATEST_VERSION", default="0.3.0")
MOBILE_MIN_VERSION = env("MOBILE_MIN_VERSION", default="0.3.0")
# Also refuse handsets from before the app sent its version at all (they cannot show the update
# card, so they see the server's bilingual message instead). Turn ON only once the new APK is
# published at MOBILE_UPDATE_URL — until then it would lock the whole field out.
MOBILE_BLOCK_LEGACY_APPS = env.bool("MOBILE_BLOCK_LEGACY_APPS", default=False)
# Where the APK is served from, shown as the install action. Blank hides the button.
MOBILE_UPDATE_URL = env("MOBILE_UPDATE_URL", default="")

# Numbers that receive a known OTP instead of a random one, so the app can be demonstrated
# without a live SMS gateway.
#
# This deliberately changes only which code is *generated*. Expiry, the attempt limit,
# hashing, logging and the entire verification path are untouched — there is no bypass
# branch in the security-critical code to be left switched on by accident.
#
# Empty here and populated only in dev. `production.py` refuses to boot if it is non-empty.
DEV_FIXED_OTP_NUMBERS = env.list("DEV_FIXED_OTP_NUMBERS", default=[])
DEV_FIXED_OTP_CODE = env("DEV_FIXED_OTP_CODE", default="123456")
# The fixed code an account signs in with when an admin has turned on `User.fixed_otp_enabled`
# — the training / SMS-outage switch. Unlike `DEV_FIXED_OTP_*` this is a real, audited
# production feature, so it is not refused anywhere; it only ever applies to the specific
# accounts an admin has flipped it on for.
FIXED_LOGIN_OTP_CODE = env("FIXED_LOGIN_OTP_CODE", default="123456")
# How long the server remembers an idempotency key and replays its stored response. This is
# also the window a queued offline write stays safely resendable: past it a resend is read as a
# new request, which is how one insemination becomes two records (ADR 0003). Set to a week to
# match the refresh-token lifetime the offline queue is built around — a Mait who spends days in
# a dead patch still drains every capture on reconnect instead of stranding it at `straw_verified`.
# The mobile client's IDEMPOTENCY_TTL_HOURS (mobile/src/config/env.ts) MUST stay <= this value,
# so always raise the server first, then ship the APK.
IDEMPOTENCY_TTL_HOURS = env.int("IDEMPOTENCY_TTL_HOURS", default=168)
LOW_STOCK_THRESHOLD = env.int("LOW_STOCK_THRESHOLD", default=5)

# Proof-photo object detection (person / animal). Off unless a model file is named here AND
# `onnxruntime` is installed — the field workflow and the rest of verification never depend on it.
# Point it at a YOLO-family ONNX export and validate the output on site before trusting the figures
# (see apps.ai_events.detection). Empty = detection disabled; brightness analysis still runs.
AI_DETECTION_MODEL_PATH = env("AI_DETECTION_MODEL_PATH", default="")

# The proof-photo gate (apps.ai_events.photo_gate): refuse a selfie, or a photo that does not show
# the Mait, gloves, the AI gun and the animal together, with a Hindi "सेल्फ़ी न लें" message. A
# vision model in the server's own Ollama reads each photo (free; the photo stays on the server).
# `flag` (default) accepts every photo and files failing ones for the office to verify; `block`
# refuses them at upload; `off` disables. Until `ollama pull <model>` is
# done (or if Ollama is down) the check cannot run and every photo is accepted as before.
PHOTO_GATE_MODE = env("PHOTO_GATE_MODE", default="flag")
PHOTO_GATE_MODEL = env("PHOTO_GATE_MODEL", default="qwen2.5vl:3b")
# Empty: the same Ollama as OLLAMA_BASE_URL below.
PHOTO_GATE_OLLAMA_URL = env("PHOTO_GATE_OLLAMA_URL", default="")
# A CPU-only server takes tens of seconds per photo; past this the photo is accepted unchecked.
PHOTO_GATE_TIMEOUT_S = env.float("PHOTO_GATE_TIMEOUT_S", default=60.0)
# After this many refused photos for one capture, the next is accepted and flagged high-risk, so a
# genuine photo the model cannot read (a dark shed) never blocks a real insemination for good.
PHOTO_GATE_MAX_REJECTIONS = env.int("PHOTO_GATE_MAX_REJECTIONS", default=3)
# Refused photos (faces) are deleted after this many days; 0 keeps them. Nightly task, or run
# `manage.py purge_refused_photos` from the scheduler where no Celery beat runs.
PHOTO_GATE_RETENTION_DAYS = env.int("PHOTO_GATE_RETENTION_DAYS", default=180)
# When Ollama is running but the model is missing, download it automatically (in the background;
# `manage.py ensure_vision_model` does the same, blocking). 0 to manage models by hand.
PHOTO_GATE_AUTO_PULL = env.bool("PHOTO_GATE_AUTO_PULL", default=True)
# Flag mode: send the Mait a Hindi reminder ("सेल्फ़ी न लें") when an accepted photo is flagged.
PHOTO_GATE_NOTIFY_FLAGGED = env.bool("PHOTO_GATE_NOTIFY_FLAGGED", default=True)
# How long Ollama keeps the model in memory: -1 = always (a cold load takes most of a minute on
# a CPU-only server, past the timeout). E.g. "30m" to free the memory between checks instead.
PHOTO_GATE_KEEP_ALIVE = env("PHOTO_GATE_KEEP_ALIVE", default="-1")

# What a member is charged for one insemination with sex-sorted (sexed) semen. Sexed semen is
# a premium service priced apart from the ordinary breed rate, so it is a flat charge applied to
# any straw whose breed is flagged `is_sex_sorted` — whatever that breed's own `rate` is — rather
# than something an admin has to remember to price on every sexed breed row. One place to change
# when the dairy revises the sexed price. Non-members are unaffected (they pay cash at the breed's
# non-member rate). See apps.payments.pricing.price_for.
SEX_SORTED_MEMBER_RATE = env.str("SEX_SORTED_MEMBER_RATE", default="500.00")

# SUGAM demand: a conventional insemination is product "AI" (0662) at a fixed unit rate of ₹100,
# written as a whole number of ₹100 units (₹100 → Qty 1). A sex-sorted insemination has its own
# SUGAM product, "AI Services Sex Sorted Semen" (701, SAP material 4000007): one line per dose at
# the full ₹500. A blank value in the server's .env falls back to these defaults; set
# SUGAM_SEX_SORTED_PRODUCT_CODE=off to go back to writing sexed AI as ₹100 units on 0662.
SUGAM_UNIT_RATE = env.str("SUGAM_UNIT_RATE", default="100")
SUGAM_SEX_SORTED_PRODUCT_CODE = env.str("SUGAM_SEX_SORTED_PRODUCT_CODE", default="").strip() or "701"
if SUGAM_SEX_SORTED_PRODUCT_CODE.lower() in ("off", "none", "0"):
    SUGAM_SEX_SORTED_PRODUCT_CODE = ""
SUGAM_SEX_SORTED_PRODUCT_NAME = (
    env.str("SUGAM_SEX_SORTED_PRODUCT_NAME", default="").strip() or "AI Services Sex Sorted Semen"
)

# SUGAM Demand Compiler — optional Ollama (local LLM) recommender. The compiler always works
# deterministically (smallest-rate-first); when OLLAMA_ENABLED is on and a model is reachable at
# OLLAMA_BASE_URL, it is asked to propose which products to remove and its answer is accepted only
# after being re-validated against the money math. Off by default — nothing external is called.
OLLAMA_ENABLED = env.bool("OLLAMA_ENABLED", default=False)
OLLAMA_BASE_URL = env("OLLAMA_BASE_URL", default="http://localhost:11434")
OLLAMA_MODEL = env("OLLAMA_MODEL", default="llama3.1")
OLLAMA_TIMEOUT = env.int("OLLAMA_TIMEOUT", default=20)
# One LLM call per over-budget member is slow, so only the first N members get an AI suggestion;
# the rest fall back to the (instant, authoritative) smallest-rate rule, keeping the request
# responsive even on a demand with hundreds of over-budget members.
OLLAMA_MAX_MEMBERS = env.int("OLLAMA_MAX_MEMBERS", default=40)

SMS_GATEWAY = {
    "PROVIDER": env("SMS_GATEWAY_PROVIDER", default="console"),
    "API_KEY": env("SMS_GATEWAY_API_KEY", default=""),
    "SENDER_ID": env("SMS_GATEWAY_SENDER_ID", default="SHWETD"),
    # smsfortius (Shwetdhara's DLT account). The API key is a secret and is read only from the
    # environment — never committed. The endpoint, sender id and DLT template ids are
    # registration metadata, so they carry the dairy's real values as defaults.
    "BASE_URL": env("SMS_GATEWAY_BASE_URL", default="https://smsfortius.work/V2/apikey.php"),
    "TEMPLATES": {
        # A Mait, store keeper or zonal manager signing in — "tell no one".
        "login": {
            "template_id": env("SMS_TEMPLATE_LOGIN", default="1777179118415192372"),
            "text": "Welcome to MAIT A.I. लॉगिन ओटीपी {#var#} है। किसी को न बताएं।Shwetdhara",
        },
        # A farmer confirming her identity or authorising a payment: she reads the code to the
        # Mait. The one template the dairy registered for every farmer-facing step.
        "verify": {
            "template_id": env("SMS_TEMPLATE_VERIFY", default="1777179118440743640"),
            "text": (
                "Shwetdhara MAIT A.I. में पहचान की पुष्टि के लिए ओटीपी {#var#} है। "
                "यह otp MAIT को बताएं।"
            ),
        },
    },
}

# --------------------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------------------
# Never log OTP codes, JWTs or PII payloads — see SECURITY.md.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {name} {request_id} {message}",
            "style": "{",
        },
    },
    "filters": {"request_id": {"()": "apps.core.logging.RequestIDFilter"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
            "filters": ["request_id"],
        },
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
    "loggers": {
        "django.db.backends": {"level": "WARNING", "propagate": False, "handlers": ["console"]},
        "apps": {"level": env("LOG_LEVEL", default="INFO"), "propagate": True},
    },
}
