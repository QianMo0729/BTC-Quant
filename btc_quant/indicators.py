"""技术指标库：基础指标 + 高级指标（ADX / Hurst / VWAP / MACD / StochRSI / OBV / Keltner）。"""
from __future__ import annotations

import math
from typing import Any

import numpy as np


# ─── 基础指标（保留原有实现，numpy 加速） ───


def ema(values: list[float] | np.ndarray, period: int) -> float:
    if len(values) == 0:
        return 0.0
    arr = np.asarray(values, dtype=np.float64)
    alpha = 2.0 / (period + 1)
    result = arr[0]
    for v in arr[1:]:
        result = v * alpha + result * (1.0 - alpha)
    return float(result)


def ema_series(values: np.ndarray, period: int) -> np.ndarray:
    """返回完整 EMA 序列。"""
    alpha = 2.0 / (period + 1)
    out = np.empty_like(values)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = values[i] * alpha + out[i - 1] * (1.0 - alpha)
    return out


def rsi(values: list[float] | np.ndarray, period: int = 14) -> float:
    arr = np.asarray(values, dtype=np.float64)
    if len(arr) <= period:
        return 50.0
    deltas = np.diff(arr[-(period + 1):])
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = gains.mean()
    avg_loss = losses.mean()
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100.0 - 100.0 / (1.0 + rs))


def atr_pct(candles: list[dict[str, Any]], period: int = 14) -> float:
    """ATR 占价格的百分比。"""
    if len(candles) <= period:
        return 0.0
    atr_val = atr_absolute(candles, period)
    current = candles[-1]["close"]
    return atr_val / current * 100 if current else 0.0


def atr_absolute(candles: list[dict[str, Any]], period: int = 14) -> float:
    """ATR 绝对值（价格单位）。"""
    if len(candles) <= period:
        return 0.0
    subset = candles[-period:]
    prev_close = candles[-period - 1]["close"]
    ranges = []
    for c in subset:
        tr = max(c["high"] - c["low"], abs(c["high"] - prev_close), abs(c["low"] - prev_close))
        ranges.append(tr)
        prev_close = c["close"]
    return sum(ranges) / len(ranges)


def ret(values: list[float] | np.ndarray, bars: int) -> float:
    if len(values) <= bars or values[-bars - 1] == 0:
        return 0.0
    return (values[-1] - values[-bars - 1]) / values[-bars - 1] * 100


def score_band(value: float, low: float, ideal_low: float, ideal_high: float, high: float) -> float:
    if value <= low or value >= high:
        return 0.0
    if ideal_low <= value <= ideal_high:
        return 1.0
    if value < ideal_low:
        return max(0.0, (value - low) / (ideal_low - low))
    return max(0.0, (high - value) / (high - ideal_high))


# ─── 高级指标 ───


def adx(candles: list[dict[str, Any]], period: int = 14) -> float:
    """平均方向指数 (ADX, 0-100)。衡量趋势强度。"""
    if len(candles) < period + 2:
        return 25.0
    plus_dm = []
    minus_dm = []
    tr_list = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["high"], candles[i]["low"], candles[i - 1]["close"]
        hd = h - candles[i - 1]["high"]
        ld = candles[i - 1]["low"] - l
        plus_dm.append(hd if hd > ld and hd > 0 else 0.0)
        minus_dm.append(ld if ld > hd and ld > 0 else 0.0)
        tr_list.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(tr_list) < period:
        return 25.0
    # 用 EMA 平滑
    atr_s = ema(tr_list[-period * 2:], period)
    plus_di = ema(plus_dm[-period * 2:], period) / atr_s * 100 if atr_s else 0
    minus_di = ema(minus_dm[-period * 2:], period) / atr_s * 100 if atr_s else 0
    di_sum = plus_di + minus_di
    if di_sum == 0:
        return 0.0
    dx = abs(plus_di - minus_di) / di_sum * 100
    return float(dx)


def hurst_exponent(prices: list[float] | np.ndarray, max_lag: int = 20) -> float:
    """Hurst 指数 (R/S 分析)。>0.5=趋势, <0.5=均值回归, ≈0.5=随机。"""
    arr = np.asarray(prices, dtype=np.float64)
    if len(arr) < max_lag * 4:
        return 0.5
    
    returns = np.diff(arr)
    lags = range(2, max_lag + 1)
    log_rs = []
    log_n = []
    
    for lag in lags:
        n_subseries = len(returns) // lag
        if n_subseries < 1:
            continue
        
        # 将 returns 切片并重塑为 (n_subseries, lag) 的 2D 矩阵以进行向量化计算
        sub_series = returns[:n_subseries * lag].reshape(n_subseries, lag)
        
        # 向量化计算均值、离差和累积和
        means = sub_series.mean(axis=1, keepdims=True)
        devs = sub_series - means
        cumulative = np.cumsum(devs, axis=1)
        
        # 极差 R 和标准差 S
        R = cumulative.max(axis=1) - cumulative.min(axis=1)
        S = sub_series.std(axis=1, ddof=0)
        
        # 过滤标准差为 0 的子序列，进行 R/S 计算
        valid = S > 0
        if np.any(valid):
            rs_vals = R[valid] / S[valid]
            log_rs.append(math.log(rs_vals.mean()))
            log_n.append(math.log(lag))
            
    if len(log_rs) < 3:
        return 0.5
        
    x = np.array(log_n)
    y = np.array(log_rs)
    n = len(x)
    
    denom = (n * (x ** 2).sum() - x.sum() ** 2)
    if denom == 0:
        return 0.5
    slope = (n * (x * y).sum() - x.sum() * y.sum()) / denom
    return float(np.clip(slope, 0.0, 1.0))


def bollinger_bandwidth(closes: list[float] | np.ndarray, period: int = 20, num_std: float = 2.0) -> float:
    """布林带宽度百分比。窄=波动率压缩，宽=波动率扩张。"""
    arr = np.asarray(closes, dtype=np.float64)
    if len(arr) < period:
        return 5.0
    window = arr[-period:]
    middle = window.mean()
    std = window.std(ddof=0)
    if middle == 0:
        return 0.0
    upper = middle + num_std * std
    lower = middle - num_std * std
    return float((upper - lower) / middle * 100)


def rolling_vwap(candles: list[dict[str, Any]], period: int = 24) -> float:
    """滚动 VWAP（成交量加权平均价）。"""
    recent = candles[-period:]
    total_pv = sum(c["close"] * c["volume_usdt"] for c in recent)
    total_vol = sum(c["volume_usdt"] for c in recent)
    return total_pv / total_vol if total_vol else candles[-1]["close"]


def macd_histogram(closes: list[float] | np.ndarray, fast: int = 12, slow: int = 26, signal_period: int = 9) -> dict[str, float]:
    """MACD 柱状图及其斜率。"""
    arr = np.asarray(closes, dtype=np.float64)
    if len(arr) < slow + signal_period:
        return {"macd": 0.0, "signal": 0.0, "histogram": 0.0, "histogram_slope": 0.0}
    ema_fast = ema_series(arr, fast)
    ema_slow = ema_series(arr, slow)
    macd_line = ema_fast - ema_slow
    signal_line = ema_series(macd_line, signal_period)
    hist = macd_line - signal_line
    slope = float(hist[-1] - hist[-2]) if len(hist) >= 2 else 0.0
    return {
        "macd": float(macd_line[-1]),
        "signal": float(signal_line[-1]),
        "histogram": float(hist[-1]),
        "histogram_slope": slope,
    }


def stochastic_rsi(closes: list[float] | np.ndarray, rsi_period: int = 14, stoch_period: int = 14) -> float:
    """随机 RSI (0-100)。比标准 RSI 更灵敏。"""
    arr = np.asarray(closes, dtype=np.float64)
    if len(arr) < rsi_period + stoch_period + 2:
        return 50.0
    # 只计算最后 stoch_period 个点（窗口期内）的 RSI 值，避免计算前面的历史冗余
    rsi_vals = []
    for i in range(len(arr) - stoch_period + 1, len(arr) + 1):
        rsi_vals.append(rsi(arr[:i], rsi_period))
    lowest = min(rsi_vals)
    highest = max(rsi_vals)
    if highest - lowest == 0:
        return 50.0
    return float((rsi_vals[-1] - lowest) / (highest - lowest) * 100)


def obv_trend(candles: list[dict[str, Any]], period: int = 14) -> float:
    """OBV 趋势（归一化斜率，-1 到 1）。"""
    if len(candles) < period + 2:
        return 0.0
    
    closes = np.array([c["close"] for c in candles], dtype=np.float64)
    vols = np.array([c["volume_usdt"] for c in candles], dtype=np.float64)
    
    # 向量化计算 OBV
    directions = np.zeros_like(closes)
    price_diffs = np.diff(closes)
    directions[1:][price_diffs > 0] = 1.0
    directions[1:][price_diffs < 0] = -1.0
    obv = np.cumsum(directions * vols)
    
    recent = obv[-period:]
    if len(recent) < 2:
        return 0.0
    obv_ema_short = ema(recent, 5)
    obv_ema_long = ema(recent, period)
    if obv_ema_long == 0:
        return 0.0
    return float(np.clip((obv_ema_short - obv_ema_long) / abs(obv_ema_long), -1.0, 1.0))


def keltner_position(candles: list[dict[str, Any]], period: int = 20, atr_mult: float = 2.0) -> float:
    """价格在 Keltner 通道中的相对位置 (-1 到 1)。"""
    if len(candles) < period + 1:
        return 0.0
    closes = [c["close"] for c in candles[-period:]]
    middle = sum(closes) / len(closes)
    atr_val = atr_absolute(candles, period)
    upper = middle + atr_mult * atr_val
    lower = middle - atr_mult * atr_val
    width = upper - lower
    if width == 0:
        return 0.0
    current = candles[-1]["close"]
    return float(np.clip((current - middle) / (width / 2), -1.0, 1.0))
