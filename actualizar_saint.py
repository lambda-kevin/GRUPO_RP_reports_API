"""
actualizar_saint.py — actualiza todos los snapshots Saint → PostgreSQL en un solo proceso.

Uso:
    python scripts/actualizar_saint.py
    python scripts/actualizar_saint.py --fecha 2026-04-22
    python scripts/actualizar_saint.py --solo cartera_lineas
    python scripts/actualizar_saint.py --solo cartera_lineas,facturas

Requiere VPN activa.
"""
import argparse
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

# ── Bootstrap Django ──────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django
django.setup()

# ── Imports post-setup ────────────────────────────────────────────────────────
from django.core.cache import cache
from apps.reporteria.etl.cartera_lineas import ETLCarteraLineas
from apps.reporteria.etl.facturas       import ETLFacturas
from apps.reporteria.etl.saldo_favor    import ETLSaldoFavor
from apps.reporteria.etl.asesor         import ETLAsesor
from apps.reporteria.etl.tesoreria      import ETLTesoreria

# ── Catálogo ──────────────────────────────────────────────────────────────────
# (clave, label, clase, acepta_fecha)
ETLS = [
    ("cartera_lineas", "Cartera por lineas",        ETLCarteraLineas, True),
    ("facturas",       "Facturas abiertas",         ETLFacturas,      True),
    ("saldo_favor",    "Saldo a favor / adelantos", ETLSaldoFavor,    True),
    ("asesor",         "Asesores comerciales",      ETLAsesor,        True),
    ("tesoreria",      "Tesoreria",                 ETLTesoreria,     False),
]

SEP = "=" * 54


def limpiar_cache():
    """Elimina claves de cartera en Redis para evitar cache poisoning."""
    eliminadas = 0
    for patron in ("cartera*", "saint:db*"):
        if hasattr(cache, "keys"):
            claves = cache.keys(patron)
            if claves:
                cache.delete_many(claves)
                eliminadas += len(claves)
    return eliminadas


def run_etl(clase, fecha: date | None, acepta_fecha: bool) -> tuple[bool, float]:
    t0 = time.time()
    try:
        instancia = clase()
        if acepta_fecha:
            ok = instancia.ejecutar(fecha_hasta=fecha)
        else:
            # etl_tesoreria recibe anio
            kwargs = {"anio": fecha.year} if fecha else {}
            ok = instancia.ejecutar(**kwargs)
    except Exception as exc:
        print(f"     Excepción: {exc}")
        ok = False
    return bool(ok), round(time.time() - t0, 1)


def main():
    parser = argparse.ArgumentParser(description="Actualiza snapshots Saint → PostgreSQL")
    parser.add_argument("--fecha", help="Fecha de corte YYYY-MM-DD (default: hoy)")
    parser.add_argument("--solo",  help="ETLs a correr separados por coma: cartera_lineas,facturas,…")
    args = parser.parse_args()

    fecha = (
        datetime.strptime(args.fecha, "%Y-%m-%d").date()
        if args.fecha else date.today()
    )

    # Filtrar por --solo
    if args.solo:
        claves = [c.strip() for c in args.solo.split(",")]
        invalidas = [c for c in claves if c not in {k for k, *_ in ETLS}]
        if invalidas:
            print(f"[ERROR] ETL(s) desconocido(s): {', '.join(invalidas)}")
            print(f"Opciones: {', '.join(k for k, *_ in ETLS)}")
            sys.exit(1)
        etls = [(k, l, c, af) for k, l, c, af in ETLS if k in claves]
    else:
        etls = ETLS

    print(f"\n{SEP}")
    print(f"  ACTUALIZACION SAINT -> PostgreSQL")
    print(f"  Fecha de corte : {fecha}")
    print(f"  Inicio         : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(SEP)

    # Limpiar cache Redis
    n_cache = limpiar_cache()
    if n_cache:
        print(f"\n  Cache Redis: {n_cache} claves eliminadas\n")

    resultados = []
    for i, (clave, label, clase, acepta_fecha) in enumerate(etls, 1):
        print(f"[{i}/{len(etls)}] {label}...")
        ok, secs = run_etl(clase, fecha, acepta_fecha)
        estado = "OK  " if ok else "FALLO"
        print(f"     -> {estado}  ({secs}s)\n")
        resultados.append((label, ok, secs))

    # Resumen final
    print(SEP)
    total = sum(s for _, _, s in resultados)
    errores = [l for l, ok, _ in resultados if not ok]

    for label, ok, secs in resultados:
        icono = "OK" if ok else "!!"
        print(f"  {icono}  {label:<32} {secs:>5.1f}s")

    print(SEP)
    if errores:
        print(f"  ERRORES en: {', '.join(errores)}")
        print(f"  Tiempo total: {total:.1f}s  -  {datetime.now().strftime('%H:%M:%S')}")
        print(SEP + "\n")
        sys.exit(1)
    else:
        print(f"  Todo OK  -  {total:.1f}s  -  {datetime.now().strftime('%H:%M:%S')}")
        print(SEP + "\n")


if __name__ == "__main__":
    main()
