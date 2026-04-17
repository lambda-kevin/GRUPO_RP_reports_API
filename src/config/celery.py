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
}
