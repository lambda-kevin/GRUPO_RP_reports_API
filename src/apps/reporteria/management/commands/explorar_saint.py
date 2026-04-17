"""
Management command: explorar_saint
----------------------------------
Conecta a la BD Saint (SQL Server) en modo solo lectura y genera un mapa
del schema: tablas, columnas, tipos y conteo de filas.

Uso:
    python manage.py explorar_saint
    python manage.py explorar_saint --keywords cartera factura cirugia gasto
    python manage.py explorar_saint --tabla Clientes
    python manage.py explorar_saint --muestra --tabla Facturas
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import connections, OperationalError


KEYWORDS_DEFAULT = [
    "cartera", "factura", "cirugia", "cirug", "gasto", "venta",
    "banco", "movimiento", "cobro", "pago", "recaudo", "pedido",
    "remision", "cliente", "producto", "inventario", "lote",
]


class Command(BaseCommand):
    help = "Explora el schema de la BD Saint (SQL Server) para mapear tablas disponibles."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keywords",
            nargs="*",
            default=KEYWORDS_DEFAULT,
            help="Palabras clave para filtrar tablas relevantes (default: cartera, factura, cirugia...)",
        )
        parser.add_argument(
            "--tabla",
            type=str,
            default=None,
            help="Nombre exacto (o parcial) de una tabla para ver sus columnas en detalle.",
        )
        parser.add_argument(
            "--muestra",
            action="store_true",
            default=False,
            help="Con --tabla: muestra las primeras 5 filas de la tabla.",
        )
        parser.add_argument(
            "--todas",
            action="store_true",
            default=False,
            help="Lista TODAS las tablas, sin filtrar por keywords.",
        )

    def handle(self, *args, **options):
        if "saint" not in connections:
            raise CommandError(
                "La conexión 'saint' no está configurada. "
                "Verifica SAINT_HOST, SAINT_DATABASE y SAINT_USER en el .env."
            )

        try:
            conn = connections["saint"]
            conn.ensure_connection()
        except OperationalError as exc:
            raise CommandError(
                f"No se pudo conectar a Saint.\n"
                f"Host: {conn.settings_dict.get('HOST')} | "
                f"BD: {conn.settings_dict.get('NAME')}\n"
                f"Error: {exc}"
            ) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"\n✔  Conexión exitosa a Saint: "
                f"{conn.settings_dict['HOST']} → {conn.settings_dict['NAME']}\n"
            )
        )

        tabla_especifica = options["tabla"]

        if tabla_especifica:
            self._detalle_tabla(conn, tabla_especifica, options["muestra"])
        else:
            self._listar_tablas(conn, options["keywords"], options["todas"])

    # ------------------------------------------------------------------
    # Listar tablas
    # ------------------------------------------------------------------

    def _listar_tablas(self, conn, keywords, todas):
        sql = """
            SELECT
                t.TABLE_SCHEMA,
                t.TABLE_NAME,
                (
                    SELECT SUM(p.rows)
                    FROM   sys.partitions p
                    JOIN   sys.objects    o ON o.object_id = p.object_id
                    WHERE  o.name = t.TABLE_NAME
                      AND  p.index_id IN (0, 1)
                ) AS row_count
            FROM INFORMATION_SCHEMA.TABLES t
            WHERE t.TABLE_TYPE = 'BASE TABLE'
            ORDER BY t.TABLE_SCHEMA, t.TABLE_NAME
        """

        with conn.cursor() as cur:
            cur.execute(sql)
            tablas = cur.fetchall()

        if not tablas:
            self.stdout.write(self.style.WARNING("No se encontraron tablas."))
            return

        if not todas:
            kw_lower = [k.lower() for k in keywords]
            tablas_filtradas = [
                row for row in tablas
                if any(kw in row[1].lower() for kw in kw_lower)
            ]
        else:
            tablas_filtradas = tablas

        # Siempre mostrar resumen total
        self.stdout.write(f"Total tablas en BD: {len(tablas)}")
        self.stdout.write(
            f"Tablas {'mostradas' if todas else 'relevantes encontradas'}: "
            f"{len(tablas_filtradas)}\n"
        )

        if not tablas_filtradas:
            self.stdout.write(
                self.style.WARNING(
                    "No se encontraron tablas con esas palabras clave. "
                    "Usa --todas para ver todas las tablas."
                )
            )
            # Mostrar igualmente el listado completo resumido
            self.stdout.write("\n--- TODAS LAS TABLAS (nombre solamente) ---")
            for schema, nombre, rows in tablas:
                self.stdout.write(f"  [{schema}] {nombre}  ({rows or 0:,} filas)")
            return

        self.stdout.write(
            self.style.HTTP_INFO("TABLA".ljust(50) + "SCHEMA".ljust(20) + "FILAS")
        )
        self.stdout.write("-" * 80)

        for schema, nombre, rows in tablas_filtradas:
            self.stdout.write(
                f"{nombre.ljust(50)}{schema.ljust(20)}{(rows or 0):,}"
            )

        self.stdout.write(
            f"\nPara ver columnas de una tabla: "
            f"python manage.py explorar_saint --tabla <NombreTabla>"
        )
        self.stdout.write(
            f"Para ver muestra de datos:       "
            f"python manage.py explorar_saint --tabla <NombreTabla> --muestra\n"
        )

    # ------------------------------------------------------------------
    # Detalle de una tabla
    # ------------------------------------------------------------------

    def _detalle_tabla(self, conn, nombre_parcial, mostrar_muestra):
        # Buscar tabla que coincida (parcial, case-insensitive)
        sql_buscar = """
            SELECT TABLE_SCHEMA, TABLE_NAME
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_TYPE = 'BASE TABLE'
              AND LOWER(TABLE_NAME) LIKE LOWER(?)
            ORDER BY TABLE_NAME
        """
        patron = f"%{nombre_parcial}%"

        with conn.cursor() as cur:
            cur.execute(sql_buscar, [patron])
            coincidencias = cur.fetchall()

        if not coincidencias:
            raise CommandError(
                f"No se encontró ninguna tabla que contenga '{nombre_parcial}'."
            )

        if len(coincidencias) > 1:
            self.stdout.write(
                self.style.WARNING(
                    f"Se encontraron {len(coincidencias)} tablas que coinciden con '{nombre_parcial}':"
                )
            )
            for schema, nombre in coincidencias:
                self.stdout.write(f"  [{schema}] {nombre}")
            self.stdout.write(
                "\nUsa un nombre más específico con --tabla para seleccionar una sola."
            )
            # Continuar con la primera
            schema, tabla = coincidencias[0]
            self.stdout.write(
                self.style.WARNING(f"\nMostrando columnas de: [{schema}] {tabla}\n")
            )
        else:
            schema, tabla = coincidencias[0]

        # Columnas
        sql_cols = """
            SELECT
                c.COLUMN_NAME,
                c.DATA_TYPE,
                c.CHARACTER_MAXIMUM_LENGTH,
                c.NUMERIC_PRECISION,
                c.NUMERIC_SCALE,
                c.IS_NULLABLE,
                c.COLUMN_DEFAULT
            FROM INFORMATION_SCHEMA.COLUMNS c
            WHERE c.TABLE_SCHEMA = ?
              AND c.TABLE_NAME   = ?
            ORDER BY c.ORDINAL_POSITION
        """
        with conn.cursor() as cur:
            cur.execute(sql_cols, [schema, tabla])
            columnas = cur.fetchall()

        self.stdout.write(
            self.style.SUCCESS(f"\n[{schema}].[{tabla}]  —  {len(columnas)} columnas\n")
        )
        self.stdout.write(
            self.style.HTTP_INFO(
                "COLUMNA".ljust(40) + "TIPO".ljust(20) + "NULLABLE".ljust(12) + "DEFAULT"
            )
        )
        self.stdout.write("-" * 90)

        for col, dtype, char_len, num_prec, num_scale, nullable, default in columnas:
            tipo = dtype
            if char_len:
                tipo += f"({char_len})"
            elif num_prec:
                tipo += f"({num_prec},{num_scale or 0})"
            self.stdout.write(
                f"{col.ljust(40)}{tipo.ljust(20)}{nullable.ljust(12)}{default or ''}"
            )

        # Muestra de datos
        if mostrar_muestra:
            self.stdout.write(
                self.style.HTTP_INFO(f"\n--- Primeras 5 filas de [{tabla}] ---\n")
            )
            sql_muestra = f"SELECT TOP 5 * FROM [{schema}].[{tabla}]"
            with conn.cursor() as cur:
                cur.execute(sql_muestra)
                filas = cur.fetchall()
                nombres_col = [desc[0] for desc in cur.description]

            if not filas:
                self.stdout.write("  (tabla vacía)")
            else:
                self.stdout.write("  " + " | ".join(nombres_col))
                self.stdout.write("  " + "-" * 80)
                for fila in filas:
                    valores = [str(v)[:25] if v is not None else "NULL" for v in fila]
                    self.stdout.write("  " + " | ".join(valores))

        self.stdout.write("")
