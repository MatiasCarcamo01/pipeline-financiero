"""Orquestador del pipeline ETL: extract -> transform -> load.

Uso:
    python -m src.main               # pipeline completo
    python -m src.main --dry-run     # extrae y transforma, sin cargar a la base
    python -m src.main --period 1y   # cambia la ventana histórica
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time

from dotenv import load_dotenv

from src.extract import extract_prices, get_assets_catalog
from src.load import get_engine, init_schema, load_all, table_counts
from src.transform import transform_prices

logger = logging.getLogger("pipeline")


def setup_logging() -> None:
    """Configura el logging global según LOG_LEVEL (por defecto INFO)."""
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )


def run_pipeline(period: str, dry_run: bool = False) -> None:
    """Ejecuta el flujo ETL completo.

    Raises:
        Exception: cualquier error de extracción, validación o carga se propaga
        hacia main(), que lo registra y devuelve un código de salida distinto de 0.
    """
    start = time.perf_counter()
    logger.info("=== Inicio del pipeline (periodo=%s, dry_run=%s) ===", period, dry_run)

    # 1) EXTRACT
    raw = extract_prices(period=period)

    # 2) TRANSFORM
    facts, report = transform_prices(raw)
    logger.info("Resumen de calidad: %d filas rechazadas de %d", report.rejected, report.rows_in)

    # 3) LOAD
    if dry_run:
        logger.info("Modo dry-run: se omite la carga a la base de datos")
    else:
        engine = get_engine()
        init_schema(engine)
        load_all(engine, get_assets_catalog(), facts)
        logger.info("Filas actuales en la base: %s", table_counts(engine))

    logger.info("=== Pipeline finalizado OK en %.1fs ===", time.perf_counter() - start)


def main() -> int:
    """Punto de entrada. Devuelve 0 si todo salió bien y 1 si hubo un error."""
    load_dotenv()
    setup_logging()

    parser = argparse.ArgumentParser(description="Pipeline ETL del monitor financiero diario")
    parser.add_argument("--period", default=os.getenv("HISTORY_PERIOD", "3mo"),
                        help="Ventana histórica de yfinance (ej. 1mo, 3mo, 1y)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Extrae y transforma sin cargar a la base de datos")
    args = parser.parse_args()

    try:
        run_pipeline(period=args.period, dry_run=args.dry_run)
    except Exception:
        logger.exception("El pipeline falló")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())