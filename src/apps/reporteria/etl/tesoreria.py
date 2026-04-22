"""
ETLTesoreria — copia SAACXP + SAFACT de Saint → SnapTesoreria (PostgreSQL).

Ejecutar vía Celery (etl_tesoreria task) o:
    python manage.py etl_tesoreria [--anio 2026]

Combinaciones pre-generadas por año:
  (año, mes=None, todos)       ← dashboard año completo, sin filtro tipo
  (año, mes=None, bancario)    ← idem, solo compromisos bancarios
  (año, mes=None, proveedores) ← idem, solo proveedores comerciales
  (año, mes=M,    todos)       ← mes actual, sin filtro tipo
"""
import logging

from django.utils import timezone

from apps.reporteria.etl.base import ETLBase
from apps.reporteria.models import SnapTesoreria

logger = logging.getLogger(__name__)

_TIPOS = ("todos", "bancario", "proveedores")


class ETLTesoreria(ETLBase):
    pipeline_nombre = "etl_tesoreria"

    def ejecutar(self, anio=None):
        anio = anio or timezone.localdate().year
        mes_actual = timezone.localdate().month

        self.iniciar()
        try:
            from apps.reporteria.api_views import _consultar_tesoreria_dashboard

            combinaciones = [
                (anio, None, tipo) for tipo in _TIPOS
            ] + [
                (anio, mes_actual, "todos"),
            ]

            registros = 0
            errores = []
            for año, mes, tipo in combinaciones:
                try:
                    datos = _consultar_tesoreria_dashboard(año, mes, tipo)
                    SnapTesoreria.objects.update_or_create(
                        año=año,
                        mes=mes,
                        tipo_proveedor=tipo,
                        defaults={"datos_json": datos},
                    )
                    registros += 1
                    logger.info(
                        "SnapTesoreria guardado: año=%s mes=%s tipo=%s", año, mes, tipo
                    )
                except Exception as exc:
                    errores.append(f"año={año} mes={mes} tipo={tipo}: {exc}")
                    logger.error("ETLTesoreria fallo combinacion: %s", exc)

            if errores and registros == 0:
                raise RuntimeError("; ".join(errores))

            self.completar(registros, self.checksum(f"{anio}:{mes_actual}"))
            return True
        except Exception as exc:
            self.fallar(exc)
            return False
