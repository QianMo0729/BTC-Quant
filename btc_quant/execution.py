"""交易执行：动态仓位管理 + 智能止盈止损 + Chandelier Exit。"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import numpy as np

from btc_quant.utils import now_iso, dec, usdt, btc_qty, price_q, as_float
from btc_quant.indicators import atr_absolute, atr_pct


@dataclass
class Execution:
    quote_price: Decimal
    fill_price: Decimal
    quantity: Decimal
    notional: Decimal
    fee: Decimal
    slippage_cost: Decimal


def estimated_spread(price: float | Decimal) -> Decimal:
    """估算回测/基准成交用的 bid/ask spread。"""
    return max(dec(price) * Decimal("0.00008"), Decimal("0.5"))


def market_from_execution_price(
    fill_open: float | Decimal,
    symbol: str = "BTC-USDT",
    source: str = "backtest-fill",
) -> dict[str, Any]:
    """从回测开盘价构造与实时盘口形状一致的 market 字典。"""
    last = price_q(fill_open)
    spread = estimated_spread(last)
    return {
        "symbol": symbol,
        "last": as_float(last),
        "bid": as_float(price_q(last - spread / 2)),
        "ask": as_float(price_q(last + spread / 2)),
        "source": source,
    }


def execution_for(side: str, market: dict, quantity: Decimal, settings: dict) -> Execution:
    """计算交易执行细节（含滑点和手续费）。"""
    quote_px = dec(market["ask"] if side == "buy" else market["bid"])
    slip = dec(settings["slippage_rate"])
    raw_fill = quote_px * (Decimal("1") + slip if side == "buy" else Decimal("1") - slip)
    fill_px = price_q(raw_fill)
    qty = btc_qty(quantity)
    notional = usdt(fill_px * qty)
    fee_rate = dec(settings["taker_fee_rate"] if settings["use_taker_fee"] else settings["maker_fee_rate"])
    fee = usdt(notional * fee_rate)
    reference = usdt(quote_px * qty)
    return Execution(price_q(quote_px), fill_px, qty, notional, fee, usdt(abs(notional - reference)))


def bt_execution(side: str, fill_open: float, quantity: Decimal, settings: dict) -> Execution:
    """回测专用执行函数（使用共享估算盘口和执行模型）。"""
    return execution_for(side, market_from_execution_price(fill_open), quantity, settings)


@dataclass
class ExecutionModel:
    """共享执行模型，供模拟盘、回测和基准策略复用。"""

    settings: dict[str, Any]

    def market_from_price(self, fill_open: float | Decimal, symbol: str = "BTC-USDT") -> dict[str, Any]:
        return market_from_execution_price(fill_open, symbol=symbol)

    def execution_for(self, side: str, market: dict, quantity: Decimal) -> Execution:
        return execution_for(side, market, quantity, self.settings)

    def execution_for_price(self, side: str, fill_open: float | Decimal, quantity: Decimal) -> Execution:
        return bt_execution(side, float(fill_open), quantity, self.settings)

    def buy_quantity(
        self,
        cash: Decimal,
        market: dict,
        score: float = 70.0,
        trade_stats: dict | None = None,
        candles: list | None = None,
    ) -> tuple[Decimal, Execution | None]:
        return buy_quantity(cash, market, self.settings, score, trade_stats, candles)


# ─── 动态仓位管理 ───


def volatility_adjusted_size(equity: float, entry_price: float, atr_abs: float,
                              base_risk_pct: float = 0.02) -> float:
    """基于 ATR 的仓位大小：每笔交易风险恒定为权益的 base_risk_pct。"""
    if atr_abs <= 0 or entry_price <= 0:
        return 0.0
    stop_distance = atr_abs * 2.0  # 2 倍 ATR 止损距离
    risk_amount = equity * base_risk_pct
    position_value = risk_amount / (stop_distance / entry_price)
    return position_value / entry_price  # BTC 数量


def signal_scaled_size(base_size: float, score: float, buy_threshold: float,
                       max_score: float = 100.0) -> float:
    """信号强度缩放：分数越高仓位越大（50%-100%）。"""
    if score <= buy_threshold:
        return 0.0
    strength = min(1.0, (score - buy_threshold) / (max_score - buy_threshold))
    return base_size * (0.5 + 0.5 * strength)


def kelly_cap(equity: float, win_rate: float, avg_win: float, avg_loss: float,
              fraction: float = 0.25) -> float:
    """Quarter-Kelly 仓位上限。"""
    if avg_loss <= 0:
        return equity * 0.15
    b = avg_win / avg_loss
    kelly = (b * win_rate - (1.0 - win_rate)) / b
    kelly = max(0.0, kelly) * fraction
    return equity * min(kelly, 0.25)  # 硬上限 25%


def smart_position_size(equity: float, entry_price: float, candles: list,
                        score: float, buy_threshold: float,
                        trade_stats: dict, settings: dict) -> float:
    """综合三层仓位决策，取最小值。"""
    atr_abs = atr_absolute(candles)

    # 层1: 波动率调整
    vol_size = volatility_adjusted_size(equity, entry_price, atr_abs)

    # 层2: 信号强度缩放
    base_frac = equity * settings.get("buy_cash_fraction", 0.35) / entry_price
    sig_size = signal_scaled_size(base_frac, score, buy_threshold)

    # 层3: Kelly 上限
    if trade_stats.get("sufficient", False):
        kelly_limit = kelly_cap(
            equity, trade_stats["win_rate"],
            trade_stats["avg_win"], trade_stats["avg_loss"]
        ) / entry_price
    else:
        kelly_limit = equity * 0.35 / entry_price  # 数据不足时用默认

    # 传统上限
    max_pos = equity * settings.get("max_position_pct", 0.7) / entry_price

    # 取最小值（最保守）
    final = min(vol_size, sig_size, kelly_limit, max_pos)
    return max(0.0, final)


# ─── 智能止盈止损 ───


def chandelier_exit(highest_high: float, atr_abs: float, multiplier: float = 3.0) -> float:
    """Chandelier Exit：从最高点回撤 N 倍 ATR 触发止损。"""
    return highest_high - atr_abs * multiplier


def dynamic_stop_pct(regime: str, atr_pct_val: float, base_stop: float = -2.4) -> float:
    """基于市场状态的动态止损百分比。"""
    if regime == "trending":
        return base_stop * 1.5  # 趋势中给更多空间
    elif regime == "mean_reverting":
        return base_stop * 0.6  # 震荡中快速止损
    return base_stop


def time_decay_stop(initial_stop_pct: float, hours_held: float, max_hours: float = 96) -> float:
    """持仓时间越长止损越紧。"""
    decay = min(1.0, hours_held / max_hours)
    adjusted = initial_stop_pct * (1 - decay * 0.5)
    return max(adjusted, initial_stop_pct * 0.4)  # 不会紧过初始值的 40%


def tiered_take_profit(pnl_pct: float, atr_pct_val: float) -> tuple[float, str | None]:
    """
    智能分级止盈：基于 ATR 倍数。
    返回 (卖出比例 0-1, 原因) 或 (0, None)。
    """
    atr_mult = max(1.0, atr_pct_val)  # 至少 1%
    if pnl_pct >= 8 * atr_mult:
        return 1.0, f"全部止盈：盈亏 {pnl_pct:.2f}% ≥ 8×ATR"
    elif pnl_pct >= 5 * atr_mult:
        return 0.5, f"止盈 50%：盈亏 {pnl_pct:.2f}% ≥ 5×ATR"
    elif pnl_pct >= 3 * atr_mult:
        return 0.3, f"部分止盈 30%：盈亏 {pnl_pct:.2f}% ≥ 3×ATR"
    return 0.0, None


# ─── 交易记录与执行 ───


def position_age_hours(opened_at: str) -> float:
    """计算持仓时间（小时）。修复时区问题。"""
    try:
        opened = datetime.fromisoformat(opened_at)
        now = datetime.now().astimezone()
        # 确保都有时区
        if opened.tzinfo is None:
            now = now.replace(tzinfo=None)
        return max(0.0, (now - opened).total_seconds() / 3600)
    except (ValueError, TypeError):
        return 0.0


def record_trade(conn: sqlite3.Connection, side: str, market: dict,
                 exe: Execution, cash_after: Decimal, reason: str) -> None:
    conn.execute(
        """INSERT INTO trades(ts, side, symbol, quote_price, fill_price, quantity, notional,
           fee, slippage_cost, cash_after, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (now_iso(), side, market["symbol"], as_float(exe.quote_price),
         as_float(exe.fill_price), as_float(exe.quantity), as_float(exe.notional),
         as_float(exe.fee), as_float(exe.slippage_cost), as_float(cash_after), reason),
    )


def execute_buy(conn: sqlite3.Connection, market: dict, exe: Execution, reason: str) -> None:
    from btc_quant.db import get_account, set_account, log_event
    cash = dec(get_account(conn, "cash"))
    cash_after = usdt(cash - exe.notional - exe.fee)
    avg_cost = price_q((exe.notional + exe.fee) / exe.quantity)
    conn.execute(
        """INSERT OR REPLACE INTO position(id, symbol, quantity, avg_fill_price, avg_cost_price,
           cost_amount, opened_at, high_water_price, last_price)
           VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (market["symbol"], as_float(exe.quantity), as_float(exe.fill_price),
         as_float(avg_cost), as_float(exe.notional + exe.fee),
         now_iso(), market["last"], market["last"]),
    )
    set_account(conn, "cash", as_float(cash_after))
    set_account(conn, "total_fees", as_float(dec(get_account(conn, "total_fees")) + exe.fee))
    record_trade(conn, "buy", market, exe, cash_after, reason)
    log_event(conn, "trade", f"模拟买入 BTC {as_float(exe.quantity):.8f}，成本 {as_float(exe.notional + exe.fee):.2f} USDT")


def execute_sell(conn: sqlite3.Connection, market: dict, position: Any,
                 exe: Execution, reason: str, sell_fraction: float = 1.0) -> None:
    from btc_quant.db import get_account, set_account, log_event
    cash = dec(get_account(conn, "cash"))
    proceeds = exe.notional - exe.fee
    cash_after = usdt(cash + proceeds)
    cost_portion = dec(position["cost_amount"]) * Decimal(str(sell_fraction))
    realized = usdt(proceeds - cost_portion)

    set_account(conn, "cash", as_float(cash_after))
    set_account(conn, "total_fees", as_float(dec(get_account(conn, "total_fees")) + exe.fee))
    set_account(conn, "realized_pnl", as_float(dec(get_account(conn, "realized_pnl")) + realized))

    # 更新交易统计（用于 Kelly 准则）
    trade_count = int(get_account(conn, "trade_count", 0)) + 1
    set_account(conn, "trade_count", trade_count)
    if float(realized) > 0:
        set_account(conn, "win_count", int(get_account(conn, "win_count", 0)) + 1)
        set_account(conn, "gross_profit", float(get_account(conn, "gross_profit", 0.0)) + float(realized))
    else:
        set_account(conn, "gross_loss", float(get_account(conn, "gross_loss", 0.0)) + float(realized))

    if sell_fraction >= 0.99:
        conn.execute("DELETE FROM position WHERE id=1")
    else:
        remaining_qty = dec(position["quantity"]) * Decimal(str(1.0 - sell_fraction))
        remaining_cost = dec(position["cost_amount"]) * Decimal(str(1.0 - sell_fraction))
        conn.execute(
            "UPDATE position SET quantity=?, cost_amount=? WHERE id=1",
            (as_float(remaining_qty), as_float(remaining_cost)),
        )

    record_trade(conn, "sell", market, exe, cash_after, reason)
    log_event(conn, "trade", f"模拟卖出 BTC {'全部' if sell_fraction >= 0.99 else f'{sell_fraction*100:.0f}%'}，已实现盈亏 {as_float(realized):.2f} USDT")


def update_position_mark(conn: sqlite3.Connection, market: dict) -> None:
    row = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    if not row:
        return
    high_water = max(float(row["high_water_price"]), float(market["last"]))
    conn.execute("UPDATE position SET last_price=?, high_water_price=? WHERE id=1",
                 (market["last"], high_water))


def clone_settings(settings: dict[str, Any]) -> dict[str, Any]:
    cloned = settings.copy()
    cloned["factor_weights"] = settings["factor_weights"].copy()
    return cloned


def buy_quantity(cash: Decimal, market: dict, settings: dict,
                 score: float = 70.0, trade_stats: dict | None = None,
                 candles: list | None = None) -> tuple[Decimal, Execution | None]:
    """计算买入数量，支持智能仓位管理。"""
    available = cash - dec(settings["min_cash_buffer"])
    if available < dec(settings["min_trade_usdt"]):
        return Decimal("0"), None

    if settings.get("smart_sizing_enabled", True) and candles:
        # 智能仓位
        qty_float = smart_position_size(
            float(cash), float(market["ask"]),
            candles, score, settings.get("buy_score_threshold", 66),
            trade_stats or {}, settings,
        )
        qty = btc_qty(qty_float)
    else:
        # 传统仓位
        trade_cash = min(
            available,
            cash * dec(settings["buy_cash_fraction"]),
            dec(settings["initial_cash"]) * dec(settings["max_position_pct"]),
        )
        if trade_cash < dec(settings["min_trade_usdt"]):
            return Decimal("0"), None
        quote_px = dec(market["ask"]) * (Decimal("1") + dec(settings["slippage_rate"]))
        fee_rate = dec(settings["taker_fee_rate"] if settings["use_taker_fee"] else settings["maker_fee_rate"])
        qty = btc_qty(trade_cash / (quote_px * (Decimal("1") + fee_rate)))

    if qty <= 0:
        return Decimal("0"), None

    exe = execution_for("buy", market, qty, settings)
    if exe.notional + exe.fee > cash - dec(settings["min_cash_buffer"]):
        qty = btc_qty(qty * Decimal("0.95"))
        exe = execution_for("buy", market, qty, settings)
    if exe.notional < dec(settings["min_trade_usdt"]):
        return Decimal("0"), None
    return qty, exe


def round_trip_cost_pct(market: dict, settings: dict) -> float:
    last = float(market.get("last") or 0)
    spread_pct = ((float(market["ask"]) - float(market["bid"])) / last * 100) if last else 0.0
    fee = float(settings["taker_fee_rate"] if settings.get("use_taker_fee", True) else settings["maker_fee_rate"])
    return fee * 2 * 100 + float(settings.get("slippage_rate", 0.0)) * 2 * 100 + spread_pct


def expected_edge_pct(signal: dict, market: dict, settings: dict) -> float:
    indicators = signal.get("indicators") or {}
    atr_val = float(indicators.get("atr14_pct") or atr_pct(market.get("candles", [])) or 0.0)
    buy_threshold = float(settings.get("buy_score_threshold", 66.0))
    score = float(signal.get("score", 0.0))
    strength = max(0.0, min(1.0, (score - buy_threshold) / max(1.0, 100.0 - buy_threshold)))
    return atr_val * (0.75 + strength)


def _parse_ts(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def recent_trade_count(conn: sqlite3.Connection, side: str, hours: float) -> int:
    now = datetime.now().astimezone()
    count = 0
    for row in conn.execute("SELECT ts FROM trades WHERE side=?", (side,)).fetchall():
        ts = _parse_ts(row["ts"])
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=now.tzinfo)
        if (now - ts).total_seconds() <= hours * 3600:
            count += 1
    return count


def recent_fee_pct(conn: sqlite3.Connection, settings: dict, hours: float = 24 * 30) -> float:
    now = datetime.now().astimezone()
    total = 0.0
    for row in conn.execute("SELECT ts, fee FROM trades").fetchall():
        ts = _parse_ts(row["ts"])
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=now.tzinfo)
        if (now - ts).total_seconds() <= hours * 3600:
            total += float(row["fee"])
    initial = float(settings.get("initial_cash", 50.0))
    return total / initial * 100 if initial else 0.0


def trade_gate_reason(
    conn: sqlite3.Connection,
    market: dict,
    signal: dict,
    settings: dict,
    tf_info: dict | None = None,
) -> str | None:
    if (settings.get("multi_tf_enabled", True)
            and settings.get("require_multi_tf_confirmation", True)
            and tf_info is not None
            and not tf_info.get("can_trade", True)):
        return "multi_tf_block：多时间框架趋势未达成 2/3 一致"

    cost = round_trip_cost_pct(market, settings)
    required_edge = cost + float(settings.get("min_expected_edge_pct", 0.0))
    edge = expected_edge_pct(signal, market, settings)
    if edge < required_edge:
        return f"edge_block：预期波动 {edge:.2f}% 低于成本门槛 {required_edge:.2f}%"

    cooldown = float(settings.get("cooldown_hours_after_exit", 0) or 0)
    if cooldown > 0 and recent_trade_count(conn, "sell", cooldown) > 0:
        return f"cooldown_block：最近 {cooldown:.0f}h 已退出，等待冷却"

    max_daily = int(settings.get("max_trades_per_day", 0) or 0)
    if max_daily > 0 and recent_trade_count(conn, "buy", 24) >= max_daily:
        return f"frequency_block：过去 24h 买入次数已达 {max_daily}"

    fee_budget = float(settings.get("max_fees_per_rolling_30d_pct", 0) or 0)
    fee_pct = recent_fee_pct(conn, settings)
    if fee_budget > 0 and fee_pct > fee_budget and signal["score"] < settings["buy_score_threshold"] + 10:
        return f"fee_budget_block：30日手续费 {fee_pct:.2f}% 超过预算 {fee_budget:.2f}%"

    return None


def maybe_trade(conn: sqlite3.Connection, market: dict, signal: dict,
                settings: dict, regime_info: dict | None = None,
                tf_info: dict | None = None) -> dict[str, Any]:
    """综合判断是否交易：支持智能止盈止损 + 市场状态感知。"""
    from btc_quant.db import get_account, get_trade_stats
    position = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    regime = (regime_info or {}).get("regime", "uncertain")
    candles = market.get("candles", [])

    if position:
        qty = dec(position["quantity"])
        exe = execution_for("sell", market, qty, settings)
        net_value = exe.notional - exe.fee
        pnl_pct = float((net_value - dec(position["cost_amount"])) / dec(position["cost_amount"]) * Decimal("100"))
        high_water_drop = float(
            (dec(market["last"]) - dec(position["high_water_price"])) /
            dec(position["high_water_price"]) * Decimal("100")
        )
        age_hours = position_age_hours(position["opened_at"])
        atr_pct_val = atr_pct(candles) if candles else 2.0

        # 智能止盈
        if settings.get("tiered_tp_enabled", True):
            sell_frac, tp_reason = tiered_take_profit(pnl_pct, atr_pct_val)
            if sell_frac > 0 and tp_reason:
                sell_qty = btc_qty(qty * Decimal(str(sell_frac)))
                sell_exe = execution_for("sell", market, sell_qty, settings)
                execute_sell(conn, market, position, sell_exe, tp_reason, sell_frac)
                return {"type": "sell", "message": tp_reason}

        # 动态止损
        base_stop = settings.get("stop_loss_pct", -2.4)
        dyn_stop = dynamic_stop_pct(regime, atr_pct_val, base_stop)
        dyn_stop = time_decay_stop(dyn_stop, age_hours, settings.get("max_hold_hours", 96))

        # Chandelier Exit
        if candles:
            atr_abs = atr_absolute(candles)
            chandelier = chandelier_exit(float(position["high_water_price"]), atr_abs, 3.0)
            chandelier_triggered = float(market["last"]) < chandelier
        else:
            chandelier_triggered = False

        sell_reason = None
        if pnl_pct <= dyn_stop:
            sell_reason = f"动态止损触发：盈亏 {pnl_pct:.2f}%（阈值 {dyn_stop:.1f}%，状态 {regime}）"
        elif pnl_pct >= settings.get("take_profit_pct", 3.2):
            sell_reason = f"止盈触发：盈亏 {pnl_pct:.2f}%"
        elif chandelier_triggered:
            sell_reason = f"Chandelier Exit 触发：价格跌破动态支撑"
        elif high_water_drop <= -settings.get("trailing_stop_pct", 1.8):
            sell_reason = f"移动止损触发：从高点回落 {high_water_drop:.2f}%"
        elif signal["score"] <= settings["sell_score_threshold"]:
            sell_reason = f"因子转弱：评分 {signal['score']:.2f}"
        elif age_hours >= settings["max_hold_hours"] and pnl_pct > 0:
            sell_reason = f"持仓 {age_hours:.1f}h 且有盈利，降低暴露"

        if sell_reason:
            min_hold = float(settings.get("min_hold_hours", 0) or 0)
            is_risk_exit = any(key in sell_reason for key in ["止损", "Chandelier"])
            if min_hold > 0 and age_hours < min_hold and not is_risk_exit:
                return {"type": "hold", "message": f"最短持仓 {min_hold:.0f}h 未满足，暂缓退出"}
            execute_sell(conn, market, position, exe, sell_reason)
            return {"type": "sell", "message": sell_reason}
        return {"type": "hold", "message": f"继续持有，盈亏 {pnl_pct:.2f}%（{regime}模式）"}

    # 买入逻辑
    if signal["score"] >= settings["buy_score_threshold"]:
        gate_reason = trade_gate_reason(conn, market, signal, settings, tf_info)
        if gate_reason:
            return {"type": "hold", "message": gate_reason}
        cash = dec(get_account(conn, "cash"))
        trade_stats = get_trade_stats(conn)
        qty, exe = buy_quantity(cash, market, settings, signal["score"], trade_stats, candles)
        if exe is None or qty <= 0:
            return {"type": "hold", "message": "现金缓冲或最小交易额限制，暂不买入"}
        reason = f"BTC 多因子评分 {signal['score']:.2f}（{regime}模式）：{signal['reason']}"
        execute_buy(conn, market, exe, reason)
        return {"type": "buy", "message": reason}

    return {"type": "hold", "message": f"评分 {signal['score']:.2f}，未达到买入阈值"}
