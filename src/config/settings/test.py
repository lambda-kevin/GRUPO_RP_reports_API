# Configuracion para tests — SQLite en memoria, sin SQL Server, sin Redis.
# Uso: DJANGO_SETTINGS_MODULE=config.settings.test pytest
#
# Inyecta valores minimos via os.environ ANTES de importar la base,
# para que config() no falle en entornos CI sin .env real.
import os

_TEST_DEFAULTS = {
    "DJANGO_SECRET_KEY": "django-insecure-test-key-not-for-production",
    "DJANGO_DEBUG": "True",
    "DJANGO_ALLOWED_HOSTS": "*",
    "POSTGRES_USER": "test",
    "POSTGRES_PASSWORD": "test",
    "CELERY_BROKER_URL": "memory://",
    "CELERY_RESULT_BACKEND": "cache+memory://",
    "EMAIL_HOST": "localhost",
    "EMAIL_PORT": "25",
    "EMAIL_HOST_USER": "",
    "EMAIL_HOST_PASSWORD": "",
    "DEFAULT_FROM_EMAIL": "test@test.com",
    "ADMIN_EMAIL": "admin@test.com",
    "ANTHROPIC_API_KEY": "test-key",
    "WHATSAPP_PHONE_ID": "test",
    "WHATSAPP_TOKEN": "test",
    "WHATSAPP_VERIFY_TOKEN": "test",
    "JUAN_CARLOS_WHATSAPP": "test",
}

for _key, _val in _TEST_DEFAULTS.items():
    os.environ.setdefault(_key, _val)

# Importa toda la configuracion base (usa los defaults inyectados arriba)
from . import *  # noqa: E402, F401, F403

# ── Base de datos — SQLite en memoria ─────────────────────────────────────────
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# Sin router de Saint — la DB de Saint no existe en tests
DATABASE_ROUTERS = []

# ── Cache — sin Redis ─────────────────────────────────────────────────────────
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

# ── Email — capturado en memoria ──────────────────────────────────────────────
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# ── Celery — sincrono en tests ────────────────────────────────────────────────
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# ── Seguridad ─────────────────────────────────────────────────────────────────
SECRET_KEY = "django-insecure-test-key-not-for-production"
DEBUG = True

# Hasher rapido — los tests no validan fortaleza de passwords
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
