"""
ETLSaldoFavor — copia anticipos (TipoCxc='50', Saldo>0) de SAACXC → SnapSaldoFavor.

TipoCxc='50' = anticipos/adelantos en este Saint (confirmado con exploración directa).
TipoCxc='10' = facturas normales (cartera), '20' = notas crédito (no anticipos).

Granularidad: un registro por (fecha_corte, cliente_nit).
La agregación (COUNT, SUM) se realiza en SQL Server para no traer filas
individuales a Python. Se ejecuta nightly con VPN; lectura diurna desde
SnapSaldoFavor sin VPN.
"""
import logging
from datetime import date

from django.utils import timezone

from apps.reporteria.etl.base import ETLBase
from apps.reporteria.models import SnapSaldoFavor

logger = logging.getLogger(__name__)


class ETLSaldoFavor(ETLBase):
    pipeline_nombre = "etl_saldo_favor"

    def ejecutar(self, fecha_hasta: date | None = None):
        from apps.reporteria.api_views import (
            _db_cartera, _safe_db_name, _saint_connect,
        )
        fecha_hasta = fecha_hasta or timezone.localdate()

        self.iniciar()
        try:
            db = _db_cartera(fecha_hasta)
            db_safe = _safe_db_name(db)

            # La agregación ocurre en SQL Server: COUNT + SUM por NIT.
            # TipoCxc='50' identifica adelantos/anticipos en Saint (confirmado directamente en SAACXC).
            sql = """
            SELECT
                ISNULL(RTRIM(CL.ID3), '')  AS cliente_nit,
                ISNULL(CL.Descrip,   '')   AS cliente_nombre,
                COUNT(TR.NumeroD)           AS num_documentos,
                SUM(TR.Saldo)              AS total_saldo_favor
            FROM [{db}].dbo.SAACXC TR
            JOIN [{db}].dbo.SACLIE CL ON TR.CodClie = CL.CodClie
            WHERE TR.TipoCxc = '50'
              AND TR.Saldo    > 0
              AND ISNULL(RTRIM(CL.ID3), '') != ''
            GROUP BY CL.ID3, CL.Descrip
            ORDER BY SUM(TR.Saldo) DESC
            """.format(db=db_safe)

            conn = _saint_connect(db)
            try:
                cursor = conn.cursor()
                cursor.execute(sql)
                rows = cursor.fetchall()
            finally:
                conn.close()

            if not rows:
                logger.info("ETLSaldoFavor: sin adelantos para %s", fecha_hasta)
                self.completar(0, self.checksum("empty"))
                return True

            SnapSaldoFavor.objects.filter(fecha_corte=fecha_hasta).delete()

            bulk = [
                SnapSaldoFavor(
                    fecha_corte       = fecha_hasta,
                    cliente_nit       = row.cliente_nit.strip(),
                    cliente_nombre    = (row.cliente_nombre or '').strip(),
                    num_documentos    = int(row.num_documentos or 0),
                    total_saldo_favor = row.total_saldo_favor or 0,
                )
                for row in rows
            ]

            SnapSaldoFavor.objects.bulk_create(bulk, ignore_conflicts=True)
            self.completar(len(bulk), self.checksum(str(fecha_hasta)))
            logger.info("ETLSaldoFavor: %d clientes con saldo a favor para %s", len(bulk), fecha_hasta)
            return True

        except Exception as exc:
            self.fallar(exc)
            return False
