"""
ETLCarteraLineas — copia SAACXC (por TR.CodVend) → SnapCarteraLinea (PostgreSQL).

Granularidad: un registro por (fecha_corte, cliente_nit, cod_vend).
Fuente: _consultar_cartera_saint (misma SQL que CarteraComercialView).
Se ejecuta después del ETL de cartera consolidada (etl_cartera).
"""
import logging
from datetime import date

from django.utils import timezone

from apps.reporteria.etl.base import ETLBase
from apps.reporteria.models import SnapCarteraLinea

logger = logging.getLogger(__name__)


class ETLCarteraLineas(ETLBase):
    pipeline_nombre = "etl_cartera_lineas"

    def ejecutar(self, fecha_hasta: date | None = None, fecha_desde: date | None = None):
        from datetime import date as date_cls, timedelta
        fecha_hasta = fecha_hasta or timezone.localdate()
        fecha_desde = fecha_desde or date_cls(2000, 1, 1)

        self.iniciar()
        try:
            from apps.reporteria.api_views import _consultar_cartera_saint
            registros_raw = _consultar_cartera_saint(fecha_hasta, fecha_desde)

            if not registros_raw:
                self.completar(0, self.checksum("empty"))
                return True

            SnapCarteraLinea.objects.filter(fecha_corte=fecha_hasta).delete()

            bulk = []
            for r in registros_raw:
                bulk.append(SnapCarteraLinea(
                    fecha_corte    = fecha_hasta,
                    cliente_nit    = (r.get("cliente_nit") or "").strip(),
                    cliente_nombre = (r.get("cliente_nombre") or "").strip(),
                    cod_vend       = (r.get("cod_vend") or "").strip(),
                    vendedor       = (r.get("vendedor") or "Sin Línea").strip(),
                    linea          = (r.get("linea") or "").strip(),
                    ciudad         = (r.get("ciudad") or "").strip(),
                    convenio       = (r.get("convenio") or "").strip(),
                    vigente        = r.get("vigente") or 0,
                    dias_1_30      = r.get("dias_1_30") or 0,
                    dias_31_60     = r.get("dias_31_60") or 0,
                    dias_61_90     = r.get("dias_61_90") or 0,
                    dias_91_180    = r.get("dias_91_180") or 0,
                    mas_180_dias   = r.get("mas_180_dias") or 0,
                    total_deuda    = r.get("total_deuda") or 0,
                    dias_mora_max  = int(r.get("dias_mora_max") or 0),
                ))

            SnapCarteraLinea.objects.bulk_create(bulk, ignore_conflicts=True)
            self.completar(len(bulk), self.checksum(str(fecha_hasta)))
            logger.info("ETLCarteraLineas: %d registros para %s", len(bulk), fecha_hasta)
            return True
        except Exception as exc:
            self.fallar(exc)
            return False
