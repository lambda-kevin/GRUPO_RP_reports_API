import hashlib

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from apps.reporteria.models import MetaSincronizacion


class ETLBase:
    pipeline_nombre = "etl_base"

    def __init__(self):
        self.meta, _ = MetaSincronizacion.objects.get_or_create(pipeline_nombre=self.pipeline_nombre)

    def checksum(self, raw):
        return hashlib.sha256(str(raw).encode("utf-8")).hexdigest()

    def iniciar(self):
        self.meta.estado = "corriendo"
        self.meta.error_detalle = ""
        self.meta.save(update_fields=["estado", "error_detalle"])

    def completar(self, registros, checksum):
        self.meta.estado = "ok"
        self.meta.ultima_ejecucion_ok = timezone.now()
        self.meta.registros_procesados = registros
        self.meta.ultimo_checksum = checksum
        self.meta.save(
            update_fields=["estado", "ultima_ejecucion_ok", "registros_procesados", "ultimo_checksum"]
        )

    def fallar(self, error):
        self.meta.estado = "error"
        self.meta.error_detalle = str(error)
        self.meta.save(update_fields=["estado", "error_detalle"])
        send_mail(
            subject=f"Fallo ETL: {self.pipeline_nombre}",
            message=f"Se presento un fallo en {self.pipeline_nombre}: {error}",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[settings.ADMIN_EMAIL],
            fail_silently=True,
        )

    def rollback(self):
        self.meta.estado = "pendiente"
        self.meta.save(update_fields=["estado"])

    def validar_alerta_emergencia(self):
        limite = timezone.now().replace(hour=7, minute=30, second=0, microsecond=0)
        if self.pipeline_nombre == "etl_bancos" and timezone.now() > limite and self.meta.estado != "ok":
            send_mail(
                subject="ALERTA ETL BANCOS",
                message="El ETL de bancos no se completo exitosamente antes de las 7:30 AM.",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[settings.ADMIN_EMAIL],
                fail_silently=True,
            )