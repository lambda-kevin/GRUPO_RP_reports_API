from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connections, transaction
from django.utils import timezone

from apps.operativo.pedidos.models import EstadoPedido, Pedido
from apps.reporteria.models import SnapCartera
from apps.saint_sync.models import (
    AuditLogSync,
    CarteraPareto,
    EstadoIdentificacion,
    GastoNoFacturado,
    StagingCliente,
    StagingFactura,
    StagingMovimiento,
)
from apps.saint_sync.tasks import generar_excel_ingresos_diario
from apps.saint_sync.utils import retry_saint_connection

class Command(BaseCommand):
    help = "Sincroniza Saint (HU-01 a HU-13): staging, calidad, recaudo, cartera y alertas base."

    def _calcular_fecha_limite_sync(self, fecha_corte):
        initial_days = int(getattr(settings, "SAINT_SYNC_INITIAL_LOOKBACK_DAYS", 120))
        overlap_days = int(getattr(settings, "SAINT_SYNC_OVERLAP_DAYS", 2))

        fallback = fecha_corte - timedelta(days=initial_days)
        ultimo_ok = (
            AuditLogSync.objects.filter(status="Exito", end_time__isnull=False)
            .order_by("-end_time")
            .first()
        )
        if not ultimo_ok:
            return fallback

        inicio_incremental = ultimo_ok.end_time.date() - timedelta(days=overlap_days)
        if inicio_incremental < fallback:
            return fallback
        return inicio_incremental

    def _safe_identifier(self, value):
        texto = str(value or "").strip()
        if not texto:
            raise ValueError("Identificador SQL vacio.")
        if not all(c.isalnum() or c == "_" for c in texto):
            raise ValueError(f"Identificador SQL invalido: {texto}")
        return texto

    def _safe_select(self, cursor, query, params=None):
        texto = " ".join(query.strip().split()).upper()
        if not texto.startswith("SELECT"):
            raise ValueError("La conexion saint_read solo permite consultas SELECT.")
        cursor.execute(query, params or [])
        return cursor.fetchall()

    def _table_exists(self, cursor, db_name, table_name):
        rows = self._safe_select(
            cursor,
            f"""
            SELECT 1
            FROM {db_name}.INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA='dbo' AND TABLE_NAME=%s
            """,
            [table_name],
        )
        return bool(rows)

    def _normalizar_texto(self, valor):
        if valor is None:
            return ""
        return str(valor).strip().upper()

    def _normalizar_monto(self, valor):
        if valor is None or valor == "":
            return Decimal("0.00")
        numero = Decimal(str(valor))
        return numero.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def _normalizar_fecha(self, valor):
        if valor is None:
            return None
        if isinstance(valor, datetime):
            return valor.date()
        if isinstance(valor, date):
            return valor
        texto = str(valor).strip()
        formatos = ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y"]
        for fmt in formatos:
            try:
                return datetime.strptime(texto, fmt).date()
            except ValueError:
                continue
        return None

    def _extraer_clientes(self, cursor):
        rows = self._safe_select(
            cursor,
            "SELECT CodClie, Descrip, ID3 FROM EnterpriseAdmin_RP.dbo.SACLIE WITH (NOLOCK)",
        )
        modelos = []
        descartados = 0
        for cod, nombre, nit in rows:
            cod_cliente = self._normalizar_texto(cod)
            if not cod_cliente:
                descartados += 1
                continue
            modelos.append(
                StagingCliente(
                    cod_cliente=cod_cliente,
                    nombre=self._normalizar_texto(nombre),
                    nit=self._normalizar_texto(nit),
                )
            )
        with transaction.atomic(using="default"):
            StagingCliente.objects.all().delete()
            StagingCliente.objects.bulk_create(modelos, batch_size=1000)
        return {
            "procesados": len(modelos),
            "descartados": descartados,
            "clientes": {m.cod_cliente for m in modelos},
        }

    def _extraer_facturas(self, cursor, fecha_limite):
        rows = self._safe_select(
            cursor,
            """
            SELECT NumeroD, CodClie, Monto, FechaE, TipoFac
            FROM EnterpriseAdmin_RP.dbo.SAFACT WITH (NOLOCK)
            WHERE FechaE >= %s
            """,
            [fecha_limite],
        )
        modelos = []
        descartados = 0
        for numerod, cod_cliente, monto, fecha, tipofac in rows:
            numero_doc = self._normalizar_texto(numerod)
            monto_norm = self._normalizar_monto(monto)
            fecha_norm = self._normalizar_fecha(fecha)
            if not numero_doc or fecha_norm is None or monto_norm < 0:
                descartados += 1
                continue
            modelos.append(
                StagingFactura(
                    numerod=numero_doc,
                    cod_cliente=self._normalizar_texto(cod_cliente),
                    monto=monto_norm,
                    fecha=fecha_norm,
                    tipofac=self._normalizar_texto(tipofac)[:1],
                )
            )

        with transaction.atomic(using="default"):
            StagingFactura.objects.filter(fecha__gte=fecha_limite).delete()
            StagingFactura.objects.bulk_create(modelos, batch_size=1000)

        return {"procesados": len(modelos), "descartados": descartados}

    def _resolver_tabla_samov(self, cursor):
        for db_name in ["PFVC", "EnterpriseContabDB"]:
            for table_name in ["SAMOV", "SBTRAN"]:
                if self._table_exists(cursor, db_name, table_name):
                    return db_name, table_name
        raise RuntimeError("No se encontro SAMOV/SBTRAN en PFVC ni EnterpriseContabDB.")

    def _extraer_cirugias_saint(self, cursor, fecha_tope):
        source_from_settings = (getattr(settings, "SAINT_SURGERY_SOURCE", "") or "").strip()
        candidatos = []
        if source_from_settings and "." in source_from_settings:
            db_name, table_name = source_from_settings.split(".", 1)
            candidatos.append((db_name.strip(), table_name.strip()))

        candidatos.extend(
            [
                ("PFVC", "SACIRU"),
                ("EnterpriseAdmin_RP", "SACIRU"),
                ("PFVC", "SACIRUGIA"),
                ("EnterpriseAdmin_RP", "SACIRUGIA"),
                ("PFVC", "CIRUGIAS"),
                ("EnterpriseAdmin_RP", "CIRUGIAS"),
            ]
        )

        id_field = self._safe_identifier(getattr(settings, "SAINT_SURGERY_ID_FIELD", "NumeroD"))
        ref_field = self._safe_identifier(getattr(settings, "SAINT_SURGERY_REF_FIELD", "NumeroD"))
        date_field = self._safe_identifier(getattr(settings, "SAINT_SURGERY_DATE_FIELD", "Fecha"))

        for db_name, table_name in candidatos:
            db_name = self._safe_identifier(db_name)
            table_name = self._safe_identifier(table_name)
            if not self._table_exists(cursor, db_name, table_name):
                continue

            query = f"""
                SELECT {id_field}, {ref_field}, {date_field}
                FROM {db_name}.dbo.{table_name} WITH (NOLOCK)
                WHERE {date_field} <= %s
            """
            try:
                rows = self._safe_select(cursor, query, [fecha_tope])
            except Exception:
                continue

            cirugias = []
            for surgery_id, referencia, fecha_cirugia in rows:
                fecha_norm = self._normalizar_fecha(fecha_cirugia)
                if fecha_norm is None:
                    continue
                cirugias.append(
                    {
                        "pedido_id": self._normalizar_texto(surgery_id),
                        "referencia": self._normalizar_texto(referencia),
                        "fecha_cirugia": fecha_norm,
                    }
                )
            return cirugias, f"{db_name}.dbo.{table_name}"

        return [], "LOCAL_PEDIDOS"

    def _extraer_movimientos(self, cursor, fecha_limite, clientes_validos):
        db_name, table_name = self._resolver_tabla_samov(cursor)
        rows = self._safe_select(
            cursor,
            f"""
            SELECT CodBanc, CodBene, Monto, Fecha, Documento
            FROM {db_name}.dbo.{table_name} WITH (NOLOCK)
            WHERE Fecha >= %s
            """,
            [fecha_limite],
        )

        modelos = []
        descartados = 0
        for cod_banco, cod_cliente, monto, fecha, referencia in rows:
            referencia_norm = self._normalizar_texto(referencia)
            monto_norm = self._normalizar_monto(monto)
            fecha_norm = self._normalizar_fecha(fecha)
            cod_cliente_norm = self._normalizar_texto(cod_cliente)

            if not referencia_norm or fecha_norm is None or monto_norm < 0:
                descartados += 1
                continue

            estado = (
                EstadoIdentificacion.IDENTIFICADO
                if cod_cliente_norm and cod_cliente_norm in clientes_validos
                else EstadoIdentificacion.NO_IDENTIFICADO
            )
            modelos.append(
                StagingMovimiento(
                    cod_banco=self._normalizar_texto(cod_banco),
                    cod_cliente=cod_cliente_norm,
                    monto=monto_norm,
                    fecha=fecha_norm,
                    referencia=referencia_norm,
                    estado_identificacion=estado,
                )
            )

        with transaction.atomic(using="default"):
            StagingMovimiento.objects.filter(fecha__gte=fecha_limite).delete()
            StagingMovimiento.objects.bulk_create(modelos, batch_size=1000)

        return {
            "procesados": len(modelos),
            "descartados": descartados,
            "fuente": f"{db_name}.dbo.{table_name}",
        }

    def _actualizar_cartera(self, fecha_corte):
        clientes = dict(StagingCliente.objects.values_list("cod_cliente", "nombre"))
        buckets = {}

        for fac in StagingFactura.objects.all().only("cod_cliente", "monto", "fecha"):
            cod = fac.cod_cliente or "SIN_CLIENTE"
            if cod not in buckets:
                buckets[cod] = {
                    "cliente_nombre": clientes.get(cod, "SIN NOMBRE"),
                    "v0_30": Decimal("0.00"),
                    "v31_60": Decimal("0.00"),
                    "v61_90": Decimal("0.00"),
                    "v91_180": Decimal("0.00"),
                    "v181": Decimal("0.00"),
                }

            dias = max((fecha_corte - fac.fecha).days, 0)
            if dias <= 30:
                buckets[cod]["v0_30"] += fac.monto
            elif dias <= 60:
                buckets[cod]["v31_60"] += fac.monto
            elif dias <= 90:
                buckets[cod]["v61_90"] += fac.monto
            elif dias <= 180:
                buckets[cod]["v91_180"] += fac.monto
            else:
                buckets[cod]["v181"] += fac.monto

        for cod_cliente, data in buckets.items():
            total = data["v0_30"] + data["v31_60"] + data["v61_90"] + data["v91_180"] + data["v181"]
            SnapCartera.objects.update_or_create(
                fecha_corte=fecha_corte,
                cliente_nit=cod_cliente,
                defaults={
                    "cliente_nombre": data["cliente_nombre"],
                    "vigente": data["v0_30"],
                    "dias_1_30": data["v0_30"],
                    "dias_31_60": data["v31_60"],
                    "dias_61_90": data["v61_90"],
                    "dias_91_180": data["v91_180"],
                    "mas_180_dias": data["v181"],
                    "total_deuda": total,
                    "ultima_factura": None,
                },
            )

        umbral_pareto = Decimal(str(getattr(settings, "UMBRAL_CARTERA_CRITICA_PESOS", 20000000)))
        CarteraPareto.objects.filter(fecha_corte=fecha_corte).delete()
        pareto_rows = []
        for snap in SnapCartera.objects.filter(fecha_corte=fecha_corte, total_deuda__gt=umbral_pareto):
            pareto_rows.append(
                CarteraPareto(
                    fecha_corte=fecha_corte,
                    cod_cliente=snap.cliente_nit,
                    cliente=snap.cliente_nombre,
                    deuda_total=snap.total_deuda,
                )
            )
        if pareto_rows:
            CarteraPareto.objects.bulk_create(pareto_rows, batch_size=500)

        return len(buckets), len(pareto_rows)

    def _actualizar_gastos_no_facturados(self, fecha_corte, cursor=None):
        dias_max = int(getattr(settings, "UMBRAL_GASTO_SIN_FACTURAR_DIAS", 15))
        fecha_tope = fecha_corte - timedelta(days=dias_max)
        facturas = set(StagingFactura.objects.values_list("numerod", flat=True))

        cirugias_fuente = []
        source = "LOCAL_PEDIDOS"
        if cursor is not None:
            cirugias_fuente, source = self._extraer_cirugias_saint(cursor, fecha_tope)

        if not cirugias_fuente:
            pendientes = (
                Pedido.objects.filter(fecha_cirugia__date__lte=fecha_tope)
                .exclude(estado=EstadoPedido.FACTURADO)
                .only("consecutivo", "saint_pedido_id", "fecha_cirugia")
            )
            cirugias_fuente = [
                {
                    "pedido_id": str(pedido.consecutivo),
                    "referencia": self._normalizar_texto(pedido.saint_pedido_id) or str(pedido.consecutivo),
                    "fecha_cirugia": pedido.fecha_cirugia.date(),
                }
                for pedido in pendientes
            ]
            source = "LOCAL_PEDIDOS"

        GastoNoFacturado.objects.filter(fecha_corte=fecha_corte).delete()
        registros = []
        for idx, item in enumerate(cirugias_fuente, start=1):
            referencias = {
                self._normalizar_texto(item.get("pedido_id")),
                self._normalizar_texto(item.get("referencia")),
            }
            referencias = {r for r in referencias if r}
            if referencias.intersection(facturas):
                continue
            fecha_cirugia = item["fecha_cirugia"]
            dias_sin_factura = (fecha_corte - fecha_cirugia).days
            pedido_id_raw = str(item.get("pedido_id") or "").strip()
            pedido_id = int(pedido_id_raw) if pedido_id_raw.isdigit() else -idx
            registros.append(
                GastoNoFacturado(
                    fecha_corte=fecha_corte,
                    pedido_id=pedido_id,
                    referencia=item.get("referencia") or str(item["pedido_id"]),
                    fecha_cirugia=fecha_cirugia,
                    dias_sin_factura=dias_sin_factura,
                )
            )

        if registros:
            GastoNoFacturado.objects.bulk_create(registros, batch_size=500)
        return len(registros), source

    @retry_saint_connection(max_retries=3, delay=30)
    def handle(self, *args, **options):
        start_time = timezone.now()
        audit_log = AuditLogSync.objects.create(
            start_time=start_time,
            status="Procesando",
            records_processed=0,
            discarded_records=0,
        )

        self.stdout.write("Iniciando sincronizacion HU-01 a HU-13 desde Saint...")

        try:
            fecha_corte = timezone.localdate()
            fecha_limite = self._calcular_fecha_limite_sync(fecha_corte)
            total_records = 0
            total_descartados = 0

            with connections["saint_read"].cursor() as cursor:
                info_clientes = self._extraer_clientes(cursor)
                info_facturas = self._extraer_facturas(cursor, fecha_limite)
                info_movimientos = self._extraer_movimientos(
                    cursor,
                    fecha_limite,
                    clientes_validos=info_clientes["clientes"],
                )
                gastos_no_facturados, fuente_gastos = self._actualizar_gastos_no_facturados(fecha_corte, cursor)

            cartera_clientes, pareto_clientes = self._actualizar_cartera(fecha_corte)
            archivo_excel = generar_excel_ingresos_diario(fecha_corte)

            total_records = (
                info_clientes["procesados"] + info_facturas["procesados"] + info_movimientos["procesados"]
            )
            total_descartados = (
                info_clientes["descartados"] + info_facturas["descartados"] + info_movimientos["descartados"]
            )

            audit_log.end_time = timezone.now()
            audit_log.status = "Exito"
            audit_log.records_processed = total_records
            audit_log.discarded_records = total_descartados
            audit_log.quality_report = {
                "clientes": info_clientes["procesados"],
                "facturas": info_facturas["procesados"],
                "movimientos": info_movimientos["procesados"],
                "descartados_clientes": info_clientes["descartados"],
                "descartados_facturas": info_facturas["descartados"],
                "descartados_movimientos": info_movimientos["descartados"],
                "fuente_movimientos": info_movimientos["fuente"],
                "fecha_limite_sync": str(fecha_limite),
                "cartera_clientes": cartera_clientes,
                "pareto_clientes": pareto_clientes,
                "gastos_no_facturados": gastos_no_facturados,
                "fuente_gastos_no_facturados": fuente_gastos,
                "reporte_excel": str(archivo_excel),
            }
            audit_log.save()

            self.stdout.write(self.style.SUCCESS("\nSincronizacion finalizada correctamente."))
            self.stdout.write(f"Registros procesados: {total_records}")
            self.stdout.write(f"Registros descartados por calidad: {total_descartados}")
            self.stdout.write(f"Ventana incremental desde: {fecha_limite}")
            self.stdout.write(f"Fuente de bancos detectada: {info_movimientos['fuente']}")
            self.stdout.write(f"Clientes Pareto (>20M): {pareto_clientes}")
            self.stdout.write(f"Gastos no facturados (+15 dias): {gastos_no_facturados}")
            self.stdout.write(f"Fuente gastos no facturados: {fuente_gastos}")
            self.stdout.write(f"Excel diario generado en: {archivo_excel}")

        except Exception as e:
            audit_log.end_time = timezone.now()
            audit_log.status = "Falla"
            audit_log.error_message = str(e)
            audit_log.save()
            self.stderr.write(self.style.ERROR(f"Error en la sincronización: {str(e)}"))
            raise
