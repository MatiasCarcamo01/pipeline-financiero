"""Pruebas unitarias de transform.py: calidad de datos y métricas."""

from datetime import date

import pandas as pd
import pytest

from src.transform import transform_prices


def make_df(ticker: str = "AAA", n: int = 40, start: float = 100.0) -> pd.DataFrame:
    """Serie sintética: el cierre sube 1 punto por día (fácil de verificar a mano)."""
    cierre = [start + i for i in range(n)]
    return pd.DataFrame({
        "fecha": pd.date_range("2026-01-01", periods=n, freq="D"),
        "ticker": ticker,
        "apertura": cierre,
        "maximo": [c + 1 for c in cierre],
        "minimo": [c - 1 for c in cierre],
        "cierre": cierre,
        "volumen": 1000,
    })


def test_retorno_diario():
    out, _ = transform_prices(make_df())
    assert pd.isna(out["retorno_diario_pct"].iloc[0])
    assert out["retorno_diario_pct"].iloc[1] == pytest.approx(1.0)  # (101/100 - 1) * 100


def test_media_movil_7d_valor_y_ventana():
    out, _ = transform_prices(make_df())
    assert out["media_movil_7d"].iloc[:6].isna().all()
    assert out["media_movil_7d"].iloc[6] == pytest.approx(103.0)  # promedio de 100..106


def test_ventanas_no_se_cruzan_entre_tickers():
    raw = pd.concat([make_df("AAA"), make_df("BBB", start=500.0)], ignore_index=True)
    out, _ = transform_prices(raw)
    for _, grupo in out.groupby("ticker"):
        assert grupo["media_movil_7d"].isna().sum() == 6
        assert grupo["media_movil_30d"].isna().sum() == 29
        assert grupo["retorno_diario_pct"].isna().sum() == 1


def test_rechaza_precios_no_positivos():
    raw = make_df()
    raw.loc[5, "cierre"] = 0
    out, report = transform_prices(raw)
    assert report.non_positive == 1
    assert len(out) == len(raw) - 1


def test_elimina_duplicados():
    raw = pd.concat([make_df(), make_df().iloc[[0]]], ignore_index=True)
    out, report = transform_prices(raw)
    assert report.duplicates == 1
    assert len(out) == 40


def test_freno_de_emergencia_si_hay_demasiados_rechazos():
    raw = make_df()
    raw.loc[:9, "cierre"] = -1  # 25 % de filas inválidas
    with pytest.raises(ValueError):
        transform_prices(raw)


def test_fecha_es_tipo_date():
    out, _ = transform_prices(make_df())
    assert isinstance(out["fecha"].iloc[0], date)