"""Simple baseline strategies that share the production execution model."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable

import numpy as np

from btc_quant.execution import ExecutionModel
from btc_quant.indicators import ema, rsi
from btc_quant.market import market_from_candles
from btc_quant.regime import detect_regime
from btc_quant.signal import build_signal
from btc_quant.utils import as_float, dec, usdt


SignalFn = Callable[[list[dict[str, Any]], dict[str, Any]], bool]


def _summary(name: str, initial: Decimal, equity: list[float], trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not equity:
        return {"name": name, "final_assets": as_float(initial), "total_return_pct": 0.0, "max_drawdown_pct": 0.0,
                "trade_count": 0, "closed_trades": 0, "win_rate_pct": 0.0, "total_fees": 0.0}
    equity_arr = np.array(equity, dtype=np.float64)
    max_eq = np.maximum.accumulate(equity_arr)
    drawdowns = (equity_arr - max_eq) / max_eq * 100
    closed = [t for t in trades if t["side"] == "sell"]
    wins = [t for t in closed if t.get("pnl", 0.0) > 0]
    final_assets = dec(equity[-1])
    return {
        "name": name,
        "final_assets": as_float(final_assets),
        "total_return_pct": round(float((final_assets - initial) / initial * Decimal("100")), 3),
        "max_drawdown_pct": round(float(drawdowns.min()), 3),
        "trade_count": len(trades),
        "closed_trades": len(closed),
        "win_rate_pct": round(len(wins) / len(closed) * 100, 2) if closed else 0.0,
        "total_fees": as_float(usdt(sum(dec(t["fee"]) for t in trades))),
    }


def run_long_flat_baseline(
    name: str,
    candles: list[dict[str, Any]],
    settings: dict[str, Any],
    warmup: int,
    wants_long: SignalFn,
) -> dict[str, Any]:
    cfg = settings.copy()
    cfg["factor_weights"] = settings["factor_weights"].copy()
    model = ExecutionModel(cfg)
    initial = dec(cfg["initial_cash"])
    cash = initial
    position: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []
    equity: list[float] = []

    for idx in range(warmup, len(candles) - 1):
        history = candles[:idx + 1]
        next_candle = candles[idx + 1]
        fill_market = model.market_from_price(next_candle["open"])
        target_long = wants_long(history, cfg)

        if position and not target_long:
            sell_exe = model.execution_for("sell", fill_market, dec(position["quantity"]))
            cash = usdt(cash + sell_exe.notional - sell_exe.fee)
            pnl = usdt(sell_exe.notional - sell_exe.fee - dec(position["cost_amount"]))
            trades.append({"side": "sell", "ts": next_candle["ts"], "fee": as_float(sell_exe.fee), "pnl": as_float(pnl)})
            position = None

        if position is None and target_long:
            _, buy_exe = model.buy_quantity(cash, fill_market, score=100.0, candles=None)
            if buy_exe is not None:
                cash = usdt(cash - buy_exe.notional - buy_exe.fee)
                cost_amount = usdt(buy_exe.notional + buy_exe.fee)
                position = {"quantity": as_float(buy_exe.quantity), "cost_amount": as_float(cost_amount)}
                trades.append({"side": "buy", "ts": next_candle["ts"], "fee": as_float(buy_exe.fee), "pnl": 0.0})

        position_value = Decimal("0.00")
        if position:
            mark_exe = model.execution_for("sell", model.market_from_price(next_candle["close"]), dec(position["quantity"]))
            position_value = usdt(mark_exe.notional - mark_exe.fee)
        equity.append(as_float(usdt(cash + position_value)))

    return _summary(name, initial, equity, trades)


def run_dca_baseline(candles: list[dict[str, Any]], settings: dict[str, Any], warmup: int, interval_bars: int = 24) -> dict[str, Any]:
    cfg = settings.copy()
    cfg["factor_weights"] = settings["factor_weights"].copy()
    model = ExecutionModel(cfg)
    initial = dec(cfg["initial_cash"])
    cash = initial
    quantity = Decimal("0")
    cost_amount = Decimal("0")
    trades: list[dict[str, Any]] = []
    equity: list[float] = []

    for idx in range(warmup, len(candles) - 1):
        next_candle = candles[idx + 1]
        fill_market = model.market_from_price(next_candle["open"])
        current_cost_cap = initial * dec(cfg["max_position_pct"])
        if (idx - warmup) % interval_bars == 0 and cost_amount < current_cost_cap:
            _, buy_exe = model.buy_quantity(cash, fill_market, score=100.0, candles=None)
            if buy_exe is not None and cost_amount + buy_exe.notional + buy_exe.fee <= current_cost_cap:
                cash = usdt(cash - buy_exe.notional - buy_exe.fee)
                quantity += buy_exe.quantity
                cost_amount += buy_exe.notional + buy_exe.fee
                trades.append({"side": "buy", "ts": next_candle["ts"], "fee": as_float(buy_exe.fee), "pnl": 0.0})
        position_value = Decimal("0.00")
        if quantity > 0:
            mark_exe = model.execution_for("sell", model.market_from_price(next_candle["close"]), quantity)
            position_value = usdt(mark_exe.notional - mark_exe.fee)
        equity.append(as_float(usdt(cash + position_value)))

    return _summary("dca_24h", initial, equity, trades)


def ema_cross_signal(history: list[dict[str, Any]], settings: dict[str, Any]) -> bool:
    closes = [c["close"] for c in history]
    return len(closes) >= 30 and ema(closes[-40:], 8) > ema(closes[-60:], 21)


def rsi_mean_reversion_signal(history: list[dict[str, Any]], settings: dict[str, Any]) -> bool:
    closes = [c["close"] for c in history]
    value = rsi(closes)
    previous = settings.setdefault("_rsi_baseline_long", False)
    current = True if value < 35 else False if value > 60 else previous
    settings["_rsi_baseline_long"] = current
    return current


def donchian_breakout_signal(history: list[dict[str, Any]], settings: dict[str, Any]) -> bool:
    if len(history) < 25:
        return False
    close = history[-1]["close"]
    high20 = max(c["high"] for c in history[-21:-1])
    low10 = min(c["low"] for c in history[-11:-1])
    previous = settings.setdefault("_donchian_baseline_long", False)
    current = True if close >= high20 else False if close <= low10 else previous
    settings["_donchian_baseline_long"] = current
    return current


def factor_signal_without_regime(history: list[dict[str, Any]], settings: dict[str, Any]) -> bool:
    market = market_from_candles(history, source="baseline")
    return build_signal(market, settings, None)["score"] >= settings["buy_score_threshold"]


def factor_signal_with_regime(history: list[dict[str, Any]], settings: dict[str, Any]) -> bool:
    market = market_from_candles(history, source="baseline")
    closes = [float(c["close"]) for c in history]
    regime = detect_regime(history, closes) if settings.get("regime_filter_enabled", True) else None
    return build_signal(market, settings, regime)["score"] >= settings["buy_score_threshold"]


def run_baseline_suite(
    candles: list[dict[str, Any]],
    settings: dict[str, Any],
    warmup: int,
    buy_hold: dict[str, Any],
    current_summary: dict[str, Any],
) -> dict[str, Any]:
    baselines = {
        "buy_hold": buy_hold,
        "dca_24h": run_dca_baseline(candles, settings, warmup),
        "ema_8_21_cross": run_long_flat_baseline("ema_8_21_cross", candles, settings, warmup, ema_cross_signal),
        "rsi_35_60_mean_reversion": run_long_flat_baseline("rsi_35_60_mean_reversion", candles, settings, warmup, rsi_mean_reversion_signal),
        "donchian_20_breakout": run_long_flat_baseline("donchian_20_breakout", candles, settings, warmup, donchian_breakout_signal),
        "factor_14_no_regime": run_long_flat_baseline("factor_14_no_regime", candles, settings, warmup, factor_signal_without_regime),
        "factor_14_with_regime": {
            "name": "factor_14_with_regime",
            "final_assets": current_summary["final_assets"],
            "total_return_pct": current_summary["total_return_pct"],
            "max_drawdown_pct": current_summary["max_drawdown_pct"],
            "trade_count": current_summary["trade_count"],
            "closed_trades": current_summary["closed_trades"],
            "win_rate_pct": current_summary["win_rate_pct"],
            "total_fees": current_summary["total_fees"],
        },
    }
    ranked = sorted(baselines.values(), key=lambda item: item.get("total_return_pct", 0), reverse=True)
    return {"items": baselines, "ranked": ranked, "best": ranked[0] if ranked else None}
