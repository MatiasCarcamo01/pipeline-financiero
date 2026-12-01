"""Módulo de extracción: descarga precios diarios (OHLCV) desde Yahoo Finance.

Solo extrae y estandariza el formato. No limpia ni calcula métricas
(eso corresponde a transform.py).
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Catálogo de activos: fuente única de verdad.
# Más adelante este mismo catálogo poblará la tabla dim_activos.
# ---------------------------------------------------------------------------
ASSETS: list[dict[str, str]] = [
    # Índices
    {"ticker": "^GSPC", "nombre": "S&P 500", "categoria": "indice", "moneda": "USD"},
    {"ticker": "^IXIC", "nombre": "NASDAQ Composite", "categoria": "indice", "moneda": "USD"},
    # Acciones tech
    {"ticker": "AAPL", "nombre": "Apple", "categoria": "accion", "moneda": "USD"},
    {"ticker": "MSFT", "nombre": "Microsoft", "categoria": "accion", "moneda": "USD"},
    {"ticker": "NVDA", "nombre": "NVIDIA", "categoria": "accion", "moneda": "USD"},
    # Criptomonedas
    {"ticker": "BTC-USD", "nombre": "Bitcoin", "categoria": "cripto", "moneda": "USD"},
    {"ticker": "ETH-USD", "nombre": "Ethereum", "categoria": "cripto", "moneda": "USD"},
    # Divisas
    {"ticker": "USDCLP=X", "nombre": "USD/CLP", "categoria": "divisa", "moneda": "CLP"},
    {"ticker": "EURUSD=X", "nombre": "EUR/USD", "categoria": "divisa", "moneda": "USD"},
]

# Columnas que devuelve la función, ya con los nombres del modelo de datos.
OUTPUT_COLUMNS = ["fecha", "ticker", "apertura", "maximo", "minimo", "cierre", "volumen"]

_RENAME_MAP = {
    "Date": "fecha",
    "Open": "apertura",
    "High": "maximo",
    "Low": "minimo",
    "Close": "cierre",
    "Volume": "volumen",
}


def get_assets_catalog() -> pd.DataFrame:
    """Devuelve el catálogo de activos como DataFrame (futura dim_activos)."""
    return pd.DataFrame(ASSETS)


def _download_single(ticker: str, period: str, retries: int = 3) -> pd.DataFrame:
    """Descarga el histórico de un ticker con reintentos simples.

    Devuelve un DataFrame vacío si no se obtuvieron datos tras los reintentos.
    """
    for attempt in range(1, retries + 1):
        try:
            df = yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=False)
            if not df.empty:
                return df
            logger.warning("Sin datos para %s (intento %d/%d)", ticker, attempt, retries)
        except Exception as exc:  # yfinance puede lanzar errores de red o de parseo
            logger.warning("Error descargando %s (intento %d/%d): %s", ticker, attempt, retries, exc)
        time.sleep(2 * attempt)  # espera creciente entre reintentos
    return pd.DataFrame()


def _standardize(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Convierte la salida cruda de yfinance al formato estándar del proyecto."""
    df = df.reset_index()

    # El índice puede llamarse 'Date' o 'Datetime' según el activo.
    df = df.rename(columns={"Datetime": "Date"})
    df = df.rename(columns=_RENAME_MAP)

    # Quita la zona horaria y deja solo la fecha (YYYY-MM-DD).
    df["fecha"] = pd.to_datetime(df["fecha"], utc=True).dt.tz_localize(None).dt.normalize()
    df["ticker"] = ticker

    return df[OUTPUT_COLUMNS]


def extract_prices(
    tickers: list[str] | None = None,
    period: str = "3mo",
) -> pd.DataFrame:
    """Extrae precios diarios OHLCV para una lista de tickers.

    Args:
        tickers: Lista de tickers. Si es None, usa todo el catálogo ASSETS.
        period: Ventana histórica de yfinance (ej. '1mo', '3mo', '1y').

    Returns:
        DataFrame en formato largo con las columnas de OUTPUT_COLUMNS.
        Lanza RuntimeError si no se pudo descargar ningún activo.
    """
    tickers = tickers or [a["ticker"] for a in ASSETS]
    logger.info("Iniciando extracción de %d activos (periodo=%s)", len(tickers), period)

    frames: list[pd.DataFrame] = []
    failed: list[str] = []

    for ticker in tickers:
        raw = _download_single(ticker, period)
        if raw.empty:
            failed.append(ticker)
            logger.error("No se pudo extraer %s", ticker)
            continue
        frames.append(_standardize(raw, ticker))
        logger.info("OK %-10s -> %d filas", ticker, len(raw))

    if not frames:
        raise RuntimeError("La extracción no devolvió datos para ningún activo.")

    if failed:
        logger.warning("Activos fallidos: %s", ", ".join(failed))

    result = pd.concat(frames, ignore_index=True)
    logger.info("Extracción completa: %d filas, %d activos", len(result), result["ticker"].nunique())
    return result


def save_snapshot(df: pd.DataFrame, output_dir: str = "data") -> tuple[Path, Path]:
    """Guarda una copia temporal en CSV y Parquet para inspección local."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "raw_prices.csv"
    parquet_path = out / "raw_prices.parquet"
    df.to_csv(csv_path, index=False)
    df.to_parquet(parquet_path, index=False)
    logger.info("Snapshot guardado en %s y %s", csv_path, parquet_path)
    return csv_path, parquet_path


if __name__ == "__main__":
    # Prueba local: python -m src.extract
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    data = extract_prices()
    save_snapshot(data)

    print("\n--- Vista previa ---")
    print(data.head(10).to_string(index=False))
    print("\n--- Filas por ticker ---")
    print(data.groupby("ticker").size().to_string())
    print("\n--- Nulos por columna ---")
    print(data.isna().sum().to_string())