import os

from celery import Celery
from celery.schedules import crontab
from decouple import config

os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    config("DJANGO_SETTINGS_MODULE", default="config.settings"),
)

app = Celery("rp_dental")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


def _parse_crontab(expr: str) -> crontab:
    """Convierte un string crontab '0 4 * * 1-5' en un objeto crontab de Celery."""
    minute, hour, dom, month, dow = expr.strip().split()
    return crontab(
        minute=minute,
        hour=hour,
        day_of_month=dom,
        month_of_year=month,
        day_of_week=dow,
    )


app.conf.beat_schedule = {
    # ETL bancos: lunes a viernes a las 4:00 AM (configurable vía ETL_BANCOS_SCHEDULE)
    "etl-bancos-programado": {
        "task": "apps.reporteria.tasks.etl_bancos",
        "schedule": _parse_crontab(config("ETL_BANCOS_SCHEDULE", default="0 4 * * 1-5")),
        "options": {"queue": "etl"},
    },
    # ETL cartera: lunes a las 5:00 AM (configurable vía ETL_CARTERA_SCHEDULE)
    "etl-cartera-programado": {
        "task": "apps.reporteria.tasks.etl_cartera",
        "schedule": _parse_crontab(config("ETL_CARTERA_SCHEDULE", default="0 5 * * 1")),
        "options": {"queue": "etl"},
    },
    # Refresco de cartera durante horario laboral: 6h, 10h, 14h, 18h de L-V
    "etl-cartera-refresh": {
        "task": "apps.reporteria.tasks.etl_cartera",
        "schedule": crontab(minute=0, hour="6,10,14,18", day_of_week="1-5"),
        "options": {"queue": "etl"},
    },
    # Reporte diario de cartera por correo: 7:50 AM hora Colombia (L-V)
    "reporte-cartera-diario-750am": {
        "task": "apps.reporteria.tasks.generar_reporte_cartera",
        "schedule": crontab(minute=50, hour=7, day_of_week="1-5"),
        "options": {"queue": "default"},
    },
    # ETL cartera por línea: L-V a las 5:30 AM (después de etl_cartera)
    "etl-cartera-lineas-programado": {
        "task": "apps.reporteria.tasks.etl_cartera_lineas",
        "schedule": _parse_crontab(config("ETL_CARTERA_LINEAS_SCHEDULE", default="30 5 * * 1-5")),
        "options": {"queue": "etl"},
    },
    # Refresco de líneas durante horario laboral: 6h, 10h, 14h, 18h de L-V
    "etl-cartera-lineas-refresh": {
        "task": "apps.reporteria.tasks.etl_cartera_lineas",
        "schedule": crontab(minute=30, hour="6,10,14,18", day_of_week="1-5"),
        "options": {"queue": "etl"},
    },
    # ETL tesorería: L-V a las 3:30 AM (antes de bancos y cartera)
    "etl-tesoreria-programado": {
        "task": "apps.reporteria.tasks.etl_tesoreria",
        "schedule": _parse_crontab(config("ETL_TESORERIA_SCHEDULE", default="30 3 * * 1-5")),
        "options": {"queue": "etl"},
    },
    # ETL facturas (abiertas): L-V a las 6:00 AM (después de cartera)
    "etl-facturas-programado": {
        "task": "apps.reporteria.tasks.etl_facturas",
        "schedule": _parse_crontab(config("ETL_FACTURAS_SCHEDULE", default="0 6 * * 1-5")),
        "options": {"queue": "etl"},
    },
    # Refresco de facturas durante horario laboral: 10h, 14h, 18h de L-V
    "etl-facturas-refresh": {
        "task": "apps.reporteria.tasks.etl_facturas",
        "schedule": crontab(minute=0, hour="10,14,18", day_of_week="1-5"),
        "options": {"queue": "etl"},
    },
    # ETL saldo a favor (TipoCxc='41'): L-V a las 6:15 AM (después de facturas)
    "etl-saldo-favor-programado": {
        "task": "apps.reporteria.tasks.etl_saldo_favor",
        "schedule": _parse_crontab(config("ETL_SALDO_FAVOR_SCHEDULE", default="15 6 * * 1-5")),
        "options": {"queue": "etl"},
    },
    # Refresco de saldo a favor durante horario laboral: 10h, 14h, 18h de L-V
    "etl-saldo-favor-refresh": {
        "task": "apps.reporteria.tasks.etl_saldo_favor",
        "schedule": crontab(minute=15, hour="10,14,18", day_of_week="1-5"),
        "options": {"queue": "etl"},
    },
    # ETL asesores (SACLIE_01): L-V a las 6:30 AM — cambia poco, solo nightly
    "etl-asesor-programado": {
        "task": "apps.reporteria.tasks.etl_asesor",
        "schedule": _parse_crontab(config("ETL_ASESOR_SCHEDULE", default="30 6 * * 1-5")),
        "options": {"queue": "etl"},
    },
}
