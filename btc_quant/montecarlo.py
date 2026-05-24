"""蒙特卡洛模拟验证策略稳健性。"""
from __future__ import annotations

import numpy as np
from typing import Any


def _max_drawdown_depth(equity_path: np.ndarray) -> float:
    running_max = np.maximum.accumulate(equity_path)
    drawdown = (running_max - equity_path) / running_max * 100
    return float(drawdown.max()) if len(drawdown) else 0.0


def _longest_loss_streak(pnls: np.ndarray) -> int:
    longest = 0
    current = 0
    for pnl in pnls:
        if pnl < 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def monte_carlo_validation(trades: list[dict[str, Any]], n_simulations: int = 1000,
                           initial_capital: float = 50.0) -> dict[str, Any]:
    """Bootstrap 交易路径，评估最终收益、路径回撤和连亏风险。"""
    closed_pnls = [t["pnl"] for t in trades if t.get("side") == "sell" and "pnl" in t]
    if len(closed_pnls) < 3:
        return {
            "median_final_return_pct": 0.0,
            "p05_final_return_pct": 0.0,
            "p95_final_return_pct": 0.0,
            "median_max_drawdown_pct": 0.0,
            "p95_max_drawdown_pct": 0.0,
            "loss_probability": 0.0,
            "probability_equity_below_95pct_initial": 0.0,
            "longest_loss_streak_p95": 0,
            "n_simulations": 0,
            "n_trades": len(closed_pnls),
            "median_return": 0.0,
            "worst_5pct": 0.0,
            "best_5pct": 0.0,
            "probability_of_profit": 0.0,
        }
    pnls = np.array(closed_pnls, dtype=np.float64)
    rng = np.random.default_rng(42)
    finals = np.empty(n_simulations)
    returns = np.empty(n_simulations)
    max_drawdowns = np.empty(n_simulations)
    below_95 = np.empty(n_simulations, dtype=np.bool_)
    loss_streaks = np.empty(n_simulations)

    for i in range(n_simulations):
        sampled = rng.choice(pnls, size=len(pnls), replace=True)
        equity_path = initial_capital + np.cumsum(sampled)
        finals[i] = equity_path[-1]
        returns[i] = (finals[i] - initial_capital) / initial_capital * 100
        max_drawdowns[i] = _max_drawdown_depth(np.insert(equity_path, 0, initial_capital))
        below_95[i] = bool(np.any(equity_path <= initial_capital * 0.95))
        loss_streaks[i] = _longest_loss_streak(sampled)

    median_return = round(float(np.median(returns)), 3)
    p05_return = round(float(np.percentile(returns, 5)), 3)
    p95_return = round(float(np.percentile(returns, 95)), 3)
    probability_of_profit = round(float(np.mean(finals > initial_capital) * 100), 2)

    return {
        "median_final_return_pct": median_return,
        "p05_final_return_pct": p05_return,
        "p95_final_return_pct": p95_return,
        "median_max_drawdown_pct": round(-float(np.median(max_drawdowns)), 3),
        "p95_max_drawdown_pct": round(-float(np.percentile(max_drawdowns, 95)), 3),
        "loss_probability": round(float(np.mean(finals < initial_capital) * 100), 2),
        "probability_equity_below_95pct_initial": round(float(np.mean(below_95) * 100), 2),
        "longest_loss_streak_p95": int(np.percentile(loss_streaks, 95)),
        "n_simulations": n_simulations,
        "n_trades": len(closed_pnls),
        "median_return": median_return,
        "worst_5pct": p05_return,
        "best_5pct": p95_return,
        "probability_of_profit": probability_of_profit,
    }
