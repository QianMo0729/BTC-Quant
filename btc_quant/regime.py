"""市场状态检测：趋势 / 震荡 / 不确定。"""
from __future__ import annotations

from typing import Any

from btc_quant.indicators import adx, hurst_exponent, bollinger_bandwidth, ema


def detect_regime(candles: list[dict[str, Any]], closes: list[float]) -> dict[str, Any]:
    """
    检测市场状态：
    - trending: ADX > 25 且 Hurst > 0.55 → 使用趋势跟踪
    - mean_reverting: ADX < 20 且 Hurst < 0.45 → 使用均值回归
    - uncertain: 其他 → 保守策略
    """
    adx_val = adx(candles[-30:]) if len(candles) >= 16 else 25.0
    hurst_val = hurst_exponent(closes[-100:]) if len(closes) >= 80 else 0.5
    bb_width = bollinger_bandwidth(closes[-20:]) if len(closes) >= 20 else 5.0

    # 趋势方向：基于 EMA21 斜率
    if len(closes) >= 30:
        ema21_now = ema(closes[-30:], 21)
        ema21_prev = ema(closes[-31:-1], 21) if len(closes) >= 31 else ema21_now
        slope = (ema21_now - ema21_prev) / ema21_prev * 100 if ema21_prev else 0
        if slope > 0.05:
            trend_direction = "up"
        elif slope < -0.05:
            trend_direction = "down"
        else:
            trend_direction = "flat"
    else:
        trend_direction = "flat"

    # 状态判定
    if adx_val > 25 and hurst_val > 0.55:
        regime = "trending"
        # 置信度：越偏离阈值越高
        conf = min(1.0, ((adx_val - 25) / 25 + (hurst_val - 0.55) / 0.45) / 2)
    elif adx_val < 20 and hurst_val < 0.45:
        regime = "mean_reverting"
        conf = min(1.0, ((20 - adx_val) / 20 + (0.45 - hurst_val) / 0.45) / 2)
    else:
        regime = "uncertain"
        conf = 0.3

    return {
        "regime": regime,
        "adx": round(adx_val, 2),
        "hurst": round(hurst_val, 3),
        "bb_width": round(bb_width, 2),
        "trend_direction": trend_direction,
        "confidence": round(conf, 3),
    }
