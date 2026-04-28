import decimal
import datetime

from django.db import connection
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status


def _rows_as_dicts(cursor):
    """Convierte filas del cursor en lista de dicts usando los nombres de columna reales."""
    cols = [col[0] for col in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _serialize_value(val):
    """Convierte tipos Python no-JSON-serializables a tipos básicos."""
    if isinstance(val, decimal.Decimal):
        return float(val)
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val.isoformat()
    return val


def _serialize_rows(rows):
    return [
        {k: _serialize_value(v) for k, v in row.items()}
        for row in rows
    ]


class ConsolidacionListView(APIView):
    """
    GET /api/bancos/consolidaciones/
    Devuelve todas las consolidaciones ordenadas por fecha_descarga DESC.
    Cada columna de la tabla se incluye dinámicamente.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT *
                FROM consolidaciones_bancos
                ORDER BY fecha_descarga DESC
            """)
            rows = _rows_as_dicts(cursor)
        return Response(_serialize_rows(rows))


class ConsolidacionRecienteView(APIView):
    """
    GET /api/bancos/consolidaciones/reciente/
    Devuelve la consolidación más reciente (por fecha_descarga que incluye la hora)
    junto con todas sus transacciones. Todas las columnas son dinámicas.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT *
                FROM consolidaciones_bancos
                ORDER BY fecha_descarga DESC
                LIMIT 1
            """)
            cols = [col[0] for col in cursor.description]
            row = cursor.fetchone()

        if not row:
            return Response(
                {"detail": "No hay consolidaciones registradas."},
                status=status.HTTP_404_NOT_FOUND,
            )

        consolidacion = {k: _serialize_value(v) for k, v in zip(cols, row)}
        consolidacion_id = consolidacion["id"]

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT *
                FROM transacciones_bancos
                WHERE consolidacion_id = %s
                ORDER BY banco, fecha
            """, [consolidacion_id])
            transacciones = _rows_as_dicts(cursor)

        consolidacion["transacciones"] = _serialize_rows(transacciones)
        return Response(consolidacion)


class ConsolidacionDetalleView(APIView):
    """
    GET /api/bancos/consolidaciones/<id>/
    Devuelve una consolidación específica con todas sus transacciones.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, consolidacion_id):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT *
                FROM consolidaciones_bancos
                WHERE id = %s
            """, [consolidacion_id])
            cols = [col[0] for col in cursor.description]
            row = cursor.fetchone()

        if not row:
            return Response(
                {"detail": "Consolidación no encontrada."},
                status=status.HTTP_404_NOT_FOUND,
            )

        consolidacion = {k: _serialize_value(v) for k, v in zip(cols, row)}

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT *
                FROM transacciones_bancos
                WHERE consolidacion_id = %s
                ORDER BY banco, fecha
            """, [consolidacion_id])
            transacciones = _rows_as_dicts(cursor)

        consolidacion["transacciones"] = _serialize_rows(transacciones)
        return Response(consolidacion)


class TransaccionListView(APIView):
    """
    GET /api/bancos/transacciones/
    Devuelve todas las transacciones. Acepta filtros opcionales por query params:
      ?consolidacion_id=<id>   filtra por consolidación
      ?banco=<nombre>          filtra por banco
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        consolidacion_id = request.query_params.get("consolidacion_id")
        banco = request.query_params.get("banco")

        conditions = []
        params = []

        if consolidacion_id:
            conditions.append("consolidacion_id = %s")
            params.append(consolidacion_id)
        if banco:
            conditions.append("banco ILIKE %s")
            params.append(f"%{banco}%")

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        with connection.cursor() as cursor:
            cursor.execute(f"""
                SELECT *
                FROM transacciones_bancos
                {where}
                ORDER BY banco, fecha
            """, params)
            rows = _rows_as_dicts(cursor)

        return Response(_serialize_rows(rows))