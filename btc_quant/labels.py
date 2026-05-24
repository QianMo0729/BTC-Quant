"""Triple-barrier labels for primary long events."""
from __future__ import annotations

from typing import Any

from btc_quant.execution import market_from_execution_price, round_trip_cost_pct
from btc_quant.indicators import atr_pct


def triple_barrier_labels(
    candles: list[dict[str, Any]],
    event_indices: list[int],
    settings: dict[str, Any],
    pt_mult: float = 1.5,
    sl_mult: float = 1.0,
    horizon_bars: int = 24,
    min_profit_after_cost_pct: float = 0.50,
) -> list[dict[str, Any]]:
    """Label long events using profit-taking, stop-loss and vertical barriers.

    Event features are assumed to be computed at candle ``i``. A trade can only
    enter on candle ``i + 1`` open, then future highs/lows are inspected for the
    label. This keeps feature generation and labeling responsibilities separate.
    """
    labels: list[dict[str, Any]] = []
    for event_idx in event_indices:
        entry_idx = event_idx + 1
        if event_idx < 0 or entry_idx >= len(candles):
            continue
        history = candles[:event_idx + 1]
        entry = float(candles[entry_idx]["open"])
        cost = round_trip_cost_pct(market_from_execution_price(entry), settings)
        atr = atr_pct(history)
        pt_pct = max(min_profit_after_cost_pct, pt_mult * atr, 2 * cost)
        sl_pct = max(cost, sl_mult * atr)
        end_idx = min(len(candles) - 1, entry_idx + horizon_bars)
        label = 0
        exit_idx = end_idx
        exit_reason = "vertical_barrier"
        exit_price = float(candles[end_idx]["close"])

        for idx in range(entry_idx, end_idx + 1):
            high_ret = (float(candles[idx]["high"]) - entry) / entry * 100
            low_ret = (float(candles[idx]["low"]) - entry) / entry * 100
            if high_ret >= pt_pct:
                label = 1
                exit_idx = idx
                exit_reason = "take_profit"
                exit_price = entry * (1 + pt_pct / 100)
                break
            if low_ret <= -sl_pct:
                label = 0
                exit_idx = idx
                exit_reason = "stop_loss"
                exit_price = entry * (1 - sl_pct / 100)
                break

        net_return = (exit_price - entry) / entry * 100 - cost
        if exit_reason == "vertical_barrier" and net_return < min_profit_after_cost_pct:
            label = 0
        labels.append({
            "event_index": event_idx,
            "entry_index": entry_idx,
            "exit_index": exit_idx,
            "label": label,
            "exit_reason": exit_reason,
            "entry_price": round(entry, 2),
            "exit_price": round(exit_price, 2),
            "return_after_cost_pct": round(net_return, 4),
            "pt_pct": round(pt_pct, 4),
            "sl_pct": round(sl_pct, 4),
            "round_trip_cost_pct": round(cost, 4),
        })
    return labels
