"""Módulo de transformación: limpieza, validación de calidad y métricas.

Recibe el DataFrame crudo de extract.py y devuelve un DataFrame listo
para cargar en fact_precios_diarios, junto con un reporte de calidad.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

PRICE_COLS = ["apertura", "maximo", "minimo", "cierre"]
CRITICAL_COLS = ["fecha", "ticker", *PRICE_COLS]

SMA_SHORT = 7
SMA_LONG = 30
VOL_WINDOW = 30
MAX_REJECTED_PCT = 0.10  # si se rechaza más de este % de filas, se aborta

FACT_COLUMNS = [
    "fecha", "ticker", "apertura", "maximo", "minimo", "cierre", "volumen",
    "retorno_diario_pct", "media_movil_7d", "media_movil_30d", "volatilidad_30d",
]


@dataclass
class QualityReport:
    """Resumen de la validación de calidad.

    Los contadores por regla pueden solaparse (una fila puede incumplir
    varias reglas); `rejected` cuenta filas únicas descartadas.
    """

    rows_in: int = 0
    rows_out: int = 0
    duplicates: int = 0
    null_critical: int = 0
    non_positive: int = 0
    inconsistent_range: int = 0

    @property
    def rejected(self) -> int:
        return self.rows_in - self.rows_out

    def log(self) -> None:
        logger.info(
            "Calidad: entrada=%d salida=%d rechazadas=%d "
            "(duplicadas=%d, nulos=%d, precio<=0=%d, rango_incoherente=%d)",
            self.rows_in, self.rows_out, self.rejected,
            self.duplicates, self.null_critical, self.non_positive, self.inconsistent_range,
        )


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Normaliza fechas a medianoche sin zona horaria y limpia los tickers."""
    out = df.copy()
    out["fecha"] = pd.to_datetime(out["fecha"], errors="coerce").dt.normalize()
    out["ticker"] = out["ticker"].astype(str).str.strip().str.upper()
    return out


def validate_quality(df: pd.DataFrame) -> tuple[pd.DataFrame, QualityReport]:
    """Elimina filas inválidas y devuelve el DataFrame limpio y un reporte.

    Raises:
        ValueError: si el porcentaje de filas rechazadas supera MAX_REJECTED_PCT.
    """
    report = QualityReport(rows_in=len(df))

    # 1) Duplicados por clave natural (fecha, ticker): nos quedamos con el último.
    deduped = df.drop_duplicates(subset=["fecha", "ticker"], keep="last")
    report.duplicates = len(df) - len(deduped)
    df = deduped

    # 2) Reglas de validación (las comparaciones con NaN dan False, por eso
    #    los nulos se evalúan aparte).
    mask_null = df[CRITICAL_COLS].isna().any(axis=1)
    mask_nonpos = (df[PRICE_COLS] <= 0).any(axis=1)
    mask_range = df["maximo"] < df["minimo"]

    report.null_critical = int(mask_null.sum())
    report.non_positive = int(mask_nonpos.sum())
    report.inconsistent_range = int(mask_range.sum())

    invalid = mask_null | mask_nonpos | mask_range
    if invalid.any():
        logger.warning("Filas rechazadas (muestra):\n%s", df[invalid].head().to_string(index=False))
    clean = df[~invalid].copy()

    # 3) Volumen: nulo o negativo se trata como 0 (divisas suelen venir en 0).
    clean["volumen"] = clean["volumen"].fillna(0).clip(lower=0).astype("int64")

    report.rows_out = len(clean)
    report.log()

    if report.rows_in and report.rejected / report.rows_in > MAX_REJECTED_PCT:
        raise ValueError(
            f"Se rechazó {report.rejected}/{report.rows_in} filas "
            f"(> {MAX_REJECTED_PCT:.0%}). Se aborta para no cargar datos dudosos."
        )
    return clean, report


def compute_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Calcula retorno diario %, medias móviles (7d, 30d) y volatilidad 30d por ticker."""
    out = df.sort_values(["ticker", "fecha"]).reset_index(drop=True)
    by_ticker = out.groupby("ticker")

    # Retorno diario % = (cierre_t / cierre_t-1 - 1) * 100, dentro de cada ticker.
    out["retorno_diario_pct"] = (out["cierre"] / by_ticker["cierre"].shift(1) - 1) * 100

    # Medias móviles: min_periods = ventana, así no se publican promedios parciales.
    out["media_movil_7d"] = by_ticker["cierre"].transform(
        lambda s: s.rolling(SMA_SHORT, min_periods=SMA_SHORT).mean()
    )
    out["media_movil_30d"] = by_ticker["cierre"].transform(
        lambda s: s.rolling(SMA_LONG, min_periods=SMA_LONG).mean()
    )

    # Volatilidad: desviación estándar de los retornos diarios % (sin anualizar).
    out["volatilidad_30d"] = out.groupby("ticker")["retorno_diario_pct"].transform(
        lambda s: s.rolling(VOL_WINDOW, min_periods=VOL_WINDOW).std()
    )

    # Redondeo: elimina el ruido de coma flotante (ej. 7635.470215) sin
    # perder precisión útil en divisas (que necesitan decimales).
    out[PRICE_COLS + ["media_movil_7d", "media_movil_30d"]] = out[
        PRICE_COLS + ["media_movil_7d", "media_movil_30d"]
    ].round(6)
    out[["retorno_diario_pct", "volatilidad_30d"]] = out[
        ["retorno_diario_pct", "volatilidad_30d"]
    ].round(4)
    return out


def transform_prices(raw: pd.DataFrame) -> tuple[pd.DataFrame, QualityReport]:
    """Pipeline de transformación completo: normaliza, valida y calcula métricas."""
    logger.info("Iniciando transformación (%d filas de entrada)", len(raw))
    df = normalize(raw)
    df, report = validate_quality(df)
    df = compute_metrics(df)

    # Fecha como objeto date (YYYY-MM-DD): compatible directo con una columna DATE.
    df["fecha"] = df["fecha"].dt.date
    result = df[FACT_COLUMNS]
    logger.info("Transformación completa: %d filas listas para cargar", len(result))
    return result, report


if __name__ == "__main__":
    # Prueba local: python -m src.transform
    # Lee el snapshot de extract.py, así no se vuelve a descargar nada.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    raw_df = pd.read_parquet("data/raw_prices.parquet")
    clean_df, _ = transform_prices(raw_df)

    out_dir = Path("data")
    clean_df.to_csv(out_dir / "clean_prices.csv", index=False)
    clean_df.to_parquet(out_dir / "clean_prices.parquet", index=False)

    print("\n--- Últimas 5 filas de BTC-USD ---")
    print(clean_df[clean_df["ticker"] == "BTC-USD"].tail(5).to_string(index=False))
    print("\n--- Nulos por columna (esperados en ventanas iniciales) ---")
    print(clean_df.isna().sum().to_string())