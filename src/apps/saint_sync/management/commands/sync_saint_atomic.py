import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl
import pyodbc
from decouple import config
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.db.utils import OperationalError
from psycopg2.extras import execute_values


@dataclass(frozen=True)
class SourceTable:
    database: str
    schema: str
    table: str


@dataclass(frozen=True)
class DwRule:
    source_table: str
    target_table: str
    grain_column: str
    customer_column: str | None
    amount_column: str | None
    date_column: str | None


class Command(BaseCommand):
    help = (
        "ETL Saint -> PostgreSQL con construccion completa basada en Mapeo_DB_Remota.xlsx. "
        "Carga staging as-is, normaliza a core (snake_case) y consolida en dw de forma atomica."
    )

    ANALYTIC_DBS = (
        "EnterpriseAdmin_RP",
        "EnterpriseAdminDb",
        "Cierremes",
        "PFVC",
        "Cirugias",
    )

    DW_RULES = (
        DwRule("SAFACT", "fact_factura", "numerod", "codclie", "mtototal", "fechae"),
        DwRule("SAACXC", "fact_cxc", "numerod", "codclie", "saldo", "fechae"),
        DwRule("SAOFER", "fact_oferta", "numerod", None, None, "fechae"),
        DwRule("SBTRAN", "fact_movimiento_banco", "documento", "codbene", "monto", "fecha"),
        DwRule("CIRUGIAS", "fact_cirugia", "pedido", "n_doc", None, "fecha_de_cirugia"),
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--map-file",
            default=str(Path(__file__).resolve().parents[5] / "Mapeo_DB_Remota.xlsx"),
            help="Ruta absoluta del Excel con mapeo SQL Server.",
        )
        parser.add_argument("--chunk-size", type=int, default=5000)
        parser.add_argument(
            "--pg-page-size",
            type=int,
            default=200,
            help="Tamaño de lote por sentencia VALUES en PostgreSQL (evita sentencias gigantes).",
        )
        parser.add_argument("--max-retries", type=int, default=4)
        parser.add_argument("--retry-delay", type=int, default=5)
        parser.add_argument(
            "--table-retries",
            type=int,
            default=3,
            help="Reintentos por tabla cuando se cae la conexion VPN durante lectura.",
        )
        parser.add_argument(
            "--watch-seconds",
            type=int,
            default=0,
            help="Si es >0, ejecuta ETL continuamente cada N segundos.",
        )
        parser.add_argument(
            "--limit-tables",
            default="",
            help="Lista de tablas (nombre SQL Server) separadas por coma para limitar carga.",
        )

    def handle(self, *args, **options):
        map_file = Path(options["map_file"]).resolve()
        if not map_file.exists():
            raise FileNotFoundError(f"No existe el archivo de mapeo: {map_file}")

        chunk_size = max(options["chunk_size"], 100)
        pg_page_size = max(options["pg_page_size"], 20)
        max_retries = max(options["max_retries"], 1)
        retry_delay = max(options["retry_delay"], 1)
        table_retries = max(options["table_retries"], 1)
        watch_seconds = max(options["watch_seconds"], 0)
        limit_tables = {
            t.strip().upper() for t in (options.get("limit_tables") or "").split(",") if t.strip()
        }

        mapped_tables = self._read_mapped_tables(map_file, limit_tables)
        if not mapped_tables:
            raise RuntimeError("El mapeo no produjo tablas objetivo para cargar.")

        self._ensure_pg_schemas()
        self.stdout.write(
            self.style.SUCCESS(
                f"Mapeo cargado desde {map_file}. Tablas ETL objetivo: {len(mapped_tables)}"
            )
        )

        while True:
            self._run_cycle(
                mapped_tables=mapped_tables,
                chunk_size=chunk_size,
                pg_page_size=pg_page_size,
                max_retries=max_retries,
                retry_delay=retry_delay,
                table_retries=table_retries,
            )
            if watch_seconds <= 0:
                break
            self.stdout.write(f"Modo reactivo activo. Siguiente ciclo en {watch_seconds}s...")
            time.sleep(watch_seconds)

    def _run_cycle(
        self,
        mapped_tables: list[SourceTable],
        chunk_size: int,
        pg_page_size: int,
        max_retries: int,
        retry_delay: int,
        table_retries: int,
    ):
        for source_table in mapped_tables:
            self._sync_table_with_retries(
                source_table=source_table,
                chunk_size=chunk_size,
                pg_page_size=pg_page_size,
                connect_retries=max_retries,
                connect_delay=retry_delay,
                table_retries=table_retries,
            )
        self._build_core_business_layer()
        self._build_dw_layer()
        self._build_api_layer()

    def _sync_table_with_retries(
        self,
        source_table: SourceTable,
        chunk_size: int,
        pg_page_size: int,
        connect_retries: int,
        connect_delay: int,
        table_retries: int,
    ):
        last_error: Exception | None = None
        for attempt in range(1, table_retries + 1):
            sql_conn = self._connect_sql_server(
                max_retries=connect_retries,
                retry_delay=connect_delay,
            )
            try:
                with sql_conn.cursor() as source_cursor:
                    self._sync_table(
                        source_cursor=source_cursor,
                        source_table=source_table,
                        chunk_size=chunk_size,
                        pg_page_size=pg_page_size,
                    )
                return
            except pyodbc.Error as exc:
                last_error = exc
                if attempt == table_retries:
                    break
                wait_s = connect_delay * (2 ** (attempt - 1))
                self.stdout.write(
                    self.style.WARNING(
                        f"Corte VPN durante {source_table.database}.{source_table.table} "
                        f"(reintento {attempt}/{table_retries}) en {wait_s}s..."
                    )
                )
                time.sleep(wait_s)
            finally:
                sql_conn.close()
        raise RuntimeError(
            f"No se pudo sincronizar {source_table.database}.{source_table.table}: {last_error}"
        ) from last_error

    def _read_mapped_tables(self, map_file: Path, limit_tables: set[str]) -> list[SourceTable]:
        wb = openpyxl.load_workbook(str(map_file), data_only=True, read_only=True)
        results: list[SourceTable] = []
        seen: set[tuple[str, str, str]] = set()
        target_names = {"SACLIE", "SAFACT", "SAACXC", "SAOFER", "SBTRAN", "CIRUGIAS"}
        if limit_tables:
            target_names = limit_tables

        for db_name in wb.sheetnames:
            if db_name not in self.ANALYTIC_DBS:
                continue
            ws = wb[db_name]
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not row[0] or not row[1]:
                    continue
                schema = str(row[0]).strip()
                table = str(row[1]).strip().upper()
                if table not in target_names:
                    continue
                key = (db_name, schema, table)
                if key in seen:
                    continue
                seen.add(key)
                results.append(SourceTable(db_name, schema, table))

        # Preferir prioridad funcional y no duplicar por tabla entre BDs:
        db_priority = ["EnterpriseAdmin_RP", "EnterpriseAdminDb", "Cierremes", "PFVC", "Cirugias"]
        by_table: dict[str, SourceTable] = {}
        for table_name in sorted({r.table for r in results}):
            candidates = [r for r in results if r.table == table_name]
            candidates.sort(key=lambda r: db_priority.index(r.database) if r.database in db_priority else 999)
            by_table[table_name] = candidates[0]

        ordered = [by_table[k] for k in sorted(by_table.keys())]
        return ordered

    def _connect_sql_server(self, max_retries: int, retry_delay: int):
        host = config("SAINT_HOST", default="192.168.0.1")
        port = config("SAINT_PORT", default=1433, cast=int)
        user = config("SAINT_USER", default="sa")
        password = config("SAINT_PASSWORD", default="")
        odbc_driver = config("SAINT_ODBC_DRIVER", default="ODBC Driver 18 for SQL Server")
        timeout = config("SAINT_CONNECT_TIMEOUT", default=15, cast=int)
        query_timeout = config("SAINT_QUERY_TIMEOUT", default=120, cast=int)

        conn_str = (
            f"DRIVER={{{odbc_driver}}};"
            f"SERVER={host},{port};"
            f"UID={user};"
            f"PWD={password};"
            "TrustServerCertificate=yes;"
            "Encrypt=no;"
            f"Connection Timeout={timeout};"
        )

        last_error: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                conn = pyodbc.connect(conn_str, timeout=timeout)
                conn.timeout = query_timeout
                return conn
            except Exception as exc:
                last_error = exc
                if attempt == max_retries:
                    break
                wait_s = retry_delay * (2 ** (attempt - 1))
                self.stdout.write(
                    self.style.WARNING(
                        f"Fallo de conexion VPN/SQL Server (intento {attempt}/{max_retries}). "
                        f"Reintentando en {wait_s}s..."
                    )
                )
                time.sleep(wait_s)
        raise RuntimeError(f"No fue posible conectar a SQL Server: {last_error}") from last_error

    def _sync_table(
        self,
        source_cursor,
        source_table: SourceTable,
        chunk_size: int,
        pg_page_size: int,
    ):
        db = self._safe_ident(source_table.database)
        schema = self._safe_ident(source_table.schema)
        table = self._safe_ident(source_table.table)
        pg_table = table.lower()

        metadata, pk_columns = self._source_table_metadata(source_cursor, db, schema, table)
        if not metadata:
            raise RuntimeError(f"No se encontro metadata para {db}.{schema}.{table}")

        stage_columns = [self._safe_ident(col["name"]).lower() for col in metadata]
        stage_types = [self._sqlserver_to_pg_type(col) for col in metadata]
        stage_nullable = [col["nullable"] for col in metadata]

        core_columns = self._build_unique_snake_names(stage_columns)
        core_pk_columns = [core_columns[c.lower()] for c in pk_columns if c.lower() in core_columns]

        self.stdout.write(f"Sincronizando {db}.{schema}.{table} -> staging.{pg_table} -> core.{pg_table}")

        with transaction.atomic():
            with connection.cursor() as pg_cursor:
                self._create_or_update_pg_table(
                    cursor=pg_cursor,
                    schema="staging",
                    table=pg_table,
                    columns=stage_columns,
                    types=stage_types,
                    nullable=stage_nullable,
                    pk_columns=[c.lower() for c in pk_columns],
                )
                self._create_or_update_pg_table(
                    cursor=pg_cursor,
                    schema="core",
                    table=pg_table,
                    columns=[core_columns[c] for c in stage_columns],
                    types=stage_types,
                    nullable=stage_nullable,
                    pk_columns=core_pk_columns,
                )
                pg_cursor.execute(f"TRUNCATE TABLE staging.{pg_table}")

                source_select = ", ".join(f"[{c['name']}]" for c in metadata)
                source_cursor.execute(
                    f"SELECT {source_select} FROM [{db}].[{schema}].[{table}] WITH (NOLOCK)"
                )
                copied = 0
                insert_sql = f"INSERT INTO staging.{pg_table} ({', '.join(stage_columns)}) VALUES %s"
                while True:
                    chunk = source_cursor.fetchmany(chunk_size)
                    if not chunk:
                        break
                    rows = [tuple(self._normalize_cell(v) for v in row) for row in chunk]
                    self._insert_chunk_with_retry(
                        pg_cursor=pg_cursor,
                        insert_sql=insert_sql,
                        rows=rows,
                        page_size=pg_page_size,
                    )
                    copied += len(rows)

                self._upsert_to_core(
                    pg_cursor=pg_cursor,
                    table=pg_table,
                    stage_columns=stage_columns,
                    core_columns_map=core_columns,
                    core_pk_columns=core_pk_columns,
                )

        self.stdout.write(self.style.SUCCESS(f"  OK {db}.{schema}.{table}: {copied} filas"))

    def _insert_chunk_with_retry(self, pg_cursor, insert_sql: str, rows: list[tuple[Any, ...]], page_size: int):
        current_page_size = max(page_size, 20)
        for attempt in range(1, 4):
            try:
                execute_values(pg_cursor.cursor, insert_sql, rows, page_size=current_page_size)
                return
            except OperationalError:
                connection.close()
                if attempt == 3:
                    raise
                # Si hay presión por tamaño de sentencia, reducir lotes y reintentar.
                current_page_size = max(current_page_size // 2, 20)
                time.sleep(1)

    def _source_table_metadata(self, source_cursor, db: str, schema: str, table: str):
        source_cursor.execute(
            f"""
            SELECT
                c.COLUMN_NAME,
                c.DATA_TYPE,
                c.CHARACTER_MAXIMUM_LENGTH,
                c.NUMERIC_PRECISION,
                c.NUMERIC_SCALE,
                CASE WHEN c.IS_NULLABLE = 'YES' THEN 1 ELSE 0 END AS IS_NULLABLE
            FROM [{db}].INFORMATION_SCHEMA.COLUMNS c
            WHERE c.TABLE_SCHEMA = ? AND c.TABLE_NAME = ?
            ORDER BY c.ORDINAL_POSITION
            """,
            [schema, table],
        )
        metadata = [
            {
                "name": row[0],
                "data_type": (row[1] or "").lower(),
                "char_max": row[2],
                "numeric_precision": row[3],
                "numeric_scale": row[4],
                "nullable": bool(row[5]),
            }
            for row in source_cursor.fetchall()
        ]

        source_cursor.execute(
            f"""
            SELECT kcu.COLUMN_NAME
            FROM [{db}].INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
            JOIN [{db}].INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
              ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
             AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
             AND tc.TABLE_NAME = kcu.TABLE_NAME
            WHERE tc.TABLE_SCHEMA = ? AND tc.TABLE_NAME = ? AND tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
            ORDER BY kcu.ORDINAL_POSITION
            """,
            [schema, table],
        )
        pk_columns = [row[0] for row in source_cursor.fetchall()]
        return metadata, pk_columns

    def _sqlserver_to_pg_type(self, meta: dict[str, Any]) -> str:
        data_type = meta["data_type"]
        char_max = meta["char_max"]
        precision = meta["numeric_precision"]
        scale = meta["numeric_scale"]

        if data_type in {"nvarchar", "nchar", "text", "ntext"}:
            if char_max == -1 or data_type in {"text", "ntext"}:
                return "TEXT"
            return f"VARCHAR({char_max})"
        if data_type in {"varchar", "char"}:
            if char_max == -1:
                return "TEXT"
            return f"VARCHAR({char_max})"
        if data_type in {"datetime", "datetime2", "smalldatetime", "date"}:
            return "TIMESTAMP"
        if data_type == "bit":
            return "BOOLEAN"
        if data_type in {"decimal", "numeric", "money", "smallmoney"}:
            p = precision or 18
            s = scale or 2
            return f"NUMERIC({p},{s})"
        if data_type == "uniqueidentifier":
            return "UUID"
        if data_type in {"int"}:
            return "INTEGER"
        if data_type in {"bigint"}:
            return "BIGINT"
        if data_type in {"smallint", "tinyint"}:
            return "SMALLINT"
        if data_type in {"float", "real"}:
            return "DOUBLE PRECISION"
        if data_type in {"time"}:
            return "TIME"
        if data_type in {"varbinary", "binary", "image"}:
            return "BYTEA"
        return "TEXT"

    def _create_or_update_pg_table(
        self,
        cursor,
        schema: str,
        table: str,
        columns: list[str],
        types: list[str],
        nullable: list[bool],
        pk_columns: list[str],
    ):
        defs = []
        for col_name, col_type, col_nullable in zip(columns, types, nullable):
            null_sql = "" if col_nullable else " NOT NULL"
            defs.append(f"{col_name} {col_type}{null_sql}")
        pk_sql = f", PRIMARY KEY ({', '.join(pk_columns)})" if pk_columns else ""
        ddl = f"""
            CREATE TABLE IF NOT EXISTS {schema}.{table} (
                {", ".join(defs)}
                {pk_sql}
            )
        """
        cursor.execute(ddl)

    def _upsert_to_core(
        self,
        pg_cursor,
        table: str,
        stage_columns: list[str],
        core_columns_map: dict[str, str],
        core_pk_columns: list[str],
    ):
        core_columns = [core_columns_map[c] for c in stage_columns]
        select_columns = ", ".join(stage_columns)
        insert_columns = ", ".join(core_columns)

        if core_pk_columns:
            update_columns = [c for c in core_columns if c not in core_pk_columns]
            if update_columns:
                update_clause = ", ".join(f"{c}=EXCLUDED.{c}" for c in update_columns)
                pg_cursor.execute(
                    f"""
                    INSERT INTO core.{table} ({insert_columns})
                    SELECT {select_columns}
                    FROM staging.{table}
                    ON CONFLICT ({', '.join(core_pk_columns)}) DO UPDATE
                    SET {update_clause}
                    """
                )
                return
        pg_cursor.execute(f"TRUNCATE TABLE core.{table}")
        pg_cursor.execute(
            f"""
            INSERT INTO core.{table} ({insert_columns})
            SELECT {select_columns}
            FROM staging.{table}
            """
        )

    def _build_dw_layer(self):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("CREATE SCHEMA IF NOT EXISTS dw")
                self._ensure_dw_base_objects(cursor)
                self._build_dim_cliente(cursor)
                self._build_dw_facts(cursor)
                self._build_operational_views(cursor)

    def _build_core_business_layer(self):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
                cursor.execute("CREATE SCHEMA IF NOT EXISTS core")
                self._ensure_core_business_tables(cursor)
                self._upsert_core_cliente(cursor)
                self._upsert_core_factura_venta(cursor)
                self._upsert_core_cuenta_por_cobrar(cursor)
                self._upsert_core_movimiento_banco(cursor)
                self._upsert_core_oferta_venta(cursor)
                self._upsert_core_cirugia(cursor)

    def _ensure_core_business_tables(self, cursor):
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS core.cliente (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                codclie VARCHAR(20) UNIQUE NOT NULL,
                descrip TEXT,
                id3 VARCHAR(40),
                direc1 TEXT,
                telef VARCHAR(40),
                email VARCHAR(120),
                activo BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS core.factura_venta (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                nrounico_saint VARCHAR(40) UNIQUE NOT NULL,
                numero_d VARCHAR(40),
                codclie VARCHAR(20),
                tipo_fac VARCHAR(10),
                fecha_e TIMESTAMP,
                fecha_v TIMESTAMP,
                mto_total NUMERIC(18,4),
                saldo NUMERIC(18,4),
                created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS core.cuenta_por_cobrar (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                nrounico_saint VARCHAR(40) UNIQUE NOT NULL,
                numero_d VARCHAR(40),
                codclie VARCHAR(20),
                fecha_e TIMESTAMP,
                fecha_v TIMESTAMP,
                saldo NUMERIC(18,4),
                created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS core.movimiento_banco (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                documento_saint VARCHAR(40) UNIQUE NOT NULL,
                codbanc VARCHAR(20),
                codbene VARCHAR(20),
                fecha TIMESTAMP,
                monto NUMERIC(18,4),
                descripcion TEXT,
                created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS core.oferta_venta (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                numero_d VARCHAR(40) UNIQUE NOT NULL,
                descrip TEXT,
                fecha_e TIMESTAMP,
                fecha_v TIMESTAMP,
                activo BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS core.cirugia (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                pedido_saint VARCHAR(60) UNIQUE NOT NULL,
                fecha_de_cirugia TIMESTAMP,
                fecha_de_entrega TIMESTAMP,
                ciudad TEXT,
                clinica TEXT,
                cirujano TEXT,
                n_doc VARCHAR(40),
                nombre_del_paciente TEXT,
                estado TEXT,
                created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )

    def _upsert_core_cliente(self, cursor):
        cols = self._pg_table_columns(cursor, "core", "saclie")
        cod = self._pick_column(cols, ["codclie", "cod_clie"])
        if not cod:
            return
        descrip = self._sql_expr(cols, ["descrip"])
        id3 = self._sql_expr(cols, ["id3"])
        direc1 = self._sql_expr(cols, ["direc1"])
        telef = self._sql_expr(cols, ["telef"])
        email = self._sql_expr(cols, ["email"])
        activo = self._sql_bool_expr(cols, ["activo"])
        cursor.execute(
            f"""
            INSERT INTO core.cliente (codclie, descrip, id3, direc1, telef, email, activo, created_at, updated_at)
            SELECT {cod}::text, {descrip}, {id3}, {direc1}, {telef}, {email}, {activo}, NOW(), NOW()
            FROM core.saclie
            WHERE COALESCE({cod}::text, '') <> ''
            ON CONFLICT (codclie) DO UPDATE
            SET descrip = EXCLUDED.descrip,
                id3 = EXCLUDED.id3,
                direc1 = EXCLUDED.direc1,
                telef = EXCLUDED.telef,
                email = EXCLUDED.email,
                activo = EXCLUDED.activo,
                updated_at = NOW()
            """
        )

    def _upsert_core_factura_venta(self, cursor):
        cols = self._pg_table_columns(cursor, "core", "safact")
        nrounico = self._pick_column(cols, ["nrounico", "nro_unico"])
        if not nrounico:
            return
        numero_d = self._sql_expr(cols, ["numerod", "numero_d"])
        codclie = self._sql_expr(cols, ["codclie", "cod_clie"])
        tipofac = self._sql_expr(cols, ["tipofac", "tipo_fac"])
        fecha_e = self._sql_expr(cols, ["fechae", "fecha_e"], cast="timestamp")
        fecha_v = self._sql_expr(cols, ["fechav", "fecha_v"], cast="timestamp")
        mto_total = self._sql_expr(cols, ["mtototal", "mto_total"], cast="numeric(18,4)")
        saldo = self._sql_expr(cols, ["saldo"], cast="numeric(18,4)")
        cursor.execute(
            f"""
            INSERT INTO core.factura_venta (
                nrounico_saint, numero_d, codclie, tipo_fac, fecha_e, fecha_v, mto_total, saldo, created_at, updated_at
            )
            SELECT
                {nrounico}::text, {numero_d}, {codclie}, {tipofac}, {fecha_e}, {fecha_v}, {mto_total}, {saldo}, NOW(), NOW()
            FROM core.safact
            WHERE COALESCE({nrounico}::text, '') <> ''
            ON CONFLICT (nrounico_saint) DO UPDATE
            SET numero_d = EXCLUDED.numero_d,
                codclie = EXCLUDED.codclie,
                tipo_fac = EXCLUDED.tipo_fac,
                fecha_e = EXCLUDED.fecha_e,
                fecha_v = EXCLUDED.fecha_v,
                mto_total = EXCLUDED.mto_total,
                saldo = EXCLUDED.saldo,
                updated_at = NOW()
            """
        )

    def _upsert_core_cuenta_por_cobrar(self, cursor):
        cols = self._pg_table_columns(cursor, "core", "saacxc")
        nrounico = self._pick_column(cols, ["nrounico", "nro_unico"])
        if not nrounico:
            return
        numero_d = self._sql_expr(cols, ["numerod", "numero_d"])
        codclie = self._sql_expr(cols, ["codclie", "cod_clie"])
        fecha_e = self._sql_expr(cols, ["fechae", "fecha_e"], cast="timestamp")
        fecha_v = self._sql_expr(cols, ["fechav", "fecha_v"], cast="timestamp")
        saldo = self._sql_expr(cols, ["saldo"], cast="numeric(18,4)")
        cursor.execute(
            f"""
            INSERT INTO core.cuenta_por_cobrar (
                nrounico_saint, numero_d, codclie, fecha_e, fecha_v, saldo, created_at, updated_at
            )
            SELECT
                {nrounico}::text, {numero_d}, {codclie}, {fecha_e}, {fecha_v}, {saldo}, NOW(), NOW()
            FROM core.saacxc
            WHERE COALESCE({nrounico}::text, '') <> ''
            ON CONFLICT (nrounico_saint) DO UPDATE
            SET numero_d = EXCLUDED.numero_d,
                codclie = EXCLUDED.codclie,
                fecha_e = EXCLUDED.fecha_e,
                fecha_v = EXCLUDED.fecha_v,
                saldo = EXCLUDED.saldo,
                updated_at = NOW()
            """
        )

    def _upsert_core_movimiento_banco(self, cursor):
        cols = self._pg_table_columns(cursor, "core", "sbtran")
        documento = self._pick_column(cols, ["documento"])
        if not documento:
            return
        codbanc = self._sql_expr(cols, ["codbanc", "cod_banc", "cod_banco"])
        codbene = self._sql_expr(cols, ["codbene", "cod_bene"])
        fecha = self._sql_expr(cols, ["fecha"], cast="timestamp")
        monto = self._sql_expr(cols, ["monto"], cast="numeric(18,4)")
        descripcion = self._sql_expr(cols, ["descripcion"])
        cursor.execute(
            f"""
            WITH src AS (
                SELECT
                    {documento}::text AS documento_saint,
                    {codbanc} AS codbanc,
                    {codbene} AS codbene,
                    {fecha} AS fecha,
                    {monto} AS monto,
                    {descripcion} AS descripcion
                FROM core.sbtran
                WHERE COALESCE({documento}::text, '') <> ''
            ),
            dedup AS (
                SELECT DISTINCT ON (documento_saint)
                    documento_saint, codbanc, codbene, fecha, monto, descripcion
                FROM src
                ORDER BY documento_saint, fecha DESC NULLS LAST
            )
            INSERT INTO core.movimiento_banco (
                documento_saint, codbanc, codbene, fecha, monto, descripcion, created_at, updated_at
            )
            SELECT
                documento_saint, codbanc, codbene, fecha, monto, descripcion, NOW(), NOW()
            FROM dedup
            ON CONFLICT (documento_saint) DO UPDATE
            SET codbanc = EXCLUDED.codbanc,
                codbene = EXCLUDED.codbene,
                fecha = EXCLUDED.fecha,
                monto = EXCLUDED.monto,
                descripcion = EXCLUDED.descripcion,
                updated_at = NOW()
            """
        )

    def _upsert_core_oferta_venta(self, cursor):
        cols = self._pg_table_columns(cursor, "core", "saofer")
        numerod = self._pick_column(cols, ["numerod", "numero_d"])
        if not numerod:
            return
        descrip = self._sql_expr(cols, ["descrip"])
        fecha_e = self._sql_expr(cols, ["fechae", "fecha_e"], cast="timestamp")
        fecha_v = self._sql_expr(cols, ["fechav", "fecha_v"], cast="timestamp")
        activo = self._sql_bool_expr(cols, ["activo"])
        cursor.execute(
            f"""
            INSERT INTO core.oferta_venta (
                numero_d, descrip, fecha_e, fecha_v, activo, created_at, updated_at
            )
            SELECT
                {numerod}::text, {descrip}, {fecha_e}, {fecha_v}, {activo}, NOW(), NOW()
            FROM core.saofer
            WHERE COALESCE({numerod}::text, '') <> ''
            ON CONFLICT (numero_d) DO UPDATE
            SET descrip = EXCLUDED.descrip,
                fecha_e = EXCLUDED.fecha_e,
                fecha_v = EXCLUDED.fecha_v,
                activo = EXCLUDED.activo,
                updated_at = NOW()
            """
        )

    def _upsert_core_cirugia(self, cursor):
        cols = self._pg_table_columns(cursor, "core", "cirugias")
        pedido = self._pick_column(cols, ["pedido"])
        if not pedido:
            return
        f_cir = self._sql_expr(cols, ["fecha_de_cirugia"], cast="timestamp")
        f_ent = self._sql_expr(cols, ["fecha_de_entrega"], cast="timestamp")
        ciudad = self._sql_expr(cols, ["ciudad"])
        clinica = self._sql_expr(cols, ["clinica"])
        cirujano = self._sql_expr(cols, ["cirujano"])
        n_doc = self._sql_expr(cols, ["n_doc"])
        paciente = self._sql_expr(cols, ["nombre_del_paciente"])
        estado = self._sql_expr(cols, ["estado"])
        cursor.execute(
            f"""
            WITH src AS (
                SELECT
                    {pedido}::text AS pedido_saint,
                    {f_cir} AS fecha_de_cirugia,
                    {f_ent} AS fecha_de_entrega,
                    {ciudad} AS ciudad,
                    {clinica} AS clinica,
                    {cirujano} AS cirujano,
                    {n_doc} AS n_doc,
                    {paciente} AS nombre_del_paciente,
                    {estado} AS estado
                FROM core.cirugias
                WHERE COALESCE({pedido}::text, '') <> ''
            ),
            dedup AS (
                SELECT DISTINCT ON (pedido_saint)
                    pedido_saint,
                    fecha_de_cirugia,
                    fecha_de_entrega,
                    ciudad,
                    clinica,
                    cirujano,
                    n_doc,
                    nombre_del_paciente,
                    estado
                FROM src
                ORDER BY pedido_saint, fecha_de_cirugia DESC NULLS LAST
            )
            INSERT INTO core.cirugia (
                pedido_saint, fecha_de_cirugia, fecha_de_entrega, ciudad, clinica, cirujano,
                n_doc, nombre_del_paciente, estado, created_at, updated_at
            )
            SELECT
                pedido_saint, fecha_de_cirugia, fecha_de_entrega, ciudad, clinica, cirujano,
                n_doc, nombre_del_paciente, estado, NOW(), NOW()
            FROM dedup
            ON CONFLICT (pedido_saint) DO UPDATE
            SET fecha_de_cirugia = EXCLUDED.fecha_de_cirugia,
                fecha_de_entrega = EXCLUDED.fecha_de_entrega,
                ciudad = EXCLUDED.ciudad,
                clinica = EXCLUDED.clinica,
                cirujano = EXCLUDED.cirujano,
                n_doc = EXCLUDED.n_doc,
                nombre_del_paciente = EXCLUDED.nombre_del_paciente,
                estado = EXCLUDED.estado,
                updated_at = NOW()
            """
        )

    def _build_api_layer(self):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("CREATE SCHEMA IF NOT EXISTS api")
                cursor.execute(
                    """
                    CREATE OR REPLACE VIEW api.vw_cliente AS
                    SELECT id, codclie, descrip, id3, direc1, telef, email, activo, updated_at
                    FROM core.cliente
                    """
                )
                cursor.execute(
                    """
                    CREATE OR REPLACE VIEW api.vw_cartera_resumen AS
                    SELECT
                        c.id AS cliente_id,
                        c.codclie,
                        c.descrip AS cliente_nombre,
                        COALESCE(SUM(cx.saldo), 0)::NUMERIC(18,4) AS saldo_cxc,
                        COALESCE(SUM(fv.saldo), 0)::NUMERIC(18,4) AS saldo_facturas
                    FROM core.cliente c
                    LEFT JOIN core.cuenta_por_cobrar cx ON cx.codclie = c.codclie
                    LEFT JOIN core.factura_venta fv ON fv.codclie = c.codclie
                    GROUP BY c.id, c.codclie, c.descrip
                    """
                )
                cursor.execute(
                    """
                    CREATE OR REPLACE VIEW api.vw_movimientos_banco AS
                    SELECT
                        mb.id,
                        mb.documento_saint,
                        mb.codbanc,
                        mb.codbene,
                        mb.fecha,
                        mb.monto,
                        mb.descripcion
                    FROM core.movimiento_banco mb
                    """
                )
                cursor.execute(
                    """
                    CREATE OR REPLACE VIEW api.vw_cirugias AS
                    SELECT
                        c.id,
                        c.pedido_saint,
                        c.fecha_de_cirugia,
                        c.fecha_de_entrega,
                        c.ciudad,
                        c.clinica,
                        c.cirujano,
                        c.n_doc,
                        c.nombre_del_paciente,
                        c.estado
                    FROM core.cirugia c
                    """
                )

    def _ensure_dw_base_objects(self, cursor):
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS dw.dim_cliente (
                cliente_codigo TEXT PRIMARY KEY,
                cliente_nombre TEXT NOT NULL,
                nit TEXT,
                ciudad TEXT,
                vendedor TEXT,
                updated_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )
        for rule in self.DW_RULES:
            cursor.execute(
                f"""
                CREATE TABLE IF NOT EXISTS dw.{rule.target_table} (
                    id_registro TEXT PRIMARY KEY,
                    cliente_codigo TEXT,
                    fecha_evento TIMESTAMP,
                    monto NUMERIC(18,2) NOT NULL DEFAULT 0,
                    source_table TEXT NOT NULL,
                    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
                )
                """
            )

    def _build_dim_cliente(self, cursor):
        columns = self._pg_table_columns(cursor, "core", "saclie")
        if not columns:
            return

        codigo_col = self._pick_column(columns, ["cod_clie", "codclie"])
        nombre_col = self._pick_column(columns, ["descrip"])
        nit_col = self._pick_column(columns, ["id3"])
        ciudad_col = self._pick_column(columns, ["ciudad"])
        vendedor_col = self._pick_column(columns, ["cod_vend", "codvend"])
        if not codigo_col:
            return

        nit_expr = f"{nit_col}::text" if nit_col else "NULL::text"
        ciudad_expr = f"{ciudad_col}::text" if ciudad_col else "NULL::text"
        vendedor_expr = f"{vendedor_col}::text" if vendedor_col else "NULL::text"
        nombre_expr = f"{nombre_col}::text" if nombre_col else "'SIN_NOMBRE'::text"
        cursor.execute(
            f"""
            INSERT INTO dw.dim_cliente (cliente_codigo, cliente_nombre, nit, ciudad, vendedor, updated_at)
            SELECT
                COALESCE({codigo_col}::text, ''),
                COALESCE({nombre_expr}, 'SIN_NOMBRE'),
                {nit_expr},
                {ciudad_expr},
                {vendedor_expr},
                NOW()
            FROM core.saclie
            WHERE COALESCE({codigo_col}::text, '') <> ''
            ON CONFLICT (cliente_codigo) DO UPDATE
            SET cliente_nombre = EXCLUDED.cliente_nombre,
                nit = EXCLUDED.nit,
                ciudad = EXCLUDED.ciudad,
                vendedor = EXCLUDED.vendedor,
                updated_at = NOW()
            """
        )

    def _build_dw_facts(self, cursor):
        for rule in self.DW_RULES:
            core_table = rule.source_table.lower()
            columns = self._pg_table_columns(cursor, "core", core_table)
            if not columns:
                continue
            grain_col = self._pick_column(columns, [self._to_snake_case(rule.grain_column)])
            if not grain_col:
                continue
            customer_col = (
                self._pick_column(columns, [self._to_snake_case(rule.customer_column)])
                if rule.customer_column
                else None
            )
            amount_col = (
                self._pick_column(columns, [self._to_snake_case(rule.amount_column)])
                if rule.amount_column
                else None
            )
            date_col = (
                self._pick_column(columns, [self._to_snake_case(rule.date_column)])
                if rule.date_column
                else None
            )

            customer_expr = f"{customer_col}::text" if customer_col else "NULL::text"
            amount_expr = f"COALESCE({amount_col}::numeric, 0::numeric)" if amount_col else "0::numeric"
            date_expr = f"{date_col}::timestamp" if date_col else "NULL::timestamp"

            cursor.execute(
                f"""
                WITH src AS (
                    SELECT
                        {grain_col}::text AS id_registro,
                        {customer_expr} AS cliente_codigo,
                        {date_expr} AS fecha_evento,
                        {amount_expr} AS monto,
                        '{core_table}'::text AS source_table
                    FROM core.{core_table}
                    WHERE COALESCE({grain_col}::text, '') <> ''
                ),
                dedup AS (
                    SELECT DISTINCT ON (id_registro)
                        id_registro,
                        cliente_codigo,
                        fecha_evento,
                        monto,
                        source_table
                    FROM src
                    ORDER BY id_registro, fecha_evento DESC NULLS LAST
                )
                INSERT INTO dw.{rule.target_table}
                    (id_registro, cliente_codigo, fecha_evento, monto, source_table, updated_at)
                SELECT
                    id_registro,
                    cliente_codigo,
                    fecha_evento,
                    monto,
                    source_table,
                    NOW()
                FROM dedup
                ON CONFLICT (id_registro) DO UPDATE
                SET cliente_codigo = EXCLUDED.cliente_codigo,
                    fecha_evento = EXCLUDED.fecha_evento,
                    monto = EXCLUDED.monto,
                    source_table = EXCLUDED.source_table,
                    updated_at = NOW()
                """
            )

    def _build_operational_views(self, cursor):
        cursor.execute(
            """
            CREATE OR REPLACE VIEW dw.vw_resumen_cliente AS
            SELECT
                c.cliente_codigo,
                c.cliente_nombre,
                c.nit,
                c.ciudad,
                c.vendedor,
                COALESCE(SUM(fa.monto), 0)::NUMERIC(18,2) AS monto_facturas,
                COALESCE(SUM(cx.monto), 0)::NUMERIC(18,2) AS monto_cxc,
                COALESCE(SUM(ofe.monto), 0)::NUMERIC(18,2) AS monto_ofertas,
                COALESCE(SUM(mb.monto), 0)::NUMERIC(18,2) AS monto_movimientos_banco,
                COUNT(DISTINCT fa.id_registro) AS total_facturas,
                COUNT(DISTINCT cx.id_registro) AS total_cxc,
                COUNT(DISTINCT ofe.id_registro) AS total_ofertas,
                COUNT(DISTINCT mb.id_registro) AS total_movimientos_banco
            FROM dw.dim_cliente c
            LEFT JOIN dw.fact_factura fa ON fa.cliente_codigo = c.cliente_codigo
            LEFT JOIN dw.fact_cxc cx ON cx.cliente_codigo = c.cliente_codigo
            LEFT JOIN dw.fact_oferta ofe ON ofe.cliente_codigo = c.cliente_codigo
            LEFT JOIN dw.fact_movimiento_banco mb ON mb.cliente_codigo = c.cliente_codigo
            GROUP BY c.cliente_codigo, c.cliente_nombre, c.nit, c.ciudad, c.vendedor
            """
        )

    def _pg_table_columns(self, cursor, schema: str, table: str) -> set[str]:
        cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s
            """,
            [schema, table],
        )
        return {row[0] for row in cursor.fetchall()}

    def _pick_column(self, columns: set[str], candidates: list[str]) -> str | None:
        for name in candidates:
            if name and name in columns:
                return name
        return None

    def _ensure_pg_schemas(self):
        with connection.cursor() as cursor:
            cursor.execute("CREATE SCHEMA IF NOT EXISTS staging")
            cursor.execute("CREATE SCHEMA IF NOT EXISTS core")
            cursor.execute("CREATE SCHEMA IF NOT EXISTS dw")
            cursor.execute("CREATE SCHEMA IF NOT EXISTS api")

    def _sql_expr(
        self,
        columns: set[str],
        candidates: list[str],
        cast: str | None = None,
        default: str = "NULL",
    ) -> str:
        col = self._pick_column(columns, candidates)
        if not col:
            return default
        if cast:
            return f"{col}::{cast}"
        return f"{col}::text"

    def _sql_bool_expr(self, columns: set[str], candidates: list[str], default: str = "FALSE") -> str:
        col = self._pick_column(columns, candidates)
        if not col:
            return default
        # Saint puede traer booleanos como bit/smallint/int/char
        return (
            f"CASE "
            f"WHEN {col} IS NULL THEN {default} "
            f"WHEN {col}::text IN ('1','t','true','TRUE','Y','y','S','s') THEN TRUE "
            f"ELSE FALSE END"
        )

    def _build_unique_snake_names(self, columns: list[str]) -> dict[str, str]:
        result: dict[str, str] = {}
        used: set[str] = set()
        for col in columns:
            base = self._to_snake_case(col)
            candidate = base
            suffix = 1
            while candidate in used:
                suffix += 1
                candidate = f"{base}_{suffix}"
            used.add(candidate)
            result[col] = candidate
        return result

    def _to_snake_case(self, name: str) -> str:
        value = self._safe_ident(name).lower()
        value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value).lower()
        value = re.sub(r"[^a-z0-9_]+", "_", value)
        value = re.sub(r"_+", "_", value).strip("_")
        if not value:
            return "columna"
        if value[0].isdigit():
            value = f"col_{value}"
        return value

    def _safe_ident(self, value: str) -> str:
        ident = (value or "").strip()
        if not ident:
            raise ValueError("Identificador vacio.")
        if not re.match(r"^[A-Za-z0-9_]+$", ident):
            raise ValueError(f"Identificador invalido: {value}")
        return ident

    def _normalize_cell(self, value: Any):
        if isinstance(value, str):
            return value.strip()
        return value
