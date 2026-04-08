from datetime import timedelta
from decimal import Decimal

import pandas as pd
from django.db.models import Sum
from django.utils import timezone

from apps.catalogo.saint_models import SaintCliente, SaintMovimientoBanco
from apps.reporteria.models import SnapBancos

from .base import ETLBase


class ETLBancos(ETLBase):
    pipeline_nombre = "etl_bancos"

    def extraer(self):
        fecha = timezone.localdate() - timedelta(days=1)
        catalogo_bancos = list(
            SaintMovimientoBanco.objects.using("saint")
            .exclude(banco__isnull=True)
            .exclude(banco="")
            .values_list("banco", flat=True)
            .distinct()
        )
        data = list(
            SaintMovimientoBanco.objects.using("saint").filter(fecha=fecha).values("banco", "monto", "cliente_nit")
        )
        return pd.DataFrame(data), fecha, catalogo_bancos

    def transformar(self, df):
        if df.empty:
            return pd.DataFrame()
        clientes_map = dict(SaintCliente.objects.using("saint").values_list("nit", "nombre"))
        df["cliente_nit"] = df["cliente_nit"].fillna("").astype(str)
        df["cliente_nombre"] = df["cliente_nit"].map(clientes_map).fillna("")
        df["es_identificado"] = df["cliente_nombre"].astype(bool)
        return df

    def validar_cuadre(self, fecha_corte, banco, total_df):
        total_saint = (
            SaintMovimientoBanco.objects.using("saint")
            .filter(fecha=fecha_corte, banco=banco)
            .aggregate(total=Sum("monto"))
            .get("total")
            or Decimal("0")
        )
        return total_df != total_saint

    def cargar(self, df, fecha_corte, catalogo_bancos):
        bancos_objetivo = set(catalogo_bancos)
        if not df.empty:
            bancos_objetivo.update(df["banco"].dropna().astype(str).tolist())
        if not bancos_objetivo:
            return 0

        total = 0
        for banco in sorted(bancos_objetivo):
            banco_df = df[df["banco"] == banco] if not df.empty else pd.DataFrame()
            identificados_df = banco_df[banco_df["es_identificado"]]
            no_identificados_df = banco_df[~banco_df["es_identificado"]]
            detalle = [
                {
                    "cliente_nit": row.cliente_nit,
                    "cliente_nombre": row.cliente_nombre,
                    "monto": float(row.monto),
                }
                for row in identificados_df.itertuples(index=False)
            ]
            total_ingresos = Decimal(str(banco_df["monto"].sum())) if not banco_df.empty else Decimal("0")
            identificados_total = (
                Decimal(str(identificados_df["monto"].sum())) if not identificados_df.empty else Decimal("0")
            )
            no_identificados_total = (
                Decimal(str(no_identificados_df["monto"].sum())) if not no_identificados_df.empty else Decimal("0")
            )
            flag_cuadre = self.validar_cuadre(fecha_corte, banco, total_ingresos)

            SnapBancos.objects.update_or_create(
                fecha_corte=fecha_corte,
                banco=banco,
                defaults={
                    "total_ingresos": total_ingresos,
                    "identificados": identificados_total,
                    "no_identificados": no_identificados_total,
                    "cant_transacciones": len(banco_df),
                    "detalle_json": detalle,
                    "flag_cuadre": flag_cuadre,
                },
            )
            total += len(banco_df)
        return total

    def ejecutar(self):
        self.iniciar()
        try:
            df, fecha_corte, catalogo_bancos = self.extraer()
            df_transformado = self.transformar(df)
            registros = self.cargar(df_transformado, fecha_corte, catalogo_bancos=catalogo_bancos)
            self.completar(registros=registros, checksum=self.checksum(df_transformado.to_dict()))
            self.validar_alerta_emergencia()
            return True
        except Exception as exc:
            self.rollback()
            self.fallar(exc)
            return False