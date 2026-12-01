"""Módulo de carga: escribe en PostgreSQL de forma idempotente (UPSERT).

El esquema vive en sql/schema.sql; aquí solo se aplica y se cargan datos.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import MetaData, Table, create_engine, func, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

logger = logging.getLogger(__name__)

VIEWS_PATH = Path("sql/views.sql")
SCHEMA_PATH = Path("sql/schema.sql")
CHUNK_SIZE = 500

# Métricas derivadas: si el valor nuevo es NULL (ventana incompleta), se
# conserva el valor ya guardado en lugar de borrarlo.
METRIC_COLS = ("retorno_diario_pct", "media_movil_7d", "media_movil_30d", "volatilidad_30d")


def get_engine(database_url: str | None = None) -> Engine:
    """Crea el engine de SQLAlchemy a partir de DATABASE_URL (.env o variable de entorno)."""
    load_dotenv()  # no sobrescribe variables ya definidas (útil en GitHub Actions)
    url = database_url or os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("Falta DATABASE_URL (revisa tu .env o los GitHub Secrets).")

    # Normaliza el prefijo y fija el driver (psycopg2) de forma explícita,
    # para no depender del driver por defecto de cada versión de SQLAlchemy.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]

    # pool_pre_ping reconecta si la base "dormida" (free tier) cerró la conexión.
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 15})


def init_schema(
    engine: Engine,
    schema_path: Path = SCHEMA_PATH,
    views_path: Path = VIEWS_PATH,
) -> None:
    """Aplica el esquema y las vistas analíticas (ambos idempotentes)."""
    with engine.begin() as conn:
        for path in (schema_path, views_path):
            conn.exec_driver_sql(Path(path).read_text(encoding="utf-8"))
            logger.info("Aplicado %s", path)


def _to_records(df: pd.DataFrame) -> list[dict]:
    """DataFrame -> lista de dicts con tipos nativos de Python y NaN convertido a None."""
    cleaned = df.astype(object).where(df.notna(), None)
    return cleaned.to_dict(orient="records")


def _upsert(
    conn: Connection,
    table: Table,
    records: list[dict],
    conflict_cols: tuple[str, ...],
    coalesce_cols: tuple[str, ...] = (),
) -> int:
    """INSERT ... ON CONFLICT (...) DO UPDATE en lotes. Devuelve las filas enviadas.

    Cada lote se envía como un único INSERT multi-fila (un solo viaje a la base).
    """
    if not records:
        return 0

    for i in range(0, len(records), CHUNK_SIZE):
        chunk = records[i : i + CHUNK_SIZE]
        stmt = pg_insert(table).values(chunk)

        update: dict = {}
        for col in table.columns:
            name = col.name
            if name in conflict_cols:
                continue
            if name == "cargado_en":
                update[name] = func.now()
            elif name in coalesce_cols:
                update[name] = func.coalesce(stmt.excluded[name], table.c[name])
            else:
                update[name] = stmt.excluded[name]

        conn.execute(stmt.on_conflict_do_update(index_elements=list(conflict_cols), set_=update))
    return len(records)


def load_all(engine: Engine, catalog: pd.DataFrame, facts: pd.DataFrame) -> None:
    """Carga dim_activos y fact_precios_diarios en una sola transacción.

    Raises:
        ValueError: si hay tickers en `facts` que no existen en `catalog`.
    """
    unknown = set(facts["ticker"]) - set(catalog["ticker"])
    if unknown:
        raise ValueError(f"Tickers sin registro en el catálogo: {sorted(unknown)}")

    # Reflexión: lee las tablas reales de la base (fuente de verdad = schema.sql).
    meta = MetaData()
    dim = Table("dim_activos", meta, autoload_with=engine)
    fact = Table("fact_precios_diarios", meta, autoload_with=engine)

    with engine.begin() as conn:  # commit al salir; rollback si hay excepción
        n_dim = _upsert(conn, dim, _to_records(catalog), ("ticker",))
        n_fact = _upsert(
            conn, fact, _to_records(facts), ("fecha", "ticker"), coalesce_cols=METRIC_COLS
        )
    logger.info("Carga completa: %d activos y %d precios enviados (UPSERT)", n_dim, n_fact)


def table_counts(engine: Engine) -> dict[str, int]:
    """Cuenta filas por tabla (útil para verificar idempotencia)."""
    tables = ("dim_activos", "fact_precios_diarios")  # constantes: sin riesgo de inyección
    with engine.connect() as conn:
        return {t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar_one() for t in tables}


if __name__ == "__main__":
    # Prueba local: python -m src.load
    # Carga el snapshot limpio DOS veces para demostrar que es idempotente.
    from src.extract import get_assets_catalog

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    engine = get_engine()
    init_schema(engine)

    facts_df = pd.read_parquet("data/clean_prices.parquet")
    catalog_df = get_assets_catalog()

    for run in (1, 2):
        load_all(engine, catalog_df, facts_df)
        print(f"Ejecución {run} -> filas en la base: {table_counts(engine)}")