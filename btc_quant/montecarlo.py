"""蒙特卡洛模拟验证策略稳健性。"""
from __future__ import annotations

import numpy as np
from typing import Any


def monte_carlo_validation(trades: list[dict[str, Any]], n_simulations: int = 1000,
                           initial_capital: float = 50.0) -> dict[str, Any]:
    """打乱交易 PnL 顺序，评估策略的概率稳健性。"""
    closed_pnls = [t["pnl"] for t in trades if t.get("side") == "sell" and "pnl" in t]
    if len(closed_pnls) < 3:
        return {
            "median_return": 0.0, "worst_5pct": 0.0, "best_5pct": 0.0,
            "probability_of_profit": 0.0, "n_simulations": 0, "n_trades": len(closed_pnls),
        }
    pnls = np.array(closed_pnls, dtype=np.float64)
    rng = np.random.default_rng(42)
    finals = np.empty(n_simulations)
    for i in range(n_simulations):
        shuffled = rng.permutation(pnls)
        finals[i] = initial_capital + shuffled.sum()
    returns = (finals - initial_capital) / initial_capital * 100
    return {
        "median_return": round(float(np.median(returns)), 3),
        "worst_5pct": round(float(np.percentile(returns, 5)), 3),
        "best_5pct": round(float(np.percentile(returns, 95)), 3),
        "probability_of_profit": round(float(np.mean(finals > initial_capital) * 100), 2),
        "n_simulations": n_simulations,
        "n_trades": len(closed_pnls),
    }
