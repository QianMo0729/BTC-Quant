"""多时间框架分析：1H → 4H → 日线趋势对齐。"""
from __future__ import annotations

from typing import Any

from btc_quant.indicators import ema


def aggregate_candles(candles_1h: list[dict[str, Any]], period: int = 4) -> list[dict[str, Any]]:
    """将 1H K 线聚合为更高时间框架。"""
    result = []
    for i in range(0, len(candles_1h) - period + 1, period):
        chunk = candles_1h[i:i + period]
        result.append({
            "ts": chunk[-1]["ts"],
            "open": chunk[0]["open"],
            "high": max(c["high"] for c in chunk),
            "low": min(c["low"] for c in chunk),
            "close": chunk[-1]["close"],
            "volume_btc": sum(c.get("volume_btc", 0) for c in chunk),
            "volume_usdt": sum(c.get("volume_usdt", 0) for c in chunk),
        })
    return result


def _trend_direction(closes: list[float], fast: int = 21, slow: int = 55) -> str:
    """基于 EMA 交叉判断趋势方向。"""
    if len(closes) < slow:
        return "flat"
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    if ema_fast > ema_slow * 1.001:
        return "up"
    elif ema_fast < ema_slow * 0.999:
        return "down"
    return "flat"


def multi_tf_confirmation(candles_1h: list[dict[str, Any]], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    多时间框架趋势确认。
    只有 2/3 以上时间框架趋势一致时才允许交易。
    """
    closes_1h = [c["close"] for c in candles_1h]
    trend_1h = _trend_direction(closes_1h[-80:], 21, 55)

    candles_4h = aggregate_candles(candles_1h, 4)
    closes_4h = [c["close"] for c in candles_4h]
    trend_4h = _trend_direction(closes_4h[-60:], 10, 30) if len(closes_4h) >= 30 else trend_1h

    candles_daily = aggregate_candles(candles_1h, 24)
    closes_daily = [c["close"] for c in candles_daily]
    trend_daily = _trend_direction(closes_daily[-40:], 5, 15) if len(closes_daily) >= 15 else trend_4h

    # 计算一致性
    trends = [trend_1h, trend_4h, trend_daily]
    up_count = trends.count("up")
    down_count = trends.count("down")
    max_agree = max(up_count, down_count)
    alignment = max_agree / 3.0

    return {
        "trend_1h": trend_1h,
        "trend_4h": trend_4h,
        "trend_daily": trend_daily,
        "alignment_score": round(alignment, 3),
        "can_trade": max_agree >= 2,
        "dominant_trend": "up" if up_count > down_count else "down" if down_count > up_count else "flat",
    }
