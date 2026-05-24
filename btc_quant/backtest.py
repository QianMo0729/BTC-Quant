"""回测引擎：防未来函数 + Walk-Forward 优化 + 增强指标。"""
from __future__ import annotations

import itertools
from decimal import Decimal
from typing import Any

import numpy as np

from btc_quant.config import DEFAULT_SETTINGS
from btc_quant.baselines import run_baseline_suite
from btc_quant.data_provider import validate_candles
from btc_quant.utils import dec, usdt, as_float
from btc_quant.market import market_from_candles
from btc_quant.signal import build_signal
from btc_quant.regime import detect_regime
from btc_quant.execution import ExecutionModel, clone_settings, market_from_execution_price
from btc_quant.montecarlo import monte_carlo_validation


def run_backtest_from_candles(
    candles: list[dict[str, Any]], settings: dict[str, Any],
    warmup: int = 60, start_index: int | None = None,
    end_index: int | None = None,
) -> dict[str, Any]:
    """防泄漏 1H 回测：candle i close 出信号, candle i+1 open 成交。"""
    warmup = max(5, min(int(warmup), len(candles) - 3))
    trade_start = max(warmup, int(start_index) if start_index is not None else warmup)
    trade_end = min(len(candles) - 1, int(end_index) if end_index is not None else len(candles) - 1)
    if trade_end <= trade_start:
        raise ValueError("not enough candles for leakage-safe backtest")

    cfg = clone_settings(settings)
    execution_model = ExecutionModel(cfg)
    cash = dec(cfg["initial_cash"])
    initial = dec(cfg["initial_cash"])
    position: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []
    equity: list[dict[str, Any]] = []
    last_signal: dict[str, Any] | None = None
    holding_hours: list[float] = []

    for signal_idx in range(trade_start, trade_end):
        history = candles[:signal_idx + 1]
        next_candle = candles[signal_idx + 1]
        decision_market = market_from_candles(history, source="backtest")

        # 市场状态检测
        closes_hist = [float(c["close"]) for c in history]
        regime_info = detect_regime(history, closes_hist) if cfg.get("regime_filter_enabled", True) else None
        signal = build_signal(decision_market, cfg, regime_info)

        fill_open = float(next_candle["open"])
        fill_market = execution_model.market_from_price(fill_open, decision_market["symbol"])
        mark_close = dec(next_candle["close"])

        if position:
            qty = dec(position["quantity"])
            sell_exe = execution_model.execution_for("sell", fill_market, qty)
            net_value = sell_exe.notional - sell_exe.fee
            pnl_pct = float((net_value - dec(position["cost_amount"])) / dec(position["cost_amount"]) * Decimal("100"))
            high_water = max(dec(position["high_water_price"]), dec(history[-1]["close"]))
            position["high_water_price"] = float(high_water)
            high_water_drop = float((dec(history[-1]["close"]) - high_water) / high_water * Decimal("100"))
            held_hours = signal_idx - int(position["entry_index"])

            sell_reason = None
            if pnl_pct <= cfg["stop_loss_pct"]:
                sell_reason = f"backtest stop loss {pnl_pct:.2f}%"
            elif pnl_pct >= cfg["take_profit_pct"]:
                sell_reason = f"backtest take profit {pnl_pct:.2f}%"
            elif high_water_drop <= -cfg["trailing_stop_pct"]:
                sell_reason = f"backtest trailing stop {high_water_drop:.2f}%"
            elif signal["score"] <= cfg["sell_score_threshold"]:
                sell_reason = f"backtest weak score {signal['score']:.2f}"
            elif held_hours >= cfg["max_hold_hours"] and pnl_pct > 0:
                sell_reason = f"backtest max hold {held_hours}h"

            if sell_reason:
                cash = usdt(cash + net_value)
                realized = usdt(net_value - dec(position["cost_amount"]))
                trades.append({
                    "ts": next_candle["ts"], "side": "sell",
                    "fill_price": as_float(sell_exe.fill_price),
                    "quantity": as_float(sell_exe.quantity),
                    "notional": as_float(sell_exe.notional),
                    "fee": as_float(sell_exe.fee),
                    "pnl": as_float(realized),
                    "reason": sell_reason,
                })
                holding_hours.append(held_hours)
                position = None

        if position is None and signal["score"] >= cfg["buy_score_threshold"]:
            trade_stats = {"win_rate": 0.5, "avg_win": 1.0, "avg_loss": 1.0, "sufficient": False}
            _, buy_exe = execution_model.buy_quantity(
                cash, fill_market, signal["score"], trade_stats, history,
            )
            if buy_exe is not None:
                cash = usdt(cash - buy_exe.notional - buy_exe.fee)
                cost_amount = usdt(buy_exe.notional + buy_exe.fee)
                position = {
                    "quantity": as_float(buy_exe.quantity),
                    "avg_cost_price": as_float(cost_amount / buy_exe.quantity),
                    "cost_amount": as_float(cost_amount),
                    "entry_index": signal_idx + 1,
                    "high_water_price": fill_open,
                }
                trades.append({
                    "ts": next_candle["ts"], "side": "buy",
                    "fill_price": as_float(buy_exe.fill_price),
                    "quantity": as_float(buy_exe.quantity),
                    "notional": as_float(buy_exe.notional),
                    "fee": as_float(buy_exe.fee),
                    "pnl": 0.0,
                    "reason": f"backtest score {signal['score']:.2f}",
                })

        position_value = Decimal("0.00")
        unrealized = Decimal("0.00")
        if position:
            qty = dec(position["quantity"])
            mark_market = execution_model.market_from_price(mark_close, decision_market["symbol"])
            mark_exe = execution_model.execution_for("sell", mark_market, qty)
            position_value = usdt(mark_exe.notional - mark_exe.fee)
            unrealized = usdt(position_value - dec(position["cost_amount"]))

        net_assets = usdt(cash + position_value)
        equity.append({
            "ts": next_candle["ts"],
            "net_assets": as_float(net_assets),
            "cash": as_float(cash),
            "position_value": as_float(position_value),
            "unrealized": as_float(unrealized),
            "signal_score": signal["score"],
        })
        last_signal = signal

    # 计算增强指标
    final_assets = dec(equity[-1]["net_assets"])
    equity_arr = np.array([e["net_assets"] for e in equity], dtype=np.float64)
    returns_arr = np.diff(equity_arr) / equity_arr[:-1]

    max_eq = np.maximum.accumulate(equity_arr)
    drawdowns = (equity_arr - max_eq) / max_eq * 100
    max_drawdown = float(drawdowns.min())

    closed = [t for t in trades if t["side"] == "sell"]
    wins = [t for t in closed if t["pnl"] > 0]
    total_fees = sum(dec(t["fee"]) for t in trades)
    gross_profit = sum(t["pnl"] for t in closed if t["pnl"] > 0)
    gross_loss = abs(sum(t["pnl"] for t in closed if t["pnl"] < 0))

    # Sharpe / Sortino / Calmar
    if len(returns_arr) > 1 and returns_arr.std() > 0:
        sharpe = float(returns_arr.mean() / returns_arr.std() * np.sqrt(8760))
    else:
        sharpe = 0.0
    downside = returns_arr[returns_arr < 0]
    if len(downside) > 1 and downside.std() > 0:
        sortino = float(returns_arr.mean() / downside.std() * np.sqrt(8760))
    else:
        sortino = sharpe
    total_return = float((final_assets - initial) / initial * Decimal("100"))
    calmar = total_return / abs(max_drawdown) if max_drawdown != 0 else total_return
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (999.0 if gross_profit > 0 else 0.0)

    return {
        "summary": {
            "bars": len(candles),
            "warmup_bars": warmup,
            "tested_bars": len(equity),
            "trade_start_ts": candles[trade_start]["ts"],
            "trade_end_ts": candles[trade_end]["ts"],
            "initial_cash": as_float(initial),
            "final_assets": as_float(final_assets),
            "total_return_pct": round(total_return, 3),
            "max_drawdown_pct": round(max_drawdown, 3),
            "trade_count": len(trades),
            "closed_trades": len(closed),
            "win_rate_pct": round(len(wins) / len(closed) * 100, 2) if closed else 0.0,
            "total_fees": as_float(usdt(total_fees)),
            "last_score": last_signal["score"] if last_signal else 0,
            "sharpe_ratio": round(sharpe, 3),
            "sortino_ratio": round(sortino, 3),
            "calmar_ratio": round(calmar, 3),
            "profit_factor": round(profit_factor, 3),
            "avg_trade_duration_hours": round(
                sum(holding_hours) / len(holding_hours), 1) if holding_hours else 0,
            "gross_profit": round(gross_profit, 2),
            "gross_loss": round(gross_loss, 2),
        },
        "equity": equity,
        "trades": trades,
        "leakage_control": "signal uses candle i close and earlier; fill occurs at candle i+1 open",
    }


def backtest_score(summary: dict[str, Any]) -> float:
    """用 Calmar ratio + profit factor 替代简单收益率评分。"""
    calmar = summary.get("calmar_ratio", 0)
    pf = summary.get("profit_factor", 0)
    wr = summary.get("win_rate_pct", 0) / 100
    trade_penalty = max(0, 3 - int(summary.get("closed_trades", 0))) * 0.35
    return calmar * 0.4 + pf * 0.3 + wr * 0.2 + summary.get("total_return_pct", 0) * 0.1 - trade_penalty


def run_buy_hold_benchmark(candles: list, settings: dict, warmup: int,
                           start_index: int | None = None,
                           end_index: int | None = None) -> dict[str, Any]:
    warmup = max(5, min(int(warmup), len(candles) - 3))
    trade_start = max(warmup, int(start_index) if start_index is not None else warmup)
    trade_end = min(len(candles) - 1, int(end_index) if end_index is not None else len(candles) - 1)
    if trade_end <= trade_start:
        raise ValueError("not enough candles for buy-and-hold benchmark")
    cfg = clone_settings(settings)
    execution_model = ExecutionModel(cfg)
    initial = dec(cfg["initial_cash"])
    cash = initial
    entry_open = dec(candles[trade_start + 1]["open"])
    exit_close = dec(candles[trade_end]["close"])
    entry_market = market_from_execution_price(entry_open)
    exit_market = market_from_execution_price(exit_close)
    trade_cash = max(
        Decimal("0.00"),
        min(cash - dec(cfg["min_cash_buffer"]), initial * dec(cfg["max_position_pct"])),
    )
    buy_preview = execution_model.execution_for("buy", entry_market, Decimal("1"))
    sell_preview = execution_model.execution_for("sell", exit_market, Decimal("1"))
    if trade_cash < dec(cfg["min_trade_usdt"]):
        return {
            "name": "buy_hold_same_position_cap",
            "entry_ts": candles[trade_start + 1]["ts"],
            "exit_ts": candles[trade_end]["ts"],
            "entry_price": as_float(buy_preview.fill_price),
            "exit_price": as_float(sell_preview.fill_price),
            "quantity": 0.0,
            "initial_cash": as_float(initial),
            "final_assets": as_float(initial),
            "total_return_pct": 0.0,
            "total_fees": 0.0,
            "position_cap_pct": float(dec(cfg["max_position_pct"]) * Decimal("100")),
            "reason": "available cash is below min_trade_usdt",
        }
    _, buy_exe = execution_model.buy_quantity(cash, entry_market, score=100.0, candles=None)
    if buy_exe is None:
        final_assets = initial
        qty = Decimal("0")
        sell_exe = execution_model.execution_for("sell", exit_market, qty)
    else:
        qty = buy_exe.quantity
        cash = usdt(cash - buy_exe.notional - buy_exe.fee)
        sell_exe = execution_model.execution_for("sell", exit_market, qty)
        final_assets = usdt(cash + sell_exe.notional - sell_exe.fee)
    return {
        "name": "buy_hold_same_position_cap",
        "entry_ts": candles[trade_start + 1]["ts"],
        "exit_ts": candles[trade_end]["ts"],
        "entry_price": as_float(buy_exe.fill_price if buy_exe else buy_preview.fill_price),
        "exit_price": as_float(sell_exe.fill_price),
        "quantity": as_float(qty),
        "initial_cash": as_float(initial),
        "final_assets": as_float(final_assets),
        "total_return_pct": round(float((final_assets - initial) / initial * Decimal("100")), 3),
        "total_fees": as_float(usdt((buy_exe.fee if buy_exe else Decimal("0")) + sell_exe.fee)),
        "position_cap_pct": float(dec(cfg["max_position_pct"]) * Decimal("100")),
    }


def settings_with_strategy_params(settings: dict, params: dict) -> dict:
    cfg = clone_settings(settings)
    for key, value in params.items():
        cfg[key] = value
    return cfg


def optimize_strategy_params(candles: list, settings: dict, warmup: int) -> dict[str, Any]:
    """参数搜索：用 itertools.product 替代 6 层嵌套。"""
    if len(candles) < warmup + 90:
        return {"enabled": False, "reason": "历史 K 线太少，跳过参数搜索", "candidates": []}

    split_index = max(warmup + 24, int(len(candles) * 0.65))
    grids = {
        "buy_score_threshold": [62.0, 68.0],
        "sell_score_threshold": [40.0, 45.0],
        "stop_loss_pct": [-2.0, -3.0],
        "take_profit_pct": [3.2],
        "trailing_stop_pct": [1.8],
        "buy_cash_fraction": [0.35],
    }

    train_candidates = []
    for combo in itertools.product(*grids.values()):
        params = dict(zip(grids.keys(), combo))
        if params["sell_score_threshold"] >= params["buy_score_threshold"] - 8:
            continue
        cfg = settings_with_strategy_params(settings, params)
        train = run_backtest_from_candles(candles, cfg, warmup=warmup, end_index=split_index)
        score = backtest_score(train["summary"])
        train_candidates.append({
            "params": params,
            "train_summary": train["summary"],
            "train_score": round(score, 4),
        })

    top_train = sorted(train_candidates, key=lambda x: x["train_score"], reverse=True)[:8]
    evaluated = []
    for candidate in top_train:
        cfg = settings_with_strategy_params(settings, candidate["params"])
        test = run_backtest_from_candles(candles, cfg, warmup=warmup, start_index=split_index)
        full = run_backtest_from_candles(candles, cfg, warmup=warmup)
        item = {
            **candidate,
            "test_summary": test["summary"],
            "full_summary": full["summary"],
            "test_score": round(backtest_score(test["summary"]), 4),
        }
        item["robust"] = (
            item["train_summary"]["total_return_pct"] > 0
            and item["test_summary"]["total_return_pct"] > 0
            and item["full_summary"]["total_return_pct"] > 0
            and item["test_summary"]["closed_trades"] >= 1
        )
        evaluated.append(item)

    robust = [x for x in evaluated if x["robust"]]
    best = robust[0] if robust else (evaluated[0] if evaluated else None)
    return {
        "enabled": True,
        "split_index": split_index,
        "train_bars": split_index - warmup,
        "test_bars": len(candles) - split_index,
        "best": best,
        "candidates": evaluated[:5],
        "robust_candidate_found": bool(robust),
    }


def run_research_backtest(candles: list, settings: dict) -> dict[str, Any]:
    warmup = int(settings.get("backtest_warmup_bars", 60))
    current = run_backtest_from_candles(candles, settings, warmup=warmup)
    current["benchmark"] = run_buy_hold_benchmark(candles, settings, current["summary"]["warmup_bars"])
    current["baselines"] = run_baseline_suite(
        candles, settings, current["summary"]["warmup_bars"], current["benchmark"], current["summary"],
    )
    current["data_quality"] = validate_candles(candles)
    current["optimization"] = (
        optimize_strategy_params(candles, settings, current["summary"]["warmup_bars"])
        if settings.get("optimization_enabled", True)
        else {"enabled": False, "reason": "参数搜索已关闭", "candidates": []}
    )
    current["montecarlo"] = monte_carlo_validation(
        current["trades"],
        initial_capital=float(dec(settings["initial_cash"])),
    )
    return current
