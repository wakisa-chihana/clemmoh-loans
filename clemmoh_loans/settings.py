"""
Django settings for clemmoh_loans project.
"""

from pathlib import Path
import os

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from a local .env file when available.
try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=str(BASE_DIR / '.env'))
except Exception:
    pass


# ---------------------------------------------------------------------------
# SECURITY
# ---------------------------------------------------------------------------

SECRET_KEY = os.getenv('SECRET_KEY', 'django-insecure-biep-db9utaseg&t!9(wdslbf!p!-xde&8$^c-!l!=4-k9o1gc')

DEBUG = os.getenv('DEBUG', 'False').lower() == 'true'

ALLOWED_HOSTS = [h.strip() for h in os.getenv(
    'DJANGO_ALLOWED_HOSTS',
    'localhost,127.0.0.1,testserver'
).split(',') if h.strip()]


# ---------------------------------------------------------------------------
# APPLICATION DEFINITION
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
]

# Local apps
INSTALLED_APPS += [
    'messaging',
    'users',
    'loans',
    'payments',
    'notifications',
    'logs',
    'events',
    'channels',
]

# --- THIRD-PARTY APPS ---
INSTALLED_APPS += [
    'django_countries',
    'background_task',
    'django_celery_beat',  # For periodic task scheduling
]

# Custom user model
AUTH_USER_MODEL = 'users.User'

# Authentication settings
LOGIN_URL = '/login/'

# Session settings for 30-minute inactivity timeout
SESSION_COOKIE_AGE = 1800
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_SAVE_EVERY_REQUEST = False  # Don't write to DB on every request - huge performance killer

USE_HTTPS = os.getenv('USE_HTTPS', 'false').lower() == 'true'

if DEBUG:
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False
    SESSION_COOKIE_SAMESITE = 'Lax'
else:
    SESSION_COOKIE_SECURE = USE_HTTPS
    CSRF_COOKIE_SECURE = USE_HTTPS
    SESSION_COOKIE_SAMESITE = 'Lax'

SESSION_COOKIE_HTTPONLY = True

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'clemmoh_loans.middleware.SecurityHeadersMiddleware',
    'clemmoh_loans.middleware.BrokenPipeMiddleware',
    'django.middleware.gzip.GZipMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'users.middleware.TemplateAccessControlMiddleware',
    # 'clemmoh_loans.middleware.DeviceTrackingMiddleware',  # DISABLED: Causes massive slowdown (DB query + sleep on every request)
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'clemmoh_loans.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'clemmoh_loans.wsgi.application'
ASGI_APPLICATION = 'clemmoh_loans.asgi.application'


# ---------------------------------------------------------------------------
# CHANNELS
# Use InMemoryChannelLayer always — Redis is not available on this server.
# Switch to RedisChannelLayer when Redis is set up.
# ---------------------------------------------------------------------------

CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels.layers.InMemoryChannelLayer',
    },
}


# ---------------------------------------------------------------------------
# CACHING
# ---------------------------------------------------------------------------

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.dummy.DummyCache',
    }
}

# Always use db-backed sessions (no Redis available)
SESSION_ENGINE = 'django.contrib.sessions.backends.db'


# ---------------------------------------------------------------------------
# DATABASE
# ---------------------------------------------------------------------------

import dj_database_url

# Optimize for SSH-tunneled remote database connection
# Use higher connection pool age since we're over SSH tunnel (reduces reconnects)
DB_CONN_MAX_AGE = int(os.getenv('DB_CONN_MAX_AGE', '600'))
DB_CONN_HEALTH_CHECKS = os.getenv('DB_CONN_HEALTH_CHECKS', 'True').lower() == 'true'  # Enabled specifically to prevent stale connections

if os.getenv('DATABASE_URL'):
    DATABASES = {
        'default': dj_database_url.config(
            default=os.getenv('DATABASE_URL'),
            conn_max_age=DB_CONN_MAX_AGE,
            conn_health_checks=DB_CONN_HEALTH_CHECKS,
        )
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': os.getenv('DATABASE_ENGINE', 'django.db.backends.postgresql'),
            'NAME': os.getenv('DATABASE_NAME', os.getenv('POSTGRES_DB', 'clemmoh_loans')),
            'USER': os.getenv('DATABASE_USER', os.getenv('POSTGRES_USER', '')),
            'PASSWORD': os.getenv('DATABASE_PASSWORD', os.getenv('POSTGRES_PASSWORD', '')),
            'HOST': os.getenv('DATABASE_HOST', 'localhost'),
            'PORT': os.getenv('DATABASE_PORT', '5432'),
            'CONN_MAX_AGE': DB_CONN_MAX_AGE,
            'CONN_HEALTH_CHECKS': DB_CONN_HEALTH_CHECKS,
            'OPTIONS': {
                'sslmode': 'disable',  # Safe over SSH tunnel, disables SSL overhead
            }
        }
    }


# ---------------------------------------------------------------------------
# BACKGROUND TASKS
# ---------------------------------------------------------------------------

TASKS = {
    'default': {
        'BACKEND': 'django.tasks.backends.immediate.ImmediateBackend',
    },
}


# ---------------------------------------------------------------------------
# PASSWORD VALIDATION
# ---------------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# ---------------------------------------------------------------------------
# INTERNATIONALISATION
# ---------------------------------------------------------------------------

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Blantyre'
USE_TZ = True
USE_I18N = True


# ---------------------------------------------------------------------------
# STATIC FILES
# ---------------------------------------------------------------------------

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# ---------------------------------------------------------------------------
# EMAIL
# ---------------------------------------------------------------------------

EMAIL_BACKEND = os.getenv(
    'EMAIL_BACKEND',
    'django.core.mail.backends.smtp.EmailBackend' if os.getenv('EMAIL_HOST_USER') else 'django.core.mail.backends.console.EmailBackend'
).strip()
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com').strip()
EMAIL_PORT = int(os.getenv('EMAIL_PORT', 587))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True').lower() == 'true'
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '').strip()
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '').strip()
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER or 'noreply@clemmohloans.com').strip()


# ---------------------------------------------------------------------------
# PHONE NUMBERS
# ---------------------------------------------------------------------------

PHONENUMBER_DEFAULT_REGION = os.getenv('PHONENUMBER_DEFAULT_REGION') or None
PHONENUMBER_DB_FORMAT = 'E164'


# ---------------------------------------------------------------------------
# CSRF & CORS
# ---------------------------------------------------------------------------

CSRF_FAILURE_VIEW = 'users.views.csrf_failure'

CSRF_TRUSTED_ORIGINS = [
    'http://localhost:8000',
    'http://127.0.0.1:8000',
]

# Add VPS host to CSRF trusted origins
_vps_host = os.getenv('DJANGO_ALLOWED_HOSTS', '')
for _host in _vps_host.split(','):
    _host = _host.strip()
    if _host and _host not in ('localhost', '127.0.0.1', 'testserver'):
        CSRF_TRUSTED_ORIGINS.append(f'http://{_host}')
        CSRF_TRUSTED_ORIGINS.append(f'https://{_host}')

EXTERNAL_DOMAIN = os.getenv('EXTERNAL_DOMAIN', '').strip()
if EXTERNAL_DOMAIN:
    CSRF_TRUSTED_ORIGINS += [
        f'https://{EXTERNAL_DOMAIN}',
        f'https://*.devtunnels.ms',
    ]

CORS_ALLOW_CREDENTIALS = True
CORS_ALLOWED_ORIGINS = ['http://localhost:8000', 'http://127.0.0.1:8000']
if EXTERNAL_DOMAIN:
    CORS_ALLOWED_ORIGINS.append(f'https://{EXTERNAL_DOMAIN}')


# ---------------------------------------------------------------------------
# EXTERNAL / TUNNEL CONFIG
# ---------------------------------------------------------------------------

if USE_HTTPS and EXTERNAL_DOMAIN:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = False


# ---------------------------------------------------------------------------
# PAYMENTS
# ---------------------------------------------------------------------------

PAYCHANGU_PUBLIC_KEY = os.getenv('PAYCHANGU_PUBLIC_KEY', '').strip()
PAYCHANGU_SECRET_KEY = os.getenv('PAYCHANGU_SECRET_KEY', '').strip()
PAYMENT_VERIFICATION_TIMEOUT = int(os.getenv('PAYMENT_VERIFICATION_TIMEOUT', '15'))
PAYMENT_MAX_RETRIES = int(os.getenv('PAYMENT_MAX_RETRIES', '3'))


# ---------------------------------------------------------------------------
# SECURITY HEADERS
# ---------------------------------------------------------------------------

SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'SAMEORIGIN'  # Allow iframes from same origin (needed for PayChangu integration)
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
SECURE_HSTS_SECONDS = 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
SECURE_CROSS_ORIGIN_OPENER_POLICY = None

# ---------------------------------------------------------------------------
# CONTENT SECURITY POLICY
# Allow self-hosted static files + common CDNs used by the app
# ---------------------------------------------------------------------------

CSP_DEFAULT_SRC = ("'self'", "https://in.paychangu.com", "https://api.paychangu.com")

CSP_SCRIPT_SRC = (
    "'self'",
    "'unsafe-inline'",
    "'unsafe-eval'",
    "https://cdn.jsdelivr.net",
    "https://cdnjs.cloudflare.com",
    "https://unpkg.com",
    "https://in.paychangu.com",
    "https://api.paychangu.com",
)

CSP_STYLE_SRC = (
    "'self'",
    "'unsafe-inline'",
    "https://fonts.googleapis.com",
    "https://cdn.jsdelivr.net",
    "https://cdnjs.cloudflare.com",
    "https://unpkg.com",
    "https://in.paychangu.com",
)

CSP_FONT_SRC = (
    "'self'",
    "data:",
    "https://fonts.gstatic.com",
    "https://fonts.googleapis.com",
    "https://cdn.jsdelivr.net",
    "https://cdnjs.cloudflare.com",
    "https://unpkg.com",
)

CSP_IMG_SRC = (
    "'self'",
    "data:",
    "blob:",
    "https:",
)

CSP_FRAME_SRC = (
    "'self'",
    "https://in.paychangu.com",
    "https://api.paychangu.com",
    "https:",
)

CSP_FORM_ACTION = (
    "'self'",
    "https://in.paychangu.com",
    "https://api.paychangu.com",
)

CSP_CONNECT_SRC = (
    "'self'",
    "ws:",
    "wss:",
    "https://api.paychangu.com",
    "https://in.paychangu.com",
    "https://paychangu.com",
)

CSP_WORKER_SRC = (
    "'self'",
    "blob:",
    "https://in.paychangu.com",
)

CSP_OBJECT_SRC = ("'none'",)

CSP_BASE_URI = ("'self'",)

CSP_MEDIA_SRC = ("'self'", "https:")



# ---
# CELERY (Background  Task Processing)
# Configured for reliable task execution with monitoring yeah
# ---

CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')

# Celery Configuration
CELERY = {
    'broker_url': CELERY_BROKER_URL,
    'result_backend': CELERY_RESULT_BACKEND,
    
    # Task Settings
    'task_serializer': 'json',
    'result_serializer': 'json',
    'accept_content': ['json'],
    'timezone': 'UTC',
    'enable_utc': True,
    
    # Task Execution Settings
    'task_acks_late': True,  # Tasks acknowledged after execution (more reliable)
    'task_reject_on_worker_lost': True,  # Reject tasks if worker dies
    'worker_prefetch_multiplier': 1,  # Don't prefetch multiple tasks
    'worker_discard_unexpected_ec_exceptions': True,
    
    # Result Backend Settings
    'result_expires': 3600,  # Results expire after 1 hour
    'result_extended': True,  # Store task arguments for debugging
    
    # Routing
    'task_routes': {
        'loans.tasks.*': {'queue': 'loans'},
        'payments.tasks.*': {'queue': 'payments'},
    },
    
    # Worker Settings
    'worker_log_format': '[%(asctime)s: %(levelname)s/%(processName)s] %(message)s',
    'worker_task_log_format': '[%(asctime)s: %(levelname)s/%(processName)s] [%(task_name)s(%(task_id)s)] %(message)s',
    'worker_disable_rate_limits': False,
    'worker_max_tasks_per_child': 1000,  # Restart worker after 1000 tasks to prevent memory leaks
}

# Apply Celery config
for key, value in CELERY.items():
    setting_key = f'CELERY_{key.upper()}'
    globals()[setting_key] = value

# Celery Beat Scheduler (for periodic tasks)
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'


# ---------------------------------------------------------------------------
# LOGGING  (auto-create logs/ dir so container doesn't crash on startup)
# ---------------------------------------------------------------------------

LOGS_DIR = BASE_DIR / 'logs'
LOGS_DIR.mkdir(parents=True, exist_ok=True)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'ignore_broken_pipe': {
            '()': 'clemmoh_loans.logging_filters.IgnoreBrokenPipeFilter',
        },
    },
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': str(LOGS_DIR / 'django.log'),
            'formatter': 'verbose',
            'filters': ['ignore_broken_pipe'],
        },
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'simple',
            'filters': ['ignore_broken_pipe'],
        },
    },
    'root': {
        'handlers': ['console', 'file'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console', 'file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.db.backends': {
            'handlers': ['console'],
            'level': 'WARNING',  # Change to DEBUG to see all SQL queries (verbose but useful for profiling)
            'propagate': False,
        },
        'users': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
        'payments': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}


# ---------------------------------------------------------------------------
# CUSTOM ERROR HANDLERS
# ---------------------------------------------------------------------------