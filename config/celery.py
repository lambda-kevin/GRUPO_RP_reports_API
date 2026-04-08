import os

from celery import Celery
from decouple import config

os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    config("DJANGO_SETTINGS_MODULE", default="config.settings"),
)

app = Celery("rp_dental")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
