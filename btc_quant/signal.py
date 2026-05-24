"""可插拔 14 因子信号引擎：支持市场状态自适应权重。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from btc_quant.indicators import (
    ema, rsi, atr_pct, ret, score_band,
    adx, rolling_vwap, macd_histogram, stochastic_rsi, obv_trend,
)


@dataclass
class Factor:
    name: str
    compute: Callable[..., float]
    base_weight: float
    regime_mult: dict[str, float] = field(default_factory=lambda: {
        "trending": 1.0, "mean_reverting": 1.0, "uncertain": 1.0
    })


def _compute_trend_alignment(market: dict, closes: list, settings: dict) -> float:
    ema8 = ema(closes[-80:], 8)
    ema21 = ema(closes[-80:], 21)
    ema55 = ema(closes[-100:], 55)
    last = float(market["last"])
    return (
        0.45 * (1 if last > ema21 else 0)
        + 0.35 * (1 if ema8 > ema21 else 0)
        + 0.20 * (1 if ema21 > ema55 else 0)
    )


def _compute_momentum(market: dict, closes: list, settings: dict) -> float:
    return (
        score_band(ret(closes, 1), -1.5, -0.2, 1.2, 3.5) * 0.25
        + score_band(ret(closes, 4), -3.0, 0.1, 2.8, 7.0) * 0.35
        + score_band(ret(closes, 24), -7.0, -1.0, 5.5, 14.0) * 0.40
    )


def _compute_volatility(market: dict, closes: list, settings: dict) -> float:
    candles = market["candles"]
    return score_band(atr_pct(candles), 0.15, 0.45, 1.8, 4.5)


def _compute_volume(market: dict, closes: list, settings: dict) -> float:
    candles = market["candles"]
    volumes = [float(c["volume_usdt"]) for c in candles]
    avg_vol = sum(volumes[-24:]) / min(24, len(volumes))
    vol_ratio = volumes[-1] / avg_vol if avg_vol else 1.0
    return score_band(vol_ratio, 0.35, 0.8, 2.5, 6.0)


def _compute_liquidity(market: dict, closes: list, settings: dict) -> float:
    last = float(market["last"])
    spread = ((float(market["ask"]) - float(market["bid"])) / last * 100) if last else 0
    return score_band(spread, 0.0, 0.0, 0.035, 0.18)


def _compute_rsi(market: dict, closes: list, settings: dict) -> float:
    return score_band(rsi(closes), 22, 38, 64, 82)


def _compute_drawdown(market: dict, closes: list, settings: dict) -> float:
    candles = market["candles"]
    last = float(market["last"])
    high24 = max(c["high"] for c in candles[-24:])
    low24 = min(c["low"] for c in candles[-24:])
    drawdown24 = (last - high24) / high24 * 100 if high24 else 0
    rebound = (last - low24) / low24 * 100 if low24 else 0
    return (
        score_band(abs(drawdown24), 0, 0, 4.5, 12.0) * 0.55
        + score_band(rebound, 0, 0.8, 7.0, 18.0) * 0.45
    )


def _compute_cost(market: dict, closes: list, settings: dict) -> float:
    last = float(market["last"])
    spread_pct = ((float(market["ask"]) - float(market["bid"])) / last * 100) if last else 0
    cost = settings["taker_fee_rate"] * 2 * 100 + settings["slippage_rate"] * 2 * 100 + spread_pct
    return score_band(cost, 0.0, 0.0, 0.38, 0.9)


def _compute_adx_filter(market: dict, closes: list, settings: dict) -> float:
    adx_val = adx(market["candles"][-30:])
    return score_band(adx_val, 10, 20, 40, 60)


def _compute_vwap_bias(market: dict, closes: list, settings: dict) -> float:
    vwap = rolling_vwap(market["candles"])
    last = float(market["last"])
    deviation = (last - vwap) / vwap * 100 if vwap else 0
    # 价格在 VWAP 上方适度偏离 → 看多
    return score_band(deviation, -3.0, -0.5, 1.5, 5.0)


def _compute_macd_momentum(market: dict, closes: list, settings: dict) -> float:
    macd = macd_histogram(closes)
    hist = macd["histogram"]
    slope = macd["histogram_slope"]
    # 柱状图为正且斜率向上 → 动量加速
    if hist > 0 and slope > 0:
        return min(1.0, 0.6 + slope / 100)
    elif hist > 0:
        return 0.4
    elif hist < 0 and slope > 0:
        return 0.3  # 转正中
    return 0.1


def _compute_stoch_rsi(market: dict, closes: list, settings: dict) -> float:
    srsi = stochastic_rsi(closes)
    # 超卖区买入机会，超买区风险
    return score_band(srsi, 5, 15, 65, 90)


def _compute_volume_divergence(market: dict, closes: list, settings: dict) -> float:
    candles = market["candles"]
    obv = obv_trend(candles)
    price_trend = 1.0 if closes[-1] > closes[-5] else -1.0 if closes[-1] < closes[-5] else 0.0
    # OBV 方向与价格一致 → 高分
    if (obv > 0.1 and price_trend > 0) or (obv < -0.1 and price_trend < 0):
        return 0.9
    elif abs(obv) < 0.1:
        return 0.5
    return 0.2  # 背离


def _compute_regime_confidence(market: dict, closes: list, settings: dict) -> float:
    """市场状态越清晰越好。此因子依赖外部传入的 regime_info。"""
    return 0.5  # 默认值，由 SignalEngine 覆盖


# ─── 14 因子注册表 ───

DEFAULT_FACTORS = [
    Factor("trend_alignment", _compute_trend_alignment, 14,
           {"trending": 1.5, "mean_reverting": 0.6, "uncertain": 1.0}),
    Factor("momentum_stack", _compute_momentum, 12,
           {"trending": 1.3, "mean_reverting": 0.6, "uncertain": 1.0}),
    Factor("volatility_control", _compute_volatility, 10,
           {"trending": 0.9, "mean_reverting": 1.1, "uncertain": 1.0}),
    Factor("volume_confirmation", _compute_volume, 8,
           {"trending": 1.0, "mean_reverting": 1.0, "uncertain": 1.0}),
    Factor("liquidity_spread", _compute_liquidity, 8,
           {"trending": 1.0, "mean_reverting": 1.0, "uncertain": 1.0}),
    Factor("rsi_balance", _compute_rsi, 8,
           {"trending": 0.6, "mean_reverting": 1.5, "uncertain": 1.0}),
    Factor("drawdown_control", _compute_drawdown, 8,
           {"trending": 0.8, "mean_reverting": 1.2, "uncertain": 1.0}),
    Factor("cost_efficiency", _compute_cost, 8,
           {"trending": 1.0, "mean_reverting": 1.0, "uncertain": 1.0}),
    Factor("adx_filter", _compute_adx_filter, 6,
           {"trending": 1.3, "mean_reverting": 0.7, "uncertain": 1.0}),
    Factor("vwap_bias", _compute_vwap_bias, 6,
           {"trending": 1.1, "mean_reverting": 1.1, "uncertain": 1.0}),
    Factor("macd_momentum", _compute_macd_momentum, 5,
           {"trending": 1.3, "mean_reverting": 0.7, "uncertain": 1.0}),
    Factor("stoch_rsi_signal", _compute_stoch_rsi, 5,
           {"trending": 0.8, "mean_reverting": 1.3, "uncertain": 1.0}),
    Factor("volume_divergence", _compute_volume_divergence, 4,
           {"trending": 1.0, "mean_reverting": 1.0, "uncertain": 1.0}),
    Factor("regime_confidence", _compute_regime_confidence, 4,
           {"trending": 1.0, "mean_reverting": 1.0, "uncertain": 1.0}),
]


class SignalEngine:
    """可插拔多因子信号引擎。"""

    def __init__(self, factors: list[Factor] | None = None):
        self.factors = factors or DEFAULT_FACTORS

    @staticmethod
    def factor_weight(factor: Factor, settings: dict[str, Any]) -> float:
        weights = settings.get("factor_weights") or {}
        value = weights.get(factor.name, factor.base_weight)
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            return factor.base_weight

    def compute_signal(self, market: dict, settings: dict,
                       regime_info: dict | None = None) -> dict[str, Any]:
        candles = market["candles"]
        closes = [float(c["close"]) for c in candles]
        regime = (regime_info or {}).get("regime", "uncertain")
        regime_conf = (regime_info or {}).get("confidence", 0.5)

        factors_result: dict[str, float] = {}
        raw_factors: dict[str, float] = {}

        for f in self.factors:
            if f.name == "regime_confidence":
                raw_val = regime_conf
            else:
                raw_val = f.compute(market, closes, settings)

            regime_mult = f.regime_mult.get(regime, 1.0)
            weight = self.factor_weight(f, settings)
            weighted = round(raw_val * weight * regime_mult, 2)
            factors_result[f.name] = weighted
            raw_factors[f.name] = round(raw_val, 3)

        score = round(sum(factors_result.values()), 2)

        if score >= settings.get("buy_score_threshold", 66):
            verdict = "buy"
            reason = "趋势、动量、波动和成本因子通过，允许小仓位试探"
        elif score <= settings.get("sell_score_threshold", 43):
            verdict = "sell"
            reason = "因子分低于卖出阈值，风险收益不合算"
        else:
            verdict = "hold"
            reason = "分数处在观察区间，等待更清晰信号"

        # 指标摘要
        ema8 = ema(closes[-80:], 8)
        ema21 = ema(closes[-80:], 21)
        ema55 = ema(closes[-100:], 55)
        from btc_quant.indicators import atr_pct as _atr_pct

        return {
            "symbol": market["symbol"],
            "score": score,
            "verdict": verdict,
            "reason": reason,
            "factors": factors_result,
            "raw_factors": raw_factors,
            "indicators": {
                "ema8": round(ema8, 2),
                "ema21": round(ema21, 2),
                "ema55": round(ema55, 2),
                "rsi14": round(rsi(closes), 2),
                "atr14_pct": round(_atr_pct(candles), 3),
                "ret1h": round(ret(closes, 1), 3),
                "ret4h": round(ret(closes, 4), 3),
                "ret24h": round(ret(closes, 24), 3),
                "drawdown24": round(
                    (float(market["last"]) - max(c["high"] for c in candles[-24:])) /
                    max(c["high"] for c in candles[-24:]) * 100 if candles else 0, 3),
                "volume_ratio": round(
                    ([float(c["volume_usdt"]) for c in candles][-1] /
                     (sum(float(c["volume_usdt"]) for c in candles[-24:]) / 24))
                    if candles else 1.0, 3),
                "spread_pct": round(
                    ((float(market["ask"]) - float(market["bid"])) / float(market["last"]) * 100)
                    if float(market["last"]) else 0, 4),
            },
        }


# ─── 向后兼容函数 ───

_default_engine = SignalEngine()


def build_signal(market: dict[str, Any], settings: dict[str, Any],
                 regime_info: dict | None = None) -> dict[str, Any]:
    """向后兼容的信号生成函数。"""
    return _default_engine.compute_signal(market, settings, regime_info)
