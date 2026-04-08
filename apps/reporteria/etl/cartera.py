from datetime import timedelta

import pandas as pd
from django.utils import timezone

from apps.catalogo.saint_models import SaintCartera
from apps.reporteria.models import SnapCartera

from .base import ETLBase


class ETLCartera(ETLBase):
    pipeline_nombre = "etl_cartera"

    def extraer(self):
        fecha = timezone.localdate() - timedelta(days=1)
        data = list(
            SaintCartera.objects.using("saint")
            .filter(fecha_corte=fecha)
            .values(
                "cliente_nit",
                "cliente_nombre",
                "vigente",
                "dias_1_30",
                "dias_31_60",
                "dias_61_90",
                "dias_91_180",
                "mas_180_dias",
                "total_deuda",
                "ultima_factura",
            )
        )
        return pd.DataFrame(data), fecha

    def cargar(self, df, fecha_corte):
        total = 0
        for row in df.to_dict("records"):
            SnapCartera.objects.update_or_create(
                fecha_corte=fecha_corte,
                cliente_nit=row["cliente_nit"],
                defaults={
                    "cliente_nombre": row["cliente_nombre"],
                    "vigente": row["vigente"],
                    "dias_1_30": row["dias_1_30"],
                    "dias_31_60": row["dias_31_60"],
                    "dias_61_90": row["dias_61_90"],
                    "dias_91_180": row["dias_91_180"],
                    "mas_180_dias": row["mas_180_dias"],
                    "total_deuda": row["total_deuda"],
                    "ultima_factura": row["ultima_factura"],
                },
            )
            total += 1
        return total

    def ejecutar(self):
        self.iniciar()
        try:
            df, fecha_corte = self.extraer()
            registros = self.cargar(df, fecha_corte)
            self.completar(registros=registros, checksum=self.checksum(df.to_dict()))
            return True
        except Exception as exc:
            self.rollback()
            self.fallar(exc)
            return False