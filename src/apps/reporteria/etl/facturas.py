"""
ETLFacturas — copia SAACXC (facturas abiertas, saldo > 0) -> SnapFactura (PostgreSQL).

Granularidad: un registro por factura (fecha_corte, cliente_nit, num_doc).
Se ejecuta nightly vía VPN. Lectura diurna desde SnapFactura sin VPN.
"""
import logging
from datetime import date

from django.utils import timezone

from apps.reporteria.etl.base import ETLBase
from apps.reporteria.models import SnapFactura

logger = logging.getLogger(__name__)


class ETLFacturas(ETLBase):
    pipeline_nombre = "etl_facturas"

    def ejecutar(self, fecha_hasta: date | None = None):
        from apps.reporteria.api_views import (
            _db_cartera, _safe_db_name, _doc_column_saacxc, _safe_ident, _saint_connect,
        )
        fecha_hasta = fecha_hasta or timezone.localdate()

        self.iniciar()
        try:
            db = _db_cartera(fecha_hasta)
            db_safe = _safe_db_name(db)
            doc_col = _safe_ident(_doc_column_saacxc(db))

            sql = """
            SELECT
                ISNULL(RTRIM(CL.ID3), '')    AS cliente_nit,
                ISNULL(CL.Descrip, '')        AS cliente_nombre,
                TR.{doc_col}                  AS num_doc,
                TR.FechaE                     AS fecha_emision,
                TR.FechaV                     AS fecha_vencimiento,
                TR.Saldo                      AS saldo,
                ISNULL(VD.Descrip, 'Sin Linea') AS vendedor
            FROM [{db}].dbo.SAACXC TR
            JOIN  [{db}].dbo.SACLIE CL ON TR.CodClie = CL.CodClie
            LEFT JOIN [{db}].dbo.SAVEND VD ON TR.CodVend = VD.CodVend
            WHERE TR.TipoCxc = '10'
              AND TR.Saldo   > 0
              AND ISNULL(RTRIM(CL.ID3), '') != ''
            """.format(db=db_safe, doc_col=doc_col)

            conn = _saint_connect(db)
            try:
                cursor = conn.cursor()
                cursor.execute(sql)
                rows = cursor.fetchall()
            finally:
                conn.close()

            if not rows:
                self.completar(0, self.checksum("empty"))
                return True

            SnapFactura.objects.filter(fecha_corte=fecha_hasta).delete()

            bulk = []
            for row in rows:
                nit = (row.cliente_nit or '').strip()
                if not nit:
                    continue
                bulk.append(SnapFactura(
                    fecha_corte      = fecha_hasta,
                    cliente_nit      = nit,
                    cliente_nombre   = (row.cliente_nombre or '').strip(),
                    num_doc          = str(row.num_doc or '').strip(),
                    fecha_emision    = row.fecha_emision,
                    fecha_vencimiento = row.fecha_vencimiento,
                    saldo            = row.saldo or 0,
                    vendedor         = (row.vendedor or 'Sin Linea').strip(),
                ))

            SnapFactura.objects.bulk_create(bulk, ignore_conflicts=True)
            self.completar(len(bulk), self.checksum(str(fecha_hasta)))
            logger.info("ETLFacturas: %d facturas para %s", len(bulk), fecha_hasta)
            return True

        except Exception as exc:
            self.fallar(exc)
            return False
