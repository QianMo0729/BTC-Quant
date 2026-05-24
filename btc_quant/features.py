"""Leakage-safe feature generation for later meta-labeling research."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np

from btc_quant.indicators import (
    adx, atr_pct, bollinger_bandwidth, ema, hurst_exponent, macd_histogram,
    obv_trend, ret, rolling_vwap, rsi, stochastic_rsi,
)
from btc_quant.market import market_from_candles
from btc_quant.regime import detect_regime
from btc_quant.signal import build_signal


def _safe_gap(a: float, b: float) -> float:
    return (a - b) / b * 100 if b else 0.0


def build_feature_row(candles: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, float | int | str]:
    """Build one feature row using only candles supplied by the caller."""
    if len(candles) < 2:
        raise ValueError("at least two candles are required")

    closes = [float(c["close"]) for c in candles]
    volumes = [float(c.get("volume_usdt", 0.0)) for c in candles]
    current = candles[-1]
    market = market_from_candles(candles, source="features")
    regime = detect_regime(candles, closes)
    signal = build_signal(market, settings, regime)
    macd = macd_histogram(closes)
    vwap = rolling_vwap(candles, min(24, len(candles)))
    ema8 = ema(closes[-80:], 8)
    ema21 = ema(closes[-80:], 21)
    ema55 = ema(closes[-100:], 55)
    vol_window = np.array(volumes[-24:], dtype=np.float64)
    vol_mean = float(vol_window.mean()) if len(vol_window) else 0.0
    vol_std = float(vol_window.std()) if len(vol_window) else 0.0
    volume_z = (volumes[-1] - vol_mean) / vol_std if vol_std else 0.0
    high24 = max(c["high"] for c in candles[-24:])
    low24 = min(c["low"] for c in candles[-24:])
    dt = datetime.fromisoformat(current["ts"])
    spread_pct = ((float(market["ask"]) - float(market["bid"])) / float(market["last"]) * 100) if market["last"] else 0.0

    row: dict[str, float | int | str] = {
        "ts": current["ts"],
        "ret_1h": ret(closes, 1),
        "ret_3h": ret(closes, 3),
        "ret_6h": ret(closes, 6),
        "ret_12h": ret(closes, 12),
        "ret_24h": ret(closes, 24),
        "ret_72h": ret(closes, 72),
        "realized_vol_6h": float(np.std(np.diff(closes[-7:]) / np.array(closes[-7:-1])) * 100) if len(closes) >= 7 else 0.0,
        "realized_vol_24h": float(np.std(np.diff(closes[-25:]) / np.array(closes[-25:-1])) * 100) if len(closes) >= 25 else 0.0,
        "atr_pct": atr_pct(candles),
        "bb_width": bollinger_bandwidth(closes),
        "ema8_21_gap": _safe_gap(ema8, ema21),
        "ema21_55_gap": _safe_gap(ema21, ema55),
        "ema_slope_21": _safe_gap(ema(closes[-30:], 21), ema(closes[-31:-1], 21)) if len(closes) >= 31 else 0.0,
        "adx": adx(candles[-30:]),
        "hurst": hurst_exponent(closes[-100:]) if len(closes) >= 80 else 0.5,
        "rsi14": rsi(closes),
        "stoch_rsi": stochastic_rsi(closes),
        "macd_hist": macd["histogram"],
        "macd_slope": macd["histogram_slope"],
        "volume_z_24h": float(volume_z),
        "volume_ratio_24h": volumes[-1] / vol_mean if vol_mean else 1.0,
        "obv_slope": obv_trend(candles),
        "vwap_deviation": _safe_gap(float(current["close"]), vwap),
        "drawdown_24h": _safe_gap(float(current["close"]), high24),
        "rebound_24h": _safe_gap(float(current["close"]), low24),
        "spread_pct": spread_pct,
        "hour_of_day": dt.hour,
        "day_of_week": dt.weekday(),
        "regime_label": regime["regime"],
        "regime_confidence": regime["confidence"],
        "multi_tf_alignment": 0.0,
    }

    for name, value in signal["raw_factors"].items():
        row[f"raw_factor_{name}"] = value
    for name, value in signal["factors"].items():
        row[f"weighted_factor_{name}"] = value
    return row


def build_feature_series(
    candles: list[dict[str, Any]],
    settings: dict[str, Any],
    start_index: int = 80,
) -> list[dict[str, float | int | str]]:
    """Build feature rows by slicing candles up to each row index."""
    rows = []
    for idx in range(max(1, start_index), len(candles)):
        rows.append(build_feature_row(candles[:idx + 1], settings))
    return rows
