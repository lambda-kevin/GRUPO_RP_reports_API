"""
ETLAsesor — copia la asignación asesor→cliente desde SACLIE_01 → SnapAsesor.

SACLIE_01 tiene dos columnas de asesor por cliente:
  Asesor_C_Maxilo     — asesor para la línea Maxilo
  Asesor_C_Ortopedia  — asesor para la línea Ortopedia

Solo se copian registros con al menos un asesor asignado.
Los nombres se normalizan: UPPERCASE, sin sufijos entre paréntesis.
"""
import logging
from datetime import date

from django.utils import timezone

from apps.reporteria.etl.base import ETLBase
from apps.reporteria.models import SnapAsesor

logger = logging.getLogger(__name__)


def _norm(name: str) -> str:
    """UPPERCASE + recorta texto entre paréntesis + strip."""
    n = (name or '').strip()
    if '(' in n:
        n = n[:n.index('(')].strip()
    return n.upper()[:100]


class ETLAsesor(ETLBase):
    pipeline_nombre = "etl_asesor"

    def ejecutar(self, fecha_hasta: date | None = None):
        from apps.reporteria.api_views import (
            _db_cartera, _safe_db_name, _saint_connect,
        )
        fecha_hasta = fecha_hasta or timezone.localdate()

        self.iniciar()
        try:
            db = _db_cartera(fecha_hasta)
            db_safe = _safe_db_name(db)

            sql = """
            SELECT
                ISNULL(RTRIM(CL.ID3),            '')  AS cliente_nit,
                ISNULL(CL.Descrip,               '')  AS cliente_nombre,
                ISNULL(RTRIM(S1.Asesor_C_Maxilo),    '') AS asesor_maxilo,
                ISNULL(RTRIM(S1.Asesor_C_Ortopedia), '') AS asesor_ortopedia
            FROM [{db}].dbo.SACLIE_01 S1
            JOIN [{db}].dbo.SACLIE    CL ON S1.CodClie = CL.CodClie
            WHERE ISNULL(RTRIM(CL.ID3), '') != ''
              AND (
                ISNULL(RTRIM(S1.Asesor_C_Maxilo),    '') != ''
                OR
                ISNULL(RTRIM(S1.Asesor_C_Ortopedia), '') != ''
              )
            ORDER BY CL.Descrip
            """.format(db=db_safe)

            conn = _saint_connect(db)
            try:
                cursor = conn.cursor()
                cursor.execute(sql)
                rows = cursor.fetchall()
            finally:
                conn.close()

            if not rows:
                logger.info("ETLAsesor: sin registros para %s", fecha_hasta)
                self.completar(0, self.checksum("empty"))
                return True

            SnapAsesor.objects.filter(fecha_corte=fecha_hasta).delete()

            bulk = [
                SnapAsesor(
                    fecha_corte      = fecha_hasta,
                    cliente_nit      = row.cliente_nit.strip(),
                    cliente_nombre   = (row.cliente_nombre or '').strip(),
                    asesor_maxilo    = _norm(row.asesor_maxilo),
                    asesor_ortopedia = _norm(row.asesor_ortopedia),
                )
                for row in rows
            ]

            SnapAsesor.objects.bulk_create(bulk, ignore_conflicts=True)
            self.completar(len(bulk), self.checksum(str(fecha_hasta)))
            logger.info("ETLAsesor: %d clientes con asesor para %s", len(bulk), fecha_hasta)
            return True

        except Exception as exc:
            self.fallar(exc)
            return False
