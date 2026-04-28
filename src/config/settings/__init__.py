from pathlib import Path

from decouple import Csv, config

# __file__ is  .../GRUPO_RP_API/src/config/settings/__init__.py
# parent.parent.parent.parent  →  .../GRUPO_RP_API/
BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent

SECRET_KEY = config("DJANGO_SECRET_KEY")
DEBUG = config("DJANGO_DEBUG", default=False, cast=bool)
ALLOWED_HOSTS = config("DJANGO_ALLOWED_HOSTS", cast=Csv())
DEMO_MODE = config("DEMO_MODE", default=False, cast=bool)
ACCESS_TOKEN_REQUIRED = config("ACCESS_TOKEN_REQUIRED", default=False, cast=bool)
ACCESS_TOKEN = config("ACCESS_TOKEN", default="")

DJANGO_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "unfold.contrib.inlines",
    "unfold.contrib.import_export",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
]

THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt",
    "django_ratelimit",
    "django_celery_beat",
    "django_celery_results",
    "auditlog",
    "django_fsm",
]

LOCAL_APPS = [
    "apps.core",
    "apps.usuarios",
    "apps.catalogo",
    "apps.operativo.pedidos",
    "apps.saint_sync",
    "apps.reporteria",
    "apps.agente",
    "apps.bancos",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "apps.core.middleware.TunnelTokenMiddleware",
    "apps.core.middleware.DemoModeMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "auditlog.middleware.AuditlogMiddleware",
]

# ── Cloudflare Tunnel / Demo ──────────────────────────────────────────────────
# Lista de orígenes de confianza para CSRF (incluye el wildcard de trycloudflare).
# En producción normal esto se puede dejar vacío o solo con el dominio propio.
CSRF_TRUSTED_ORIGINS = config(
    "CSRF_TRUSTED_ORIGINS",
    default="http://localhost:5173,http://localhost:8000",
    cast=Csv(),
)

ROOT_URLCONF = "config.urls"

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

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config("POSTGRES_DB", default="rp_db"),
        "USER": config("POSTGRES_USER"),
        "PASSWORD": config("POSTGRES_PASSWORD"),
        "HOST": config("POSTGRES_HOST", default="localhost"),
        "PORT": config("POSTGRES_PORT", default=5432, cast=int),
        "CONN_MAX_AGE": 60,
    }
}

CACHES = {
    "default": {
        "BACKEND": config("CACHE_BACKEND", default="django_redis.cache.RedisCache"),
        "LOCATION": config("CACHE_URL", default="redis://redis:6379/1"),
        "TIMEOUT": config("CACHE_TIMEOUT", default=300, cast=int),
        "KEY_PREFIX": config("CACHE_KEY_PREFIX", default="rp_dental"),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SOCKET_CONNECT_TIMEOUT": config("CACHE_CONNECT_TIMEOUT", default=5, cast=int),
            "SOCKET_TIMEOUT": config("CACHE_SOCKET_TIMEOUT", default=5, cast=int),
        },
    }
}

RATELIMIT_USE_CACHE = "default"

if all(
    [
        config("SAINT_DATABASE", default=""),
        config("SAINT_USER", default=""),
        config("SAINT_HOST", default=""),
    ]
):
    DATABASES["saint"] = {
        "ENGINE": "mssql",
        "NAME": config("SAINT_DATABASE"),
        "USER": config("SAINT_USER"),
        "PASSWORD": config("SAINT_PASSWORD"),
        "HOST": config("SAINT_HOST"),
        "PORT": config("SAINT_PORT", default=1433, cast=int),
        "OPTIONS": {
            "driver": "ODBC Driver 18 for SQL Server",
            "extra_params": "TrustServerCertificate=yes",
            "connection_timeout": 10,
        },
    }

DATABASE_ROUTERS = ["apps.catalogo.routers.SaintDatabaseRouter"]
AUTH_USER_MODEL = "usuarios.CustomUser"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

CELERY_BROKER_URL = config("CELERY_BROKER_URL")
CELERY_RESULT_BACKEND = config("CELERY_RESULT_BACKEND", default="django-db")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "America/Bogota"
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
CELERY_TASK_ROUTES = {
    "apps.reporteria.tasks.etl_*": {"queue": "etl"},
    "apps.reporteria.tasks.distribuir_*": {"queue": "notificaciones"},
    "apps.agente.tasks.*": {"queue": "notificaciones"},
    "*": {"queue": "default"},
}

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = config("EMAIL_HOST")
EMAIL_PORT = config("EMAIL_PORT", cast=int)
EMAIL_HOST_USER = config("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD")
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
EMAIL_TIMEOUT = config("EMAIL_TIMEOUT", default=20, cast=int)
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL")
ADMIN_EMAIL = config("ADMIN_EMAIL")
JUAN_CARLOS_EMAIL = config("JUAN_CARLOS_EMAIL", default="")
NOTIFICATIONS_EMAIL_ONLY = config("NOTIFICATIONS_EMAIL_ONLY", default=True, cast=bool)
AGENTE_ENABLE_WHATSAPP = config("AGENTE_ENABLE_WHATSAPP", default=False, cast=bool)

ANTHROPIC_API_KEY = config("ANTHROPIC_API_KEY")
ANTHROPIC_MODEL = config("ANTHROPIC_MODEL", default="claude-sonnet-4-20250514")
ANTHROPIC_MAX_TOKENS = config("ANTHROPIC_MAX_TOKENS", default=1000, cast=int)
ANTHROPIC_TEMPERATURE = config("ANTHROPIC_TEMPERATURE", default=0.2, cast=float)

WHATSAPP_PHONE_ID = config("WHATSAPP_PHONE_ID")
WHATSAPP_TOKEN = config("WHATSAPP_TOKEN")
WHATSAPP_VERIFY_TOKEN = config("WHATSAPP_VERIFY_TOKEN")
JUAN_CARLOS_WHATSAPP = config("JUAN_CARLOS_WHATSAPP")

UMBRAL_CLIENTE_INACTIVO_DIAS = config("UMBRAL_CLIENTE_INACTIVO_DIAS", default=30, cast=int)
UMBRAL_GASTO_SIN_FACTURAR_DIAS = config("UMBRAL_GASTO_SIN_FACTURAR_DIAS", default=7, cast=int)
UMBRAL_CARTERA_CRITICA_PESOS = config("UMBRAL_CARTERA_CRITICA_PESOS", default=20000000, cast=int)
UMBRAL_CAIDA_CIRUGIA_PCT = config("UMBRAL_CAIDA_CIRUGIA_PCT", default=20, cast=int)

ETL_BANCOS_SCHEDULE = config("ETL_BANCOS_SCHEDULE", default="0 4 * * 1-5")
ETL_CARTERA_SCHEDULE = config("ETL_CARTERA_SCHEDULE", default="0 5 * * 1")

MEDIA_ROOT = BASE_DIR / "media"
MEDIA_URL = "/media/"
MEDIA_CLEANUP_DAYS = config("MEDIA_CLEANUP_DAYS", default=7, cast=int)

STATIC_ROOT = BASE_DIR / "staticfiles"
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]

TIME_ZONE = "America/Bogota"
USE_I18N = True
USE_TZ = True
LANGUAGE_CODE = config("LANGUAGE_CODE", default="es")
LANGUAGES = [
    ("es", "Espanol"),
]

LOGIN_URL = "/admin/login/"
LOGIN_REDIRECT_URL = "/admin/"
LOGOUT_REDIRECT_URL = "/admin/login/"

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": __import__("datetime").timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": __import__("datetime").timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": False,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "AUTH_COOKIE": "refresh_token",
    "AUTH_ACCESS_COOKIE": "access_token",
    "AUTH_COOKIE_HTTP_ONLY": True,
    "AUTH_COOKIE_SAMESITE": "Lax",
}


def _site_logo(_request):
    return f"{STATIC_URL}branding/grupo-rp-noback.png"


agente_items = [
    {
        "title": "Chat con Asistente",
        "icon": "smart_toy",
        "link": "/admin/agente/chat/",
    },
    {
        "title": "Historial mensajes",
        "icon": "forum",
        "link": "admin:agente_mensajeagente_changelist",
    },
]

if AGENTE_ENABLE_WHATSAPP:
    agente_items.append(
        {
            "title": "Webhook WhatsApp",
            "icon": "mark_chat_unread",
            "link": "/webhooks/wa/",
        }
    )

UNFOLD = {
    "SITE_TITLE": "Grupo RP",
    "SITE_HEADER": "RP - Sistema Operativo",
    "SITE_SUBHEADER": "Grupo RP - Operaciones",
    "SITE_URL": "/",
    "SITE_SYMBOL": "medical_services",
    "SITE_LOGO": _site_logo,
    "SITE_ICON": _site_logo,
    "STYLES": [
        lambda request: f"{STATIC_URL}css/admin_custom.css",
    ],
    "COLORS": {
        "primary": {
            "50": "239 248 255",
            "100": "224 242 254",
            "200": "186 230 253",
            "300": "125 211 252",
            "400": "56 189 248",
            "500": "14 165 233",
            "600": "2 132 199",
            "700": "3 105 161",
            "800": "7 89 133",
            "900": "12 74 110",
            "950": "8 47 73",
        }
    },
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": False,
        "navigation": [
            {
                "title": "Operativo",
                "separator": True,
                "items": [
                    {
                        "title": "Pedidos",
                        "icon": "assignment",
                        "link": "admin:pedidos_pedido_changelist",
                    },
                    {
                        "title": "Instituciones",
                        "icon": "local_hospital",
                        "link": "admin:catalogo_institucion_changelist",
                    },
                    {
                        "title": "Instrumentadores",
                        "icon": "medical_services",
                        "link": "admin:catalogo_instrumentador_changelist",
                    },
                ],
            },
            {
                "title": "Reporteria",
                "separator": True,
                "items": [
                    {
                        "title": "Reporte de bancos",
                        "icon": "account_balance",
                        "link": "admin:reporteria_snapbancos_changelist",
                    },
                    {
                        "title": "Reporte de cartera",
                        "icon": "receipt_long",
                        "link": "admin:reporteria_snapcartera_changelist",
                    },
                    {
                        "title": "Historial de envios",
                        "icon": "send",
                        "link": "admin:reporteria_logenvio_changelist",
                    },
                    {
                        "title": "Estado de sincronizacion",
                        "icon": "sync",
                        "link": "admin:reporteria_metasincronizacion_changelist",
                    },
                ],
            },
            {
                "title": "Agente IA",
                "separator": True,
                "items": agente_items,
            },
            {
                "title": "Configuracion",
                "separator": True,
                "items": [
                    {
                        "title": "Usuarios",
                        "icon": "group",
                        "link": "admin:usuarios_customuser_changelist",
                    },
                    {
                        "title": "Sedes y ciudades",
                        "icon": "location_city",
                        "link": "admin:catalogo_sede_changelist",
                    },
                    {
                        "title": "Motivos de cancelacion",
                        "icon": "rule",
                        "link": "admin:pedidos_motivocancelacion_changelist",
                    },
                    {
                        "title": "Destinatarios de reportes",
                        "icon": "contact_mail",
                        "link": "admin:reporteria_destinatarioreporte_changelist",
                    },
                    {
                        "title": "Destinatario principal IA",
                        "icon": "alternate_email",
                        "link": "admin:agente_configuracionagente_changelist",
                    },
                    {
                        "title": "Programacion automatica",
                        "icon": "schedule",
                        "link": "admin:django_celery_beat_periodictask_changelist",
                    },
                ],
            },
        ],
    },
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.usuarios.authentication.CookieJWTAuthentication",
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
}

AUDITLOG_INCLUDE_ALL_MODELS = False
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

if not DEBUG:
    (BASE_DIR / "logs").mkdir(parents=True, exist_ok=True)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # En modo túnel (Cloudflare → Vite → Django) el header X-Forwarded-Proto
    # no llega al backend porque Vite abre una nueva conexión HTTP.
    # Poner SECURE_SSL_REDIRECT=False en .env cuando se usa cloudflared.
    SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=False, cast=bool)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = config("SECURE_HSTS_SECONDS", default=31536000, cast=int)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "verbose": {
                "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
            }
        },
        "handlers": {
            "file": {
                "level": "INFO",
                "class": "logging.FileHandler",
                "filename": str(BASE_DIR / "logs" / "rp_dental.log"),
                "formatter": "verbose",
            }
        },
        "loggers": {
            "django": {
                "handlers": ["file"],
                "level": "INFO",
                "propagate": True,
            }
        },
    }
