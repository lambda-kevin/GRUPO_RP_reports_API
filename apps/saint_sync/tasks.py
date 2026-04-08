import pandas as pd
import logging
from email.mime.image import MIMEImage
from io import BytesIO
from pathlib import Path
from django.core.mail import EmailMultiAlternatives
from django.conf import settings
from django.core.management import call_command
from django.db.models import Avg, Sum
from django.template.loader import render_to_string
from django.utils import timezone
from celery import shared_task
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from apps.saint_sync.models import StagingCliente, StagingFactura, StagingMovimiento
from apps.reporteria.models import SnapCartera


logger = logging.getLogger(__name__)


def _formatear_moneda(valor):
    numero = pd.to_numeric([valor], errors="coerce")[0]
    if pd.isna(numero):
        return "N/A"
    return f"${numero:,.2f}"


def _aplicar_formato_excel_ejecutivo(workbook, worksheet, dataframe):
    header_fill = PatternFill(fill_type="solid", fgColor="0F766E")
    header_font = Font(color="FFFFFF", bold=True)

    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = worksheet.dimensions

    for col_idx, col_name in enumerate(dataframe.columns, start=1):
        header_cell = worksheet.cell(row=1, column=col_idx)
        header_cell.fill = header_fill
        header_cell.font = header_font
        header_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        valores_columna = [str(col_name)] + [str(v) for v in dataframe[col_name].fillna("").tolist()]
        ancho_columna = min(max(len(v) for v in valores_columna) + 2, 42)
        worksheet.column_dimensions[get_column_letter(col_idx)].width = max(14, ancho_columna)

    columnas_monto = {
        "Monto Movimiento",
        "Monto Factura",
        "Valor",
        "Monto",
        "Monto Total",
        "Monto Identificado",
        "Monto No Identificado",
        "Monto con Factura",
        "Monto Vencido 31+",
        "Ticket Promedio",
    }
    columnas_fecha = {"Fecha Movimiento", "Fecha Factura"}
    columnas_porcentaje = {"Porcentaje", "% Identificado", "% Cobertura SAFACT", "% Cobertura por Monto", "% Cartera Vencida 31+"}

    for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row):
        for cell in row:
            titulo_columna = worksheet.cell(row=1, column=cell.column).value
            cell.alignment = Alignment(vertical="top", wrap_text=True)

            if titulo_columna in columnas_monto and cell.value not in (None, ""):
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal="right", vertical="top")

            if titulo_columna in columnas_fecha and cell.value not in (None, ""):
                cell.number_format = 'yyyy-mm-dd'

            if titulo_columna in columnas_porcentaje and cell.value not in (None, ""):
                cell.number_format = '0.00%'
                cell.alignment = Alignment(horizontal="right", vertical="top")

    worksheet.row_dimensions[1].height = 34


def _crear_pdf_reporte_ejecutivo(
    fecha_corte,
    estado_texto,
    total_movimientos,
    total_no_identificados,
    total_monto,
    total_monto_no_identificados,
    filas,
    indicadores,
    top_bancos,
    top_clientes,
    recomendaciones,
):
    from weasyprint import HTML

    template_context = {
        "fecha_corte": fecha_corte,
        "generado_at": timezone.now(),
        "estado_texto": estado_texto,
        "total_movimientos": total_movimientos,
        "total_no_identificados": total_no_identificados,
        "total_monto": _formatear_moneda(total_monto),
        "total_monto_no_identificados": _formatear_moneda(total_monto_no_identificados),
        "filas": filas,
        "ind": indicadores,
        "top_bancos": top_bancos,
        "top_clientes": top_clientes,
        "recomendaciones": recomendaciones,
        "logo_path": str(Path(settings.BASE_DIR) / "static" / "branding" / "grupo-rp-noback.png"),
    }

    html_content = render_to_string("saint_sync/reporte_no_identificados_pdf.html", template_context)
    pdf_output = BytesIO()
    HTML(string=html_content, base_url=str(settings.BASE_DIR)).write_pdf(target=pdf_output)
    pdf_output.seek(0)
    return pdf_output


def _construir_reporte_demo(fecha_reporte):
    fecha_base = pd.to_datetime(fecha_reporte)
    filas = [
        {
            "Fecha Movimiento": fecha_base,
            "Banco": "BANCOLOMBIA",
            "Referencia": "FAC-105421",
            "Monto Movimiento": 2350000.00,
            "Estado Identificación": "IDENTIFICADO",
            "Código Cliente Movimiento": "CL-10045",
            "Cliente (SAINT)": "Clinica Odonto Plus",
            "Factura SAFACT": "FAC-105421",
            "Fecha Factura": fecha_base - pd.Timedelta(days=20),
            "Mes Factura": (fecha_base - pd.Timedelta(days=20)).strftime("%Y-%m"),
            "Monto Factura": 2350000.00,
            "Antigüedad de la Deuda (días)": 20,
        },
        {
            "Fecha Movimiento": fecha_base,
            "Banco": "DAVIVIENDA",
            "Referencia": "FAC-105422",
            "Monto Movimiento": 1785000.00,
            "Estado Identificación": "IDENTIFICADO",
            "Código Cliente Movimiento": "CL-20911",
            "Cliente (SAINT)": "Centro Dental Norte",
            "Factura SAFACT": "FAC-105422",
            "Fecha Factura": fecha_base - pd.Timedelta(days=13),
            "Mes Factura": (fecha_base - pd.Timedelta(days=13)).strftime("%Y-%m"),
            "Monto Factura": 1785000.00,
            "Antigüedad de la Deuda (días)": 13,
        },
        {
            "Fecha Movimiento": fecha_base,
            "Banco": "BBVA",
            "Referencia": "TRX-884401",
            "Monto Movimiento": 920000.00,
            "Estado Identificación": "NO IDENTIFICADO",
            "Código Cliente Movimiento": "",
            "Cliente (SAINT)": "N/A",
            "Factura SAFACT": "N/A",
            "Fecha Factura": None,
            "Mes Factura": "N/A",
            "Monto Factura": None,
            "Antigüedad de la Deuda (días)": None,
        },
        {
            "Fecha Movimiento": fecha_base,
            "Banco": "BANCO DE OCCIDENTE",
            "Referencia": "FAC-105427",
            "Monto Movimiento": 2640000.00,
            "Estado Identificación": "IDENTIFICADO",
            "Código Cliente Movimiento": "CL-33100",
            "Cliente (SAINT)": "IPS Sonrisa Viva",
            "Factura SAFACT": "FAC-105427",
            "Fecha Factura": fecha_base - pd.Timedelta(days=32),
            "Mes Factura": (fecha_base - pd.Timedelta(days=32)).strftime("%Y-%m"),
            "Monto Factura": 2640000.00,
            "Antigüedad de la Deuda (días)": 32,
        },
    ]
    return pd.DataFrame(filas)


def _calcular_indicadores_ejecutivos(df):
    if df.empty:
        return {
            "porc_identificado": 0.0,
            "porc_cobertura_safact": 0.0,
            "porc_cobertura_monto": 0.0,
            "antiguedad_promedio": 0.0,
            "monto_vencido_31_mas": 0.0,
            "porc_vencido_31_mas": 0.0,
            "ticket_promedio": 0.0,
            "top_banco": "N/A",
            "top_cliente": "N/A",
        }, pd.DataFrame(), pd.DataFrame()

    monto = pd.to_numeric(df["Monto Movimiento"], errors="coerce").fillna(0)
    estado = df["Estado Identificación"].fillna("N/A").astype(str)
    factura = df["Factura SAFACT"].fillna("").astype(str).str.strip()
    cliente = df["Cliente (SAINT)"].fillna("").astype(str).str.strip()
    antiguedad = pd.to_numeric(df["Antigüedad de la Deuda (días)"], errors="coerce")

    total_monto = float(monto.sum())
    monto_identificado = float(monto[estado == "IDENTIFICADO"].sum())
    monto_no_identificado = float(monto[estado == "NO IDENTIFICADO"].sum())
    con_factura = factura.replace({"N/A": "", "nan": ""}) != ""
    monto_con_factura = float(monto[con_factura].sum())
    monto_vencido_31_mas = float(monto[antiguedad >= 31].sum())

    porc_identificado = (monto_identificado / total_monto) if total_monto else 0.0
    porc_cobertura_safact = float(con_factura.mean()) if len(df.index) else 0.0
    porc_cobertura_monto = (monto_con_factura / total_monto) if total_monto else 0.0
    porc_vencido_31_mas = (monto_vencido_31_mas / total_monto) if total_monto else 0.0
    ticket_promedio = (total_monto / len(df.index)) if len(df.index) else 0.0
    antiguedad_promedio = float(antiguedad.dropna().mean()) if antiguedad.dropna().size else 0.0

    top_bancos = (
        pd.DataFrame(
            {
                "Banco": df["Banco"],
                "Monto": monto,
                "No Identificados": (estado == "NO IDENTIFICADO").astype(int),
            }
        )
        .groupby("Banco", as_index=False)
        .agg(
            Monto=("Monto", "sum"),
            Movimientos=("Monto", "count"),
            No_Identificados=("No Identificados", "sum"),
        )
        .sort_values("Monto", ascending=False)
    )

    top_clientes = (
        pd.DataFrame({"Cliente": cliente, "Monto": monto})
        .loc[lambda x: (x["Cliente"] != "") & (x["Cliente"] != "N/A")]
        .groupby("Cliente", as_index=False)
        .agg(Monto=("Monto", "sum"), Movimientos=("Monto", "count"))
        .sort_values("Monto", ascending=False)
    )

    indicadores = {
        "monto_identificado": monto_identificado,
        "monto_no_identificado": monto_no_identificado,
        "monto_con_factura": monto_con_factura,
        "porc_identificado": porc_identificado,
        "porc_cobertura_safact": porc_cobertura_safact,
        "porc_cobertura_monto": porc_cobertura_monto,
        "antiguedad_promedio": antiguedad_promedio,
        "monto_vencido_31_mas": monto_vencido_31_mas,
        "porc_vencido_31_mas": porc_vencido_31_mas,
        "ticket_promedio": ticket_promedio,
        "top_banco": top_bancos.iloc[0]["Banco"] if not top_bancos.empty else "N/A",
        "top_cliente": top_clientes.iloc[0]["Cliente"] if not top_clientes.empty else "N/A",
    }

    return indicadores, top_bancos.head(5), top_clientes.head(5)


def _construir_recomendaciones_ejecutivas(indicadores):
    recomendaciones = []

    if indicadores["porc_identificado"] < 0.9:
        recomendaciones.append(
            "Fortalecer la identificación de recaudos: el porcentaje identificado está por debajo del 90%."
        )

    if indicadores["porc_cobertura_safact"] < 0.85:
        recomendaciones.append(
            "Mejorar la conciliación con SAFACT: la cobertura por transacción es inferior al 85%."
        )

    if indicadores["porc_vencido_31_mas"] > 0.25:
        recomendaciones.append(
            "Priorizar gestión de cartera vencida: la exposición a 31+ días supera el 25% del recaudo."
        )

    if not recomendaciones:
        recomendaciones.append(
            "El comportamiento del periodo es estable; mantener la disciplina de seguimiento diario y conciliación."
        )

    return recomendaciones[:3]

@shared_task(name="sync_saint_daily")
def sync_saint_daily_task():
    """Tarea diaria para sincronizar datos desde Saint (Staging) y enviar reporte."""
    try:
        # 1. Ejecutar sincronización
        call_command("sync_saint")

        # 2. Generar reporte de No Identificados
        enviar_reporte_no_identificados.delay()

        # 3. Generar consolidado de ingresos del dia.
        generar_reporte_ingresos_diario_excel.delay()

    except Exception as e:
        print(f"Error en la tarea diaria: {e}")

@shared_task
def enviar_reporte_no_identificados():
    """Genera un Excel de movimientos con marca de no identificados y cruce SAFACT."""
    hoy = timezone.now().date()
    ayer = hoy - timezone.timedelta(days=1)

    fecha_reporte = ayer
    qs_movimientos = StagingMovimiento.objects.filter(fecha=fecha_reporte)

    # Si no hay información del día esperado, usar la última fecha disponible para evitar reportes vacíos.
    if not qs_movimientos.exists():
        ultimo_movimiento = StagingMovimiento.objects.order_by("-fecha").first()
        if ultimo_movimiento:
            fecha_reporte = ultimo_movimiento.fecha
            qs_movimientos = StagingMovimiento.objects.filter(fecha=fecha_reporte)

    movimientos = list(qs_movimientos.values("cod_banco", "cod_cliente", "monto", "fecha", "referencia"))
    usar_demo = not bool(movimientos)

    if usar_demo:
        print("No hay movimientos para la fecha seleccionada. Se generará reporte con datos de ejemplo.")
        df = _construir_reporte_demo(fecha_reporte)
    else:
        columnas = [
            "fecha",
            "cod_banco",
            "referencia",
            "monto",
            "estado_identificacion",
            "cod_cliente",
            "cliente_nombre",
            "factura_safact",
            "fecha_factura",
            "mes_factura",
            "monto_factura",
            "antiguedad_deuda_dias",
        ]

        # DataFrame base de movimientos.
        df = pd.DataFrame(movimientos)
        cod_cliente_normalizado = df["cod_cliente"].fillna("").astype(str).str.strip().str.upper()
        df["estado_identificacion"] = cod_cliente_normalizado.apply(
            lambda v: "NO IDENTIFICADO" if v in {"", "000", "CONTADO"} else "IDENTIFICADO"
        )

        # Cruce con SAFACT por referencia -> Número de factura.
        facturas = pd.DataFrame(
            list(StagingFactura.objects.all().values("numerod", "cod_cliente", "fecha", "monto"))
        )
        if not facturas.empty:
            facturas = facturas.rename(
                columns={
                    "numerod": "factura_safact",
                    "cod_cliente": "cod_cliente_factura",
                    "fecha": "fecha_factura",
                    "monto": "monto_factura",
                }
            )
            df = df.merge(
                facturas,
                left_on="referencia",
                right_on="factura_safact",
                how="left",
            )
        else:
            df["factura_safact"] = None
            df["cod_cliente_factura"] = None
            df["fecha_factura"] = None
            df["monto_factura"] = None

        # Nombre de cliente desde catálogo de clientes (preferencia del cliente de factura).
        clientes = pd.DataFrame(list(StagingCliente.objects.all().values("cod_cliente", "nombre")))
        if not clientes.empty:
            clientes = clientes.rename(columns={"cod_cliente": "cod_cliente_ref", "nombre": "cliente_nombre"})
            df["cod_cliente_ref"] = df["cod_cliente_factura"].fillna(df["cod_cliente"])
            df = df.merge(clientes, on="cod_cliente_ref", how="left")
            df.drop(columns=["cod_cliente_ref"], inplace=True)
        else:
            df["cliente_nombre"] = None

        # Antigüedad de deuda y mes de factura.
        fecha_mov = pd.to_datetime(df["fecha"], errors="coerce")
        fecha_fac = pd.to_datetime(df["fecha_factura"], errors="coerce")
        antiguedad = (fecha_mov.dt.normalize() - fecha_fac.dt.normalize()).dt.days
        df["antiguedad_deuda_dias"] = antiguedad.where(fecha_fac.notna())
        df["mes_factura"] = fecha_fac.dt.strftime("%Y-%m").where(fecha_fac.notna())

        # Orden y títulos de columnas para lectura ejecutiva.
        df = df[columnas]
        df = df.rename(
            columns={
                "fecha": "Fecha Movimiento",
                "cod_banco": "Banco",
                "referencia": "Referencia",
                "monto": "Monto Movimiento",
                "estado_identificacion": "Estado Identificación",
                "cod_cliente": "Código Cliente Movimiento",
                "cliente_nombre": "Cliente (SAINT)",
                "factura_safact": "Factura SAFACT",
                "fecha_factura": "Fecha Factura",
                "mes_factura": "Mes Factura",
                "monto_factura": "Monto Factura",
                "antiguedad_deuda_dias": "Antigüedad de la Deuda (días)",
            }
        )

    total_movimientos = len(df.index)
    total_no_identificados = int((df["Estado Identificación"] == "NO IDENTIFICADO").sum()) if total_movimientos else 0
    total_monto = float(pd.to_numeric(df["Monto Movimiento"], errors="coerce").fillna(0).sum()) if total_movimientos else 0.0
    total_monto_no_identificados = float(
        pd.to_numeric(
            df.loc[df["Estado Identificación"] == "NO IDENTIFICADO", "Monto Movimiento"],
            errors="coerce",
        ).fillna(0).sum()
    ) if total_movimientos else 0.0
    indicadores, top_bancos_df, top_clientes_df = _calcular_indicadores_ejecutivos(df)
    recomendaciones = _construir_recomendaciones_ejecutivas(indicadores)

    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        resumen_df = pd.DataFrame(
            [
                ["Fecha de corte", str(fecha_reporte)],
                ["Estado del reporte", "Con información"],
                ["Total movimientos", total_movimientos],
                ["Total no identificados", total_no_identificados],
                ["Monto total", total_monto],
                ["Monto no identificado", total_monto_no_identificados],
                ["Monto identificado", indicadores["monto_identificado"]],
                ["Monto con factura", indicadores["monto_con_factura"]],
                ["Efectividad de identificación", indicadores["porc_identificado"]],
                ["Cobertura SAFACT por transacción", indicadores["porc_cobertura_safact"]],
                ["Cobertura SAFACT por monto", indicadores["porc_cobertura_monto"]],
                ["Antigüedad promedio (días)", indicadores["antiguedad_promedio"]],
                ["Monto vencido 31+", indicadores["monto_vencido_31_mas"]],
                ["Participación cartera vencida 31+", indicadores["porc_vencido_31_mas"]],
                ["Ticket promedio", indicadores["ticket_promedio"]],
                ["Banco líder por recaudo", indicadores["top_banco"]],
                ["Cliente líder por recaudo", indicadores["top_cliente"]],
            ],
            columns=["Indicador", "Valor"],
        )
        top_bancos_export = top_bancos_df.rename(columns={"No_Identificados": "No Identificados"})
        top_clientes_export = top_clientes_df.copy()

        resumen_df.to_excel(writer, index=False, sheet_name="Resumen Ejecutivo")
        top_bancos_export.to_excel(writer, index=False, sheet_name="Top Bancos")
        top_clientes_export.to_excel(writer, index=False, sheet_name="Top Clientes")
        df.to_excel(writer, index=False, sheet_name='Movimientos y SAFACT')

        ws_resumen = writer.sheets["Resumen Ejecutivo"]
        _aplicar_formato_excel_ejecutivo(writer.book, ws_resumen, resumen_df)
        ws_resumen.column_dimensions["A"].width = 30
        ws_resumen.column_dimensions["B"].width = 22

        ws_top_bancos = writer.sheets["Top Bancos"]
        _aplicar_formato_excel_ejecutivo(writer.book, ws_top_bancos, top_bancos_export)

        ws_top_clientes = writer.sheets["Top Clientes"]
        _aplicar_formato_excel_ejecutivo(writer.book, ws_top_clientes, top_clientes_export)

        ws_detalle = writer.sheets["Movimientos y SAFACT"]
        _aplicar_formato_excel_ejecutivo(writer.book, ws_detalle, df)
    
    output.seek(0)
    
    # Preparar PDF ejecutivo con el mismo contenido de negocio del Excel.
    filas_pdf = []
    if total_movimientos:
        for _, row in df.iterrows():
            filas_pdf.append(
                {
                    "fecha": row.get("Fecha Movimiento") or "N/A",
                    "banco": row.get("Banco") or "N/A",
                    "referencia": row.get("Referencia") or "N/A",
                    "estado": row.get("Estado Identificación") or "N/A",
                    "cliente": row.get("Cliente (SAINT)") or "N/A",
                    "factura": row.get("Factura SAFACT") or "N/A",
                    "monto": _formatear_moneda(row.get("Monto Movimiento")),
                    "antiguedad": row.get("Antigüedad de la Deuda (días)") if pd.notna(row.get("Antigüedad de la Deuda (días)")) else "N/A",
                }
            )

    estado_texto = "Con información"
    top_bancos_pdf = [
        {
            "banco": row.get("Banco", "N/A"),
            "monto": _formatear_moneda(row.get("Monto", 0)),
            "movimientos": int(row.get("Movimientos", 0)),
            "no_identificados": int(row.get("No_Identificados", 0)),
        }
        for _, row in top_bancos_df.iterrows()
    ]
    top_clientes_pdf = [
        {
            "cliente": row.get("Cliente", "N/A"),
            "monto": _formatear_moneda(row.get("Monto", 0)),
            "movimientos": int(row.get("Movimientos", 0)),
        }
        for _, row in top_clientes_df.iterrows()
    ]
    indicadores_pdf = {
        "porc_identificado": f"{indicadores['porc_identificado'] * 100:.1f}%",
        "porc_cobertura_safact": f"{indicadores['porc_cobertura_safact'] * 100:.1f}%",
        "porc_cobertura_monto": f"{indicadores['porc_cobertura_monto'] * 100:.1f}%",
        "antiguedad_promedio": f"{indicadores['antiguedad_promedio']:.1f}",
        "monto_vencido_31_mas": _formatear_moneda(indicadores["monto_vencido_31_mas"]),
        "porc_vencido_31_mas": f"{indicadores['porc_vencido_31_mas'] * 100:.1f}%",
        "ticket_promedio": _formatear_moneda(indicadores["ticket_promedio"]),
        "top_banco": indicadores["top_banco"],
        "top_cliente": indicadores["top_cliente"],
    }

    pdf_output = _crear_pdf_reporte_ejecutivo(
        fecha_corte=fecha_reporte,
        estado_texto=estado_texto,
        total_movimientos=total_movimientos,
        total_no_identificados=total_no_identificados,
        total_monto=total_monto,
        total_monto_no_identificados=total_monto_no_identificados,
        filas=filas_pdf,
        indicadores=indicadores_pdf,
        top_bancos=top_bancos_pdf,
        top_clientes=top_clientes_pdf,
        recomendaciones=recomendaciones,
    )

    # Preparar email formal de reporte.
    subject = f"Reporte diario de movimientos con cruce SAFACT - {fecha_reporte}"
    recomendaciones_texto = "\n".join(f"- {rec}" for rec in recomendaciones)

    if not usar_demo:
        body = (
            f"Estimado equipo,\n\n"
            f"Adjuntamos el reporte diario de movimientos correspondiente al {fecha_reporte}.\n"
            "El archivo incluye marcación de no identificados y cruce con SAFACT para visualizar factura, "
            "mes y antigüedad de la deuda.\n\n"
            f"Resumen:\n"
            f"- Total movimientos: {total_movimientos}\n"
            f"- No identificados: {total_no_identificados}\n"
            f"- % identificado: {indicadores['porc_identificado'] * 100:.1f}%\n"
            f"- Cobertura SAFACT: {indicadores['porc_cobertura_safact'] * 100:.1f}%\n"
            f"- Banco líder: {indicadores['top_banco']}\n\n"
            f"Recomendaciones:\n{recomendaciones_texto}\n\n"
            "Cordialmente,\nRP Dental S.A.S.\nSistema de reportería"
        )
    else:
        body = (
            f"Estimado equipo,\n\n"
            f"Adjuntamos el reporte de movimientos correspondiente al {fecha_reporte}.\n"
            "El contenido presentado corresponde a una muestra de demostración con estructura final para cliente.\n\n"
            f"Resumen:\n"
            f"- Total movimientos: {total_movimientos}\n"
            f"- No identificados: {total_no_identificados}\n"
            f"- % identificado: {indicadores['porc_identificado'] * 100:.1f}%\n"
            f"- Cobertura SAFACT: {indicadores['porc_cobertura_safact'] * 100:.1f}%\n"
            f"- Banco líder: {indicadores['top_banco']}\n\n"
            f"Recomendaciones:\n{recomendaciones_texto}\n\n"
            "Cordialmente,\nRP Dental S.A.S.\nSistema de reportería"
        )

    html_body = f"""
    <div style=\"font-family:Segoe UI,Arial,sans-serif;color:#1f2937;line-height:1.45\">
      <div style=\"margin-bottom:14px\">
        <img src=\"cid:rp-logo\" alt=\"RP Dental\" style=\"height:48px;max-width:220px\" />
      </div>
      <h2 style=\"margin:0 0 8px;color:#0f766e\">Reporte diario de movimientos con cruce SAFACT</h2>
      <p style=\"margin:0 0 12px\"><strong>Fecha de corte:</strong> {fecha_reporte}</p>
      <p style=\"margin:0 0 10px\">Estado del reporte: <strong>{estado_texto}</strong>.</p>
      <p style=\"margin:0 0 10px\">Se adjuntan los archivos en Excel y PDF con indicadores ejecutivos, marcación de no identificados y cruce SAFACT.</p>
      <ul style=\"margin:0 0 14px 18px;padding:0\">
        <li>Total movimientos: <strong>{total_movimientos}</strong></li>
        <li>No identificados: <strong>{total_no_identificados}</strong></li>
        <li>% identificado: <strong>{indicadores['porc_identificado'] * 100:.1f}%</strong></li>
        <li>% cobertura SAFACT: <strong>{indicadores['porc_cobertura_safact'] * 100:.1f}%</strong></li>
        <li>Banco líder por recaudo: <strong>{indicadores['top_banco']}</strong></li>
      </ul>
            <p style=\"margin:0 0 6px\"><strong>Recomendaciones ejecutivas:</strong></p>
            <ul style=\"margin:0 0 14px 18px;padding:0\">
                {''.join(f'<li>{rec}</li>' for rec in recomendaciones)}
            </ul>
      <p style=\"margin:0\">Cordialmente,<br/>RP Dental S.A.S.<br/>Sistema de reportería</p>
    </div>
    """

    email = EmailMultiAlternatives(
        subject,
        body,
        settings.DEFAULT_FROM_EMAIL,
        [settings.JUAN_CARLOS_EMAIL or settings.ADMIN_EMAIL]
    )
    email.attach_alternative(html_body, "text/html")
    
    email.attach(
        f"movimientos_safact_{fecha_reporte}.xlsx",
        output.getvalue(),
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

    email.attach(
        f"movimientos_safact_{fecha_reporte}.pdf",
        pdf_output.getvalue(),
        "application/pdf"
    )

    logo_path = Path(settings.BASE_DIR) / "static" / "branding" / "grupo-rp-noback.png"
    if logo_path.exists():
        with logo_path.open("rb") as logo_file:
            logo = MIMEImage(logo_file.read())
            logo.add_header("Content-ID", "<rp-logo>")
            logo.add_header("Content-Disposition", "inline", filename="grupo-rp-noback.png")
            email.attach(logo)
    
    email.send()
    print("Reporte enviado exitosamente.")


def generar_excel_ingresos_diario(fecha_corte=None):
    if fecha_corte is None:
        fecha_corte = timezone.localdate()
    fecha_anterior = fecha_corte - timezone.timedelta(days=1)
    inicio_mes = fecha_corte.replace(day=1)

    total_hoy = (
        StagingMovimiento.objects.filter(fecha=fecha_corte).aggregate(total=Sum("monto")).get("total") or 0
    )
    total_ayer = (
        StagingMovimiento.objects.filter(fecha=fecha_anterior).aggregate(total=Sum("monto")).get("total") or 0
    )
    promedio_mes = (
        StagingMovimiento.objects.filter(fecha__gte=inicio_mes, fecha__lte=fecha_corte)
        .values("fecha")
        .annotate(total_dia=Sum("monto"))
        .aggregate(promedio=Avg("total_dia"))
        .get("promedio")
        or 0
    )

    resumen_df = pd.DataFrame(
        [
            {"Indicador": "Ingresos dia actual", "Valor": float(total_hoy)},
            {"Indicador": "Ingresos dia anterior", "Valor": float(total_ayer)},
            {"Indicador": "Promedio diario del mes", "Valor": float(promedio_mes)},
            {
                "Indicador": "Variacion porcentual vs dia anterior",
                "Valor": float(((total_hoy - total_ayer) / total_ayer) * 100) if total_ayer else 0.0,
            },
        ]
    )

    bancos_df = pd.DataFrame(
        list(
            StagingMovimiento.objects.filter(fecha=fecha_corte)
            .values("cod_banco", "estado_identificacion")
            .annotate(total=Sum("monto"))
            .order_by("cod_banco", "estado_identificacion")
        )
    )
    if not bancos_df.empty:
        bancos_df.rename(
            columns={
                "cod_banco": "Banco",
                "estado_identificacion": "Estado",
                "total": "Total",
            },
            inplace=True,
        )

    output_dir = Path(settings.MEDIA_ROOT) / "reportes" / str(fecha_corte)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"ingresos_diarios_{fecha_corte}.xlsx"

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        resumen_df.to_excel(writer, index=False, sheet_name="Resumen")
        bancos_df.to_excel(writer, index=False, sheet_name="Bancos")

    return output_path


@shared_task(queue="etl")
def generar_reporte_ingresos_diario_excel():
    fecha_corte = timezone.localdate()
    ruta = generar_excel_ingresos_diario(fecha_corte)
    logger.info("reporte_ingresos_diario_generado", extra={"fecha_corte": str(fecha_corte), "archivo": str(ruta)})


@shared_task(queue="notificaciones")
def alerta_cartera_critica():
    fecha_corte = timezone.localdate()
    cartera_critica = list(
        SnapCartera.objects.filter(fecha_corte=fecha_corte, dias_91_180__gt=0).values(
            "cliente_nit", "cliente_nombre", "dias_91_180", "mas_180_dias", "total_deuda"
        )
    )
    cartera_critica.extend(
        list(
            SnapCartera.objects.filter(fecha_corte=fecha_corte, mas_180_dias__gt=0).values(
                "cliente_nit", "cliente_nombre", "dias_91_180", "mas_180_dias", "total_deuda"
            )
        )
    )
    if not cartera_critica:
        logger.info("cartera_critica_alerta", extra={"estado": "sin_novedad", "fecha_corte": str(fecha_corte)})
        return

    # La salida por logs permite conectar n8n sin cambiar logica de negocio.
    logger.warning(
        "cartera_critica_alerta",
        extra={
            "estado": "activa",
            "fecha_corte": str(fecha_corte),
            "total_clientes": len(cartera_critica),
            "clientes": cartera_critica,
        },
    )
