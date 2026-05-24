#!/usr/bin/env python3
"""Local BTC/USDT spot simulation server.

This app uses public market data only. It never sends live orders.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "btc_sim.sqlite"

USDT = Decimal("0.01")
BTC = Decimal("0.00000001")
PRICE = Decimal("0.01")

DEFAULT_SETTINGS: dict[str, Any] = {
    "symbol": "BTC-USDT",
    "initial_cash": 50.0,
    "quote_currency": "USDT",
    "base_currency": "BTC",
    "taker_fee_rate": 0.001,
    "maker_fee_rate": 0.0008,
    "use_taker_fee": True,
    "slippage_rate": 0.0002,
    "min_trade_usdt": 5.0,
    "min_cash_buffer": 5.0,
    "buy_cash_fraction": 0.35,
    "max_position_pct": 0.7,
    "buy_score_threshold": 66.0,
    "sell_score_threshold": 43.0,
    "stop_loss_pct": -2.4,
    "take_profit_pct": 3.2,
    "trailing_stop_pct": 1.8,
    "max_hold_hours": 96,
    "market_candle_limit": 160,
    "backtest_candle_limit": 1200,
    "backtest_warmup_bars": 80,
    "optimization_enabled": True,
    "sample_fallback": True,
    "factor_weights": {
        "trend_alignment": 18,
        "momentum_stack": 16,
        "volatility_control": 14,
        "volume_confirmation": 10,
        "liquidity_spread": 10,
        "rsi_balance": 12,
        "drawdown_control": 10,
        "cost_efficiency": 10,
    },
}


SAMPLE_CANDLES = [
    67820, 67910, 68140, 68020, 68250, 68160, 68380, 68620, 68490, 68740,
    68910, 68820, 69050, 69280, 69130, 69340, 69480, 69640, 69520, 69710,
    69920, 70150, 70010, 70230, 70420, 70310, 70540, 70610, 70480, 70720,
    70910, 70840, 71050, 71120, 70980, 71240, 71320, 71190, 71440, 71610,
    71520, 71780, 71930, 71840, 72020, 72240, 72110, 72380, 72420, 72290,
    72550, 72730, 72610, 72820, 72710, 72940, 73010, 72880, 73120, 73240,
]


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def utc_ms_to_iso(value: str | int | float) -> str:
    try:
        seconds = int(value) / 1000
    except (TypeError, ValueError):
        return now_iso()
    return datetime.fromtimestamp(seconds, tz=timezone.utc).astimezone().replace(microsecond=0).isoformat()


def dec(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def usdt(value: Any) -> Decimal:
    return dec(value).quantize(USDT, rounding=ROUND_HALF_UP)


def btc(value: Any) -> Decimal:
    return dec(value).quantize(BTC, rounding=ROUND_DOWN)


def price(value: Any) -> Decimal:
    return dec(value).quantize(PRICE, rounding=ROUND_HALF_UP)


def as_float(value: Any) -> float:
    return float(value)


def fetch_json(url: str, timeout: int = 10) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) BTCQuantSim/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS account (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS position (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                symbol TEXT NOT NULL,
                quantity REAL NOT NULL,
                avg_fill_price REAL NOT NULL,
                avg_cost_price REAL NOT NULL,
                cost_amount REAL NOT NULL,
                opened_at TEXT NOT NULL,
                high_water_price REAL NOT NULL,
                last_price REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                side TEXT NOT NULL,
                symbol TEXT NOT NULL,
                quote_price REAL NOT NULL,
                fill_price REAL NOT NULL,
                quantity REAL NOT NULL,
                notional REAL NOT NULL,
                fee REAL NOT NULL,
                slippage_cost REAL NOT NULL,
                cash_after REAL NOT NULL,
                reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS market_cache (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS equity_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                gross_assets REAL NOT NULL,
                net_assets REAL NOT NULL,
                cash REAL NOT NULL,
                btc_value REAL NOT NULL,
                realized_pnl REAL NOT NULL,
                unrealized_pnl REAL NOT NULL,
                total_fees REAL NOT NULL,
                source TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                level TEXT NOT NULL,
                message TEXT NOT NULL
            );
            """
        )
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )
        if not conn.execute("SELECT 1 FROM account WHERE key='cash'").fetchone():
            set_account(conn, "cash", DEFAULT_SETTINGS["initial_cash"])
            set_account(conn, "created_at", now_iso())
            set_account(conn, "realized_pnl", 0.0)
            set_account(conn, "total_fees", 0.0)
        conn.commit()


def get_setting(conn: sqlite3.Connection, key: str) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return DEFAULT_SETTINGS[key]
    return json.loads(row["value"])


def all_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    settings = DEFAULT_SETTINGS.copy()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    for row in rows:
        settings[row["key"]] = json.loads(row["value"])
    return settings


def get_account(conn: sqlite3.Connection, key: str, default: Any = 0.0) -> Any:
    row = conn.execute("SELECT value FROM account WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    return json.loads(row["value"])


def set_account(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO account(key, value) VALUES (?, ?)",
        (key, json.dumps(value, ensure_ascii=False)),
    )


def log_event(conn: sqlite3.Connection, level: str, message: str) -> None:
    conn.execute(
        "INSERT INTO events(ts, level, message) VALUES (?, ?, ?)",
        (now_iso(), level, message),
    )


def reset_account() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        settings = all_settings(conn)
        conn.execute("DELETE FROM position")
        conn.execute("DELETE FROM trades")
        conn.execute("DELETE FROM equity_snapshots")
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM market_cache")
        set_account(conn, "cash", settings["initial_cash"])
        set_account(conn, "created_at", now_iso())
        set_account(conn, "realized_pnl", 0.0)
        set_account(conn, "total_fees", 0.0)
        log_event(conn, "info", "账户已重置为 50 USDT BTC 现货模拟模式")
        conn.commit()


def cache_set(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO market_cache(key, value, updated_at) VALUES (?, ?, ?)",
        (key, json.dumps(value, ensure_ascii=False), now_iso()),
    )


def cache_get(conn: sqlite3.Connection, key: str) -> Any | None:
    row = conn.execute("SELECT value FROM market_cache WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    return json.loads(row["value"])


def sample_market(size: int = 180) -> dict[str, Any]:
    candles = []
    size = max(size, len(SAMPLE_CANDLES))
    start = int(time.time() * 1000) - size * 3600 * 1000
    for idx in range(size):
        if idx < len(SAMPLE_CANDLES):
            close_value = SAMPLE_CANDLES[idx]
        else:
            base = SAMPLE_CANDLES[-1]
            trend = (idx - len(SAMPLE_CANDLES)) * 18
            cycle = math.sin(idx / 7) * 620 + math.sin(idx / 19) * 340
            close_value = round(base + trend + cycle, 2)
        close_dec = dec(close_value)
        if idx == 0:
            open_dec = close_dec - Decimal("120")
        elif idx - 1 < len(SAMPLE_CANDLES):
            open_dec = dec(SAMPLE_CANDLES[idx - 1])
        else:
            open_dec = dec(candles[-1]["close"])
        high = max(open_dec, close_dec) + Decimal("180")
        low = min(open_dec, close_dec) - Decimal("160")
        candles.append(
            {
                "ts": utc_ms_to_iso(start + idx * 3600 * 1000),
                "open": float(open_dec),
                "high": float(high),
                "low": float(low),
                "close": float(close_dec),
                "volume_btc": 1200 + idx * 9,
                "volume_usdt": float(close_dec * Decimal(1200 + idx * 9)),
            }
        )
    last = candles[-1]["close"]
    return {
        "symbol": "BTC-USDT",
        "last": last,
        "bid": last - 5,
        "ask": last + 5,
        "high24h": max(c["high"] for c in candles[-24:]),
        "low24h": min(c["low"] for c in candles[-24:]),
        "open24h": candles[-24]["open"],
        "volume_btc_24h": sum(c["volume_btc"] for c in candles[-24:]),
        "volume_usdt_24h": sum(c["volume_usdt"] for c in candles[-24:]),
        "change24h": (last - candles[-24]["open"]) / candles[-24]["open"] * 100,
        "updated_at": now_iso(),
        "source": "sample",
        "candles": candles,
    }


def okx_url(path: str, params: dict[str, Any]) -> str:
    return f"https://www.okx.com{path}?{urllib.parse.urlencode(params)}"


def parse_okx_candles(rows: list[list[str]], include_unconfirmed: bool = False) -> list[dict[str, Any]]:
    candles = []
    for item in reversed(rows):
        if len(item) > 8 and item[8] != "1" and not include_unconfirmed:
            continue
        candles.append(
            {
                "ts": utc_ms_to_iso(item[0]),
                "open": float(item[1]),
                "high": float(item[2]),
                "low": float(item[3]),
                "close": float(item[4]),
                "volume_btc": float(item[5]),
                "volume_usdt": float(item[7]) if len(item) > 7 else float(item[6]),
            }
        )
    return candles


def dedupe_candles(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_ts = {candle["ts"]: candle for candle in candles}
    return [by_ts[ts] for ts in sorted(by_ts)]


def fetch_okx_candles(symbol: str, limit: int = 120) -> list[dict[str, Any]]:
    target = max(1, int(limit))
    first_batch_limit = min(300, target)
    latest_payload = fetch_json(
        okx_url(
            "/api/v5/market/candles",
            {"instId": symbol, "bar": "1H", "limit": first_batch_limit},
        )
    )
    latest_rows = latest_payload.get("data") or []
    if not latest_rows:
        raise RuntimeError("OKX candles returned no data")

    candles = parse_okx_candles(latest_rows)
    oldest_ms = min(int(row[0]) for row in latest_rows)
    while len(candles) < target:
        page_payload = fetch_json(
            okx_url(
                "/api/v5/market/history-candles",
                {
                    "instId": symbol,
                    "bar": "1H",
                    "limit": min(300, target - len(candles) + 5),
                    "after": oldest_ms,
                },
            )
        )
        rows = page_payload.get("data") or []
        if not rows:
            break
        candles.extend(parse_okx_candles(rows))
        next_oldest = min(int(row[0]) for row in rows)
        if next_oldest >= oldest_ms:
            break
        oldest_ms = next_oldest
        time.sleep(0.08)
    return dedupe_candles(candles)[-target:]


def fetch_okx_market(symbol: str, candle_limit: int = 120) -> dict[str, Any]:
    ticker_payload = fetch_json(f"https://www.okx.com/api/v5/market/ticker?instId={symbol}")
    ticker_rows = ticker_payload.get("data") or []
    if not ticker_rows:
        raise RuntimeError("OKX ticker returned no data")
    row = ticker_rows[0]

    candles = fetch_okx_candles(symbol, candle_limit)
    last = float(row.get("last") or candles[-1]["close"])
    open24h = float(row.get("open24h") or candles[-24]["open"])
    return {
        "symbol": symbol,
        "last": last,
        "bid": float(row.get("bidPx") or last),
        "ask": float(row.get("askPx") or last),
        "high24h": float(row.get("high24h") or max(c["high"] for c in candles[-24:])),
        "low24h": float(row.get("low24h") or min(c["low"] for c in candles[-24:])),
        "open24h": open24h,
        "volume_btc_24h": float(row.get("vol24h") or 0.0),
        "volume_usdt_24h": float(row.get("volCcy24h") or 0.0),
        "change24h": (last - open24h) / open24h * 100 if open24h else 0.0,
        "updated_at": utc_ms_to_iso(row.get("ts")) if row.get("ts") else now_iso(),
        "source": "okx",
        "candles": candles,
    }


def fetch_market(settings: dict[str, Any], candle_limit: int | None = None) -> tuple[dict[str, Any], str | None]:
    requested_limit = int(candle_limit or settings.get("market_candle_limit", 120))
    try:
        return fetch_okx_market(settings["symbol"], requested_limit), None
    except Exception as exc:  # noqa: BLE001
        if settings.get("sample_fallback", True):
            market = sample_market(requested_limit)
            return market, str(exc)
        raise


def ema(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    alpha = 2 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = value * alpha + result * (1 - alpha)
    return result


def rsi(values: list[float], period: int = 14) -> float:
    if len(values) <= period:
        return 50.0
    gains = []
    losses = []
    for before, after in zip(values[-period - 1 : -1], values[-period:]):
        change = after - before
        gains.append(max(change, 0))
        losses.append(abs(min(change, 0)))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def atr_pct(candles: list[dict[str, float]], period: int = 14) -> float:
    if len(candles) <= period:
        return 0.0
    ranges = []
    subset = candles[-period:]
    prev_close = candles[-period - 1]["close"]
    for candle in subset:
        true_range = max(
            candle["high"] - candle["low"],
            abs(candle["high"] - prev_close),
            abs(candle["low"] - prev_close),
        )
        ranges.append(true_range)
        prev_close = candle["close"]
    current = candles[-1]["close"]
    return (sum(ranges) / len(ranges)) / current * 100 if current else 0.0


def ret(values: list[float], bars: int) -> float:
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


def build_signal(market: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    candles = market["candles"]
    closes = [float(c["close"]) for c in candles]
    volumes = [float(c["volume_usdt"]) for c in candles]
    last = float(market["last"])
    bid = float(market["bid"])
    ask = float(market["ask"])
    spread_pct = ((ask - bid) / last * 100) if last else 0.0

    ema8 = ema(closes[-80:], 8)
    ema21 = ema(closes[-80:], 21)
    ema55 = ema(closes[-100:], 55)
    rsi14 = rsi(closes)
    atr14 = atr_pct(candles)
    ret1h = ret(closes, 1)
    ret4h = ret(closes, 4)
    ret24h = ret(closes, 24)
    high24 = max(c["high"] for c in candles[-24:])
    low24 = min(c["low"] for c in candles[-24:])
    drawdown24 = (last - high24) / high24 * 100 if high24 else 0.0
    rebound_from_low = (last - low24) / low24 * 100 if low24 else 0.0
    avg_vol = sum(volumes[-24:]) / min(24, len(volumes))
    vol_ratio = volumes[-1] / avg_vol if avg_vol else 1.0
    fee_round_trip = settings["taker_fee_rate"] * 2 * 100 + settings["slippage_rate"] * 2 * 100 + spread_pct

    weights = settings["factor_weights"]
    trend_unit = (
        0.45 * (1 if last > ema21 else 0)
        + 0.35 * (1 if ema8 > ema21 else 0)
        + 0.20 * (1 if ema21 > ema55 else 0)
    )
    momentum_unit = (
        score_band(ret1h, -1.5, -0.2, 1.2, 3.5) * 0.25
        + score_band(ret4h, -3.0, 0.1, 2.8, 7.0) * 0.35
        + score_band(ret24h, -7.0, -1.0, 5.5, 14.0) * 0.40
    )
    volatility_unit = score_band(atr14, 0.15, 0.45, 1.8, 4.5)
    volume_unit = score_band(vol_ratio, 0.35, 0.8, 2.5, 6.0)
    liquidity_unit = score_band(spread_pct, 0.0, 0.0, 0.035, 0.18)
    rsi_unit = score_band(rsi14, 22, 38, 64, 82)
    drawdown_unit = (
        score_band(abs(drawdown24), 0, 0, 4.5, 12.0) * 0.55
        + score_band(rebound_from_low, 0, 0.8, 7.0, 18.0) * 0.45
    )
    cost_unit = score_band(fee_round_trip, 0.0, 0.0, 0.38, 0.9)

    factors = {
        "trend_alignment": round(trend_unit * weights["trend_alignment"], 2),
        "momentum_stack": round(momentum_unit * weights["momentum_stack"], 2),
        "volatility_control": round(volatility_unit * weights["volatility_control"], 2),
        "volume_confirmation": round(volume_unit * weights["volume_confirmation"], 2),
        "liquidity_spread": round(liquidity_unit * weights["liquidity_spread"], 2),
        "rsi_balance": round(rsi_unit * weights["rsi_balance"], 2),
        "drawdown_control": round(drawdown_unit * weights["drawdown_control"], 2),
        "cost_efficiency": round(cost_unit * weights["cost_efficiency"], 2),
    }
    score = round(sum(factors.values()), 2)
    if score >= settings["buy_score_threshold"]:
        verdict = "buy"
        reason = "趋势、动量、波动和成本因子通过，允许小仓位试探"
    elif score <= settings["sell_score_threshold"]:
        verdict = "sell"
        reason = "因子分低于卖出阈值，风险收益不合算"
    else:
        verdict = "hold"
        reason = "分数处在观察区间，等待更清晰信号"
    return {
        "symbol": market["symbol"],
        "score": score,
        "verdict": verdict,
        "reason": reason,
        "factors": factors,
        "indicators": {
            "ema8": round(ema8, 2),
            "ema21": round(ema21, 2),
            "ema55": round(ema55, 2),
            "rsi14": round(rsi14, 2),
            "atr14_pct": round(atr14, 3),
            "ret1h": round(ret1h, 3),
            "ret4h": round(ret4h, 3),
            "ret24h": round(ret24h, 3),
            "drawdown24": round(drawdown24, 3),
            "volume_ratio": round(vol_ratio, 3),
            "spread_pct": round(spread_pct, 4),
            "round_trip_cost_pct": round(fee_round_trip, 4),
        },
    }


def market_from_candles(candles: list[dict[str, Any]], source: str = "backtest") -> dict[str, Any]:
    last_candle = candles[-1]
    last = float(last_candle["close"])
    spread = max(0.5, last * 0.00008)
    last_24 = candles[-24:] if len(candles) >= 24 else candles
    return {
        "symbol": "BTC-USDT",
        "last": last,
        "bid": last - spread / 2,
        "ask": last + spread / 2,
        "high24h": max(c["high"] for c in last_24),
        "low24h": min(c["low"] for c in last_24),
        "open24h": last_24[0]["open"],
        "volume_btc_24h": sum(c["volume_btc"] for c in last_24),
        "volume_usdt_24h": sum(c["volume_usdt"] for c in last_24),
        "change24h": (last - last_24[0]["open"]) / last_24[0]["open"] * 100 if last_24[0]["open"] else 0,
        "updated_at": last_candle["ts"],
        "source": source,
        "candles": candles,
    }


def clone_settings(settings: dict[str, Any]) -> dict[str, Any]:
    cloned = settings.copy()
    cloned["factor_weights"] = settings["factor_weights"].copy()
    return cloned


def run_backtest_from_candles(
    candles: list[dict[str, Any]],
    settings: dict[str, Any],
    warmup: int = 60,
    start_index: int | None = None,
    end_index: int | None = None,
) -> dict[str, Any]:
    """Leakage-safe 1H backtest.

    Rule: candle i close builds the signal, candle i+1 open is the earliest fill.
    No indicator is allowed to read candle i+1 when deciding the trade.
    """
    warmup = max(5, min(int(warmup), len(candles) - 3))
    trade_start = max(warmup, int(start_index) if start_index is not None else warmup)
    trade_end = min(len(candles) - 1, int(end_index) if end_index is not None else len(candles) - 1)
    if trade_end <= trade_start:
        raise ValueError("not enough candles for leakage-safe backtest")

    cfg = clone_settings(settings)
    cash = dec(cfg["initial_cash"])
    initial = dec(cfg["initial_cash"])
    position: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []
    equity: list[dict[str, Any]] = []
    last_signal: dict[str, Any] | None = None

    def bt_execution(side: str, fill_open: float, quantity: Decimal) -> Execution:
        spread = dec(fill_open) * Decimal("0.00008")
        quote_px = dec(fill_open) + spread / 2 if side == "buy" else dec(fill_open) - spread / 2
        slip = dec(cfg["slippage_rate"])
        fill_px = price(quote_px * (Decimal("1") + slip if side == "buy" else Decimal("1") - slip))
        qty = btc(quantity)
        notional = usdt(fill_px * qty)
        fee_rate = dec(cfg["taker_fee_rate"] if cfg["use_taker_fee"] else cfg["maker_fee_rate"])
        fee = usdt(notional * fee_rate)
        reference = usdt(quote_px * qty)
        return Execution(price(quote_px), fill_px, qty, notional, fee, usdt(abs(notional - reference)))

    for signal_idx in range(trade_start, trade_end):
        history = candles[: signal_idx + 1]
        next_candle = candles[signal_idx + 1]
        decision_market = market_from_candles(history, source="backtest")
        signal = build_signal(decision_market, cfg)
        fill_open = float(next_candle["open"])
        mark_close = dec(next_candle["close"])

        if position:
            qty = dec(position["quantity"])
            sell_exe = bt_execution("sell", fill_open, qty)
            net_value = sell_exe.notional - sell_exe.fee
            pnl_pct = (net_value - dec(position["cost_amount"])) / dec(position["cost_amount"]) * Decimal("100")
            high_water = max(dec(position["high_water_price"]), dec(history[-1]["close"]))
            position["high_water_price"] = float(high_water)
            high_water_drop = (dec(history[-1]["close"]) - high_water) / high_water * Decimal("100")
            held_hours = signal_idx - int(position["entry_index"])
            sell_reason = None
            if pnl_pct <= dec(cfg["stop_loss_pct"]):
                sell_reason = f"backtest stop loss {pnl_pct:.2f}%"
            elif pnl_pct >= dec(cfg["take_profit_pct"]):
                sell_reason = f"backtest take profit {pnl_pct:.2f}%"
            elif high_water_drop <= -dec(cfg["trailing_stop_pct"]):
                sell_reason = f"backtest trailing stop {high_water_drop:.2f}%"
            elif signal["score"] <= cfg["sell_score_threshold"]:
                sell_reason = f"backtest weak score {signal['score']:.2f}"
            elif held_hours >= cfg["max_hold_hours"] and pnl_pct > 0:
                sell_reason = f"backtest max hold {held_hours}h"

            if sell_reason:
                cash = usdt(cash + net_value)
                realized = usdt(net_value - dec(position["cost_amount"]))
                trades.append(
                    {
                        "ts": next_candle["ts"],
                        "side": "sell",
                        "fill_price": as_float(sell_exe.fill_price),
                        "quantity": as_float(sell_exe.quantity),
                        "notional": as_float(sell_exe.notional),
                        "fee": as_float(sell_exe.fee),
                        "pnl": as_float(realized),
                        "reason": sell_reason,
                    }
                )
                position = None

        if position is None and signal["score"] >= cfg["buy_score_threshold"]:
            available = cash - dec(cfg["min_cash_buffer"])
            trade_cash = min(
                available,
                cash * dec(cfg["buy_cash_fraction"]),
                initial * dec(cfg["max_position_pct"]),
            )
            if trade_cash >= dec(cfg["min_trade_usdt"]):
                approximate_px = dec(fill_open) * (Decimal("1") + dec(cfg["slippage_rate"]) + Decimal("0.00004"))
                fee_rate = dec(cfg["taker_fee_rate"] if cfg["use_taker_fee"] else cfg["maker_fee_rate"])
                qty = btc(trade_cash / (approximate_px * (Decimal("1") + fee_rate)))
                buy_exe = bt_execution("buy", fill_open, qty)
                if buy_exe.notional >= dec(cfg["min_trade_usdt"]) and buy_exe.notional + buy_exe.fee <= cash - dec(cfg["min_cash_buffer"]):
                    cash = usdt(cash - buy_exe.notional - buy_exe.fee)
                    cost_amount = usdt(buy_exe.notional + buy_exe.fee)
                    position = {
                        "quantity": as_float(buy_exe.quantity),
                        "avg_cost_price": as_float(price(cost_amount / buy_exe.quantity)),
                        "cost_amount": as_float(cost_amount),
                        "entry_index": signal_idx + 1,
                        "high_water_price": fill_open,
                    }
                    trades.append(
                        {
                            "ts": next_candle["ts"],
                            "side": "buy",
                            "fill_price": as_float(buy_exe.fill_price),
                            "quantity": as_float(buy_exe.quantity),
                            "notional": as_float(buy_exe.notional),
                            "fee": as_float(buy_exe.fee),
                            "pnl": 0.0,
                            "reason": f"backtest score {signal['score']:.2f}",
                        }
                    )

        position_value = Decimal("0.00")
        unrealized = Decimal("0.00")
        if position:
            qty = dec(position["quantity"])
            mark_exe = bt_execution("sell", float(mark_close), qty)
            position_value = usdt(mark_exe.notional - mark_exe.fee)
            unrealized = usdt(position_value - dec(position["cost_amount"]))
        net_assets = usdt(cash + position_value)
        equity.append(
            {
                "ts": next_candle["ts"],
                "net_assets": as_float(net_assets),
                "cash": as_float(cash),
                "position_value": as_float(position_value),
                "unrealized": as_float(unrealized),
                "signal_score": signal["score"],
            }
        )
        last_signal = signal

    final_assets = dec(equity[-1]["net_assets"])
    max_equity = Decimal("-Infinity")
    max_drawdown = Decimal("0")
    for point in equity:
        value = dec(point["net_assets"])
        max_equity = max(max_equity, value)
        if max_equity > 0:
            dd = (value - max_equity) / max_equity * Decimal("100")
            max_drawdown = min(max_drawdown, dd)
    closed = [trade for trade in trades if trade["side"] == "sell"]
    wins = [trade for trade in closed if trade["pnl"] > 0]
    total_fees = sum(dec(trade["fee"]) for trade in trades)
    return {
        "summary": {
            "bars": len(candles),
            "warmup_bars": warmup,
            "tested_bars": len(equity),
            "trade_start_ts": candles[trade_start]["ts"],
            "trade_end_ts": candles[trade_end]["ts"],
            "initial_cash": as_float(initial),
            "final_assets": as_float(final_assets),
            "total_return_pct": round(float((final_assets - initial) / initial * Decimal("100")), 3),
            "max_drawdown_pct": round(float(max_drawdown), 3),
            "trade_count": len(trades),
            "closed_trades": len(closed),
            "win_rate_pct": round(len(wins) / len(closed) * 100, 2) if closed else 0.0,
            "total_fees": as_float(usdt(total_fees)),
            "last_score": last_signal["score"] if last_signal else 0,
        },
        "equity": equity,
        "trades": trades,
        "leakage_control": "signal uses candle i close and earlier; fill occurs at candle i+1 open",
    }


def backtest_score(summary: dict[str, Any]) -> float:
    trade_penalty = max(0, 3 - int(summary["closed_trades"])) * 0.35
    return (
        float(summary["total_return_pct"])
        + float(summary["max_drawdown_pct"]) * 0.35
        - trade_penalty
        - float(summary["total_fees"]) * 0.01
    )


def run_buy_hold_benchmark(
    candles: list[dict[str, Any]],
    settings: dict[str, Any],
    warmup: int,
    start_index: int | None = None,
    end_index: int | None = None,
) -> dict[str, Any]:
    warmup = max(5, min(int(warmup), len(candles) - 3))
    trade_start = max(warmup, int(start_index) if start_index is not None else warmup)
    trade_end = min(len(candles) - 1, int(end_index) if end_index is not None else len(candles) - 1)
    if trade_end <= trade_start:
        raise ValueError("not enough candles for buy-and-hold benchmark")

    cfg = clone_settings(settings)
    initial = dec(cfg["initial_cash"])
    cash = initial
    entry_open = dec(candles[trade_start + 1]["open"])
    exit_close = dec(candles[trade_end]["close"])
    fee_rate = dec(cfg["taker_fee_rate"] if cfg["use_taker_fee"] else cfg["maker_fee_rate"])
    trade_cash = max(
        Decimal("0.00"),
        min(
            cash - dec(cfg["min_cash_buffer"]),
            initial * dec(cfg["max_position_pct"]),
        ),
    )
    spread_entry = entry_open * Decimal("0.00008")
    buy_quote = entry_open + spread_entry / 2
    buy_fill = price(buy_quote * (Decimal("1") + dec(cfg["slippage_rate"])))
    spread_exit = exit_close * Decimal("0.00008")
    sell_quote = exit_close - spread_exit / 2
    sell_fill = price(sell_quote * (Decimal("1") - dec(cfg["slippage_rate"])))
    if trade_cash < dec(cfg["min_trade_usdt"]):
        return {
            "name": "buy_hold_same_position_cap",
            "entry_ts": candles[trade_start + 1]["ts"],
            "exit_ts": candles[trade_end]["ts"],
            "entry_price": as_float(buy_fill),
            "exit_price": as_float(sell_fill),
            "quantity": 0.0,
            "initial_cash": as_float(initial),
            "final_assets": as_float(initial),
            "total_return_pct": 0.0,
            "total_fees": 0.0,
            "position_cap_pct": float(dec(cfg["max_position_pct"]) * Decimal("100")),
            "reason": "available cash is below min_trade_usdt",
        }
    qty = btc(trade_cash / (buy_fill * (Decimal("1") + fee_rate)))
    buy_notional = usdt(qty * buy_fill)
    buy_fee = usdt(buy_notional * fee_rate)
    cash = usdt(cash - buy_notional - buy_fee)
    sell_notional = usdt(qty * sell_fill)
    sell_fee = usdt(sell_notional * fee_rate)
    final_assets = usdt(cash + sell_notional - sell_fee)
    return {
        "name": "buy_hold_same_position_cap",
        "entry_ts": candles[trade_start + 1]["ts"],
        "exit_ts": candles[trade_end]["ts"],
        "entry_price": as_float(buy_fill),
        "exit_price": as_float(sell_fill),
        "quantity": as_float(qty),
        "initial_cash": as_float(initial),
        "final_assets": as_float(final_assets),
        "total_return_pct": round(float((final_assets - initial) / initial * Decimal("100")), 3),
        "total_fees": as_float(usdt(buy_fee + sell_fee)),
        "position_cap_pct": float(dec(cfg["max_position_pct"]) * Decimal("100")),
    }


def settings_with_strategy_params(settings: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    cfg = clone_settings(settings)
    for key, value in params.items():
        cfg[key] = value
    return cfg


def optimize_strategy_params(
    candles: list[dict[str, Any]],
    settings: dict[str, Any],
    warmup: int,
) -> dict[str, Any]:
    if len(candles) < warmup + 90:
        return {
            "enabled": False,
            "reason": "历史 K 线太少，跳过参数搜索",
            "candidates": [],
        }

    split_index = max(warmup + 24, int(len(candles) * 0.65))
    grids = {
        "buy_score_threshold": [58.0, 62.0, 66.0, 70.0],
        "sell_score_threshold": [38.0, 43.0, 48.0],
        "stop_loss_pct": [-1.8, -2.8],
        "take_profit_pct": [2.4, 3.6, 5.2],
        "trailing_stop_pct": [1.2, 2.0],
        "buy_cash_fraction": [0.25, 0.4],
    }
    train_candidates: list[dict[str, Any]] = []
    for buy_threshold in grids["buy_score_threshold"]:
        for sell_threshold in grids["sell_score_threshold"]:
            if sell_threshold >= buy_threshold - 8:
                continue
            for stop_loss in grids["stop_loss_pct"]:
                for take_profit in grids["take_profit_pct"]:
                    for trailing_stop in grids["trailing_stop_pct"]:
                        for buy_fraction in grids["buy_cash_fraction"]:
                            params = {
                                "buy_score_threshold": buy_threshold,
                                "sell_score_threshold": sell_threshold,
                                "stop_loss_pct": stop_loss,
                                "take_profit_pct": take_profit,
                                "trailing_stop_pct": trailing_stop,
                                "buy_cash_fraction": buy_fraction,
                            }
                            cfg = settings_with_strategy_params(settings, params)
                            train = run_backtest_from_candles(
                                candles,
                                cfg,
                                warmup=warmup,
                                end_index=split_index,
                            )
                            score = backtest_score(train["summary"])
                            train_candidates.append(
                                {
                                    "params": params,
                                    "train_summary": train["summary"],
                                    "train_score": round(score, 4),
                                }
                            )

    top_train = sorted(train_candidates, key=lambda item: item["train_score"], reverse=True)[:8]
    evaluated: list[dict[str, Any]] = []
    for candidate in top_train:
        cfg = settings_with_strategy_params(settings, candidate["params"])
        test = run_backtest_from_candles(
            candles,
            cfg,
            warmup=warmup,
            start_index=split_index,
        )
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

    robust = [item for item in evaluated if item["robust"]]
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


def run_research_backtest(candles: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, Any]:
    warmup = int(settings.get("backtest_warmup_bars", 60))
    current = run_backtest_from_candles(candles, settings, warmup=warmup)
    current["benchmark"] = run_buy_hold_benchmark(candles, settings, current["summary"]["warmup_bars"])
    current["optimization"] = (
        optimize_strategy_params(candles, settings, current["summary"]["warmup_bars"])
        if settings.get("optimization_enabled", True)
        else {"enabled": False, "reason": "参数搜索已关闭", "candidates": []}
    )
    return current


@dataclass
class Execution:
    quote_price: Decimal
    fill_price: Decimal
    quantity: Decimal
    notional: Decimal
    fee: Decimal
    slippage_cost: Decimal


def execution_for(side: str, market: dict[str, Any], quantity: Decimal, settings: dict[str, Any]) -> Execution:
    quote_px = dec(market["ask"] if side == "buy" else market["bid"])
    slip = dec(settings["slippage_rate"])
    raw_fill = quote_px * (Decimal("1") + slip if side == "buy" else Decimal("1") - slip)
    fill_px = price(raw_fill)
    qty = btc(quantity)
    notional = usdt(fill_px * qty)
    fee_rate = dec(settings["taker_fee_rate"] if settings["use_taker_fee"] else settings["maker_fee_rate"])
    fee = usdt(notional * fee_rate)
    reference = usdt(quote_px * qty)
    slippage_cost = usdt(abs(notional - reference))
    return Execution(price(quote_px), fill_px, qty, notional, fee, slippage_cost)


def buy_quantity(cash: Decimal, market: dict[str, Any], settings: dict[str, Any]) -> tuple[Decimal, Execution | None]:
    available = cash - dec(settings["min_cash_buffer"])
    if available < dec(settings["min_trade_usdt"]):
        return Decimal("0"), None
    trade_cash = min(
        available,
        cash * dec(settings["buy_cash_fraction"]),
        dec(settings["initial_cash"]) * dec(settings["max_position_pct"]),
    )
    if trade_cash < dec(settings["min_trade_usdt"]):
        return Decimal("0"), None
    quote_px = dec(market["ask"]) * (Decimal("1") + dec(settings["slippage_rate"]))
    fee_rate = dec(settings["taker_fee_rate"] if settings["use_taker_fee"] else settings["maker_fee_rate"])
    qty = btc(trade_cash / (quote_px * (Decimal("1") + fee_rate)))
    exe = execution_for("buy", market, qty, settings)
    if exe.notional + exe.fee > cash - dec(settings["min_cash_buffer"]):
        qty = btc(qty * Decimal("0.99"))
        exe = execution_for("buy", market, qty, settings)
    if exe.notional < dec(settings["min_trade_usdt"]):
        return Decimal("0"), None
    return qty, exe


def record_trade(
    conn: sqlite3.Connection,
    side: str,
    market: dict[str, Any],
    exe: Execution,
    cash_after: Decimal,
    reason: str,
) -> None:
    conn.execute(
        """
        INSERT INTO trades(
            ts, side, symbol, quote_price, fill_price, quantity, notional,
            fee, slippage_cost, cash_after, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            now_iso(),
            side,
            market["symbol"],
            as_float(exe.quote_price),
            as_float(exe.fill_price),
            as_float(exe.quantity),
            as_float(exe.notional),
            as_float(exe.fee),
            as_float(exe.slippage_cost),
            as_float(cash_after),
            reason,
        ),
    )


def execute_buy(conn: sqlite3.Connection, market: dict[str, Any], exe: Execution, reason: str) -> None:
    cash = dec(get_account(conn, "cash"))
    cash_after = usdt(cash - exe.notional - exe.fee)
    avg_cost = price((exe.notional + exe.fee) / exe.quantity)
    conn.execute(
        """
        INSERT OR REPLACE INTO position(
            id, symbol, quantity, avg_fill_price, avg_cost_price, cost_amount,
            opened_at, high_water_price, last_price
        ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            market["symbol"],
            as_float(exe.quantity),
            as_float(exe.fill_price),
            as_float(avg_cost),
            as_float(exe.notional + exe.fee),
            now_iso(),
            market["last"],
            market["last"],
        ),
    )
    set_account(conn, "cash", as_float(cash_after))
    set_account(conn, "total_fees", as_float(dec(get_account(conn, "total_fees")) + exe.fee))
    record_trade(conn, "buy", market, exe, cash_after, reason)
    log_event(conn, "trade", f"模拟买入 BTC {as_float(exe.quantity):.8f}，成本 {as_float(exe.notional + exe.fee):.2f} USDT")


def execute_sell(
    conn: sqlite3.Connection,
    market: dict[str, Any],
    position: sqlite3.Row,
    exe: Execution,
    reason: str,
) -> None:
    cash = dec(get_account(conn, "cash"))
    proceeds = exe.notional - exe.fee
    cash_after = usdt(cash + proceeds)
    realized = usdt(proceeds - dec(position["cost_amount"]))
    set_account(conn, "cash", as_float(cash_after))
    set_account(conn, "total_fees", as_float(dec(get_account(conn, "total_fees")) + exe.fee))
    set_account(conn, "realized_pnl", as_float(dec(get_account(conn, "realized_pnl")) + realized))
    conn.execute("DELETE FROM position WHERE id=1")
    record_trade(conn, "sell", market, exe, cash_after, reason)
    log_event(conn, "trade", f"模拟卖出 BTC，已实现盈亏 {as_float(realized):.2f} USDT")


def update_position_mark(conn: sqlite3.Connection, market: dict[str, Any]) -> None:
    row = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    if not row:
        return
    high_water = max(float(row["high_water_price"]), float(market["last"]))
    conn.execute(
        "UPDATE position SET last_price=?, high_water_price=? WHERE id=1",
        (market["last"], high_water),
    )


def position_age_hours(opened_at: str) -> float:
    try:
        opened = datetime.fromisoformat(opened_at)
    except ValueError:
        return 0.0
    return max(0.0, (datetime.now() - opened).total_seconds() / 3600)


def maybe_trade(conn: sqlite3.Connection, market: dict[str, Any], signal: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    position = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    if position:
        qty = dec(position["quantity"])
        exe = execution_for("sell", market, qty, settings)
        net_value = exe.notional - exe.fee
        pnl_pct = (net_value - dec(position["cost_amount"])) / dec(position["cost_amount"]) * Decimal("100")
        high_water_drop = (dec(market["last"]) - dec(position["high_water_price"])) / dec(position["high_water_price"]) * Decimal("100")
        age_hours = position_age_hours(position["opened_at"])
        sell_reason = None
        if pnl_pct <= dec(settings["stop_loss_pct"]):
            sell_reason = f"止损触发：费用后盈亏 {pnl_pct:.2f}%"
        elif pnl_pct >= dec(settings["take_profit_pct"]):
            sell_reason = f"止盈触发：费用后盈亏 {pnl_pct:.2f}%"
        elif high_water_drop <= -dec(settings["trailing_stop_pct"]):
            sell_reason = f"移动止盈/止损触发：从高点回落 {high_water_drop:.2f}%"
        elif signal["score"] <= settings["sell_score_threshold"]:
            sell_reason = f"因子转弱：评分 {signal['score']:.2f}"
        elif age_hours >= settings["max_hold_hours"] and pnl_pct > 0:
            sell_reason = f"持仓 {age_hours:.1f} 小时且有盈利，降低隔夜波动暴露"

        if sell_reason:
            execute_sell(conn, market, position, exe, sell_reason)
            return {"type": "sell", "message": sell_reason}
        return {"type": "hold", "message": f"继续持有，费用后盈亏 {pnl_pct:.2f}%"}

    if signal["score"] >= settings["buy_score_threshold"]:
        cash = dec(get_account(conn, "cash"))
        qty, exe = buy_quantity(cash, market, settings)
        if exe is None or qty <= 0:
            return {"type": "hold", "message": "现金缓冲或最小交易额限制，暂不买入"}
        reason = f"BTC 多因子评分 {signal['score']:.2f}：{signal['reason']}"
        execute_buy(conn, market, exe, reason)
        return {"type": "buy", "message": reason}

    return {"type": "hold", "message": f"评分 {signal['score']:.2f}，未达到买入阈值"}


def snapshot_metrics(conn: sqlite3.Connection, market: dict[str, Any]) -> dict[str, float]:
    settings = all_settings(conn)
    cash = dec(get_account(conn, "cash"))
    initial = dec(settings["initial_cash"])
    position = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    btc_value = Decimal("0.00")
    net_btc_value = Decimal("0.00")
    unrealized = Decimal("0.00")
    exit_fee = Decimal("0.00")
    if position:
        qty = dec(position["quantity"])
        btc_value = usdt(dec(market["last"]) * qty)
        exe = execution_for("sell", market, qty, settings)
        net_btc_value = usdt(exe.notional - exe.fee)
        exit_fee = exe.fee
        unrealized = usdt(net_btc_value - dec(position["cost_amount"]))
    gross_assets = usdt(cash + btc_value)
    net_assets = usdt(cash + net_btc_value)
    return {
        "gross_assets": as_float(gross_assets),
        "net_assets": as_float(net_assets),
        "cash": as_float(cash),
        "btc_value": as_float(btc_value),
        "realized_pnl": float(get_account(conn, "realized_pnl", 0.0)),
        "unrealized_pnl": as_float(unrealized),
        "gross_pnl": as_float(gross_assets - initial),
        "net_pnl": as_float(net_assets - initial),
        "estimated_exit_fee": as_float(exit_fee),
        "total_fees": float(get_account(conn, "total_fees", 0.0)),
    }


def record_snapshot(conn: sqlite3.Connection, market: dict[str, Any]) -> dict[str, float]:
    metrics = snapshot_metrics(conn, market)
    conn.execute(
        """
        INSERT INTO equity_snapshots(
            ts, gross_assets, net_assets, cash, btc_value, realized_pnl,
            unrealized_pnl, total_fees, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            now_iso(),
            metrics["gross_assets"],
            metrics["net_assets"],
            metrics["cash"],
            metrics["btc_value"],
            metrics["realized_pnl"],
            metrics["unrealized_pnl"],
            metrics["total_fees"],
            market["source"],
        ),
    )
    return metrics


def refresh_market_only() -> dict[str, Any]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        settings = all_settings(conn)
        market, warning = fetch_market(settings)
        signal = build_signal(market, settings)
        cache_set(conn, "market", market)
        cache_set(conn, "signal", signal)
        update_position_mark(conn, market)
        if warning:
            log_event(conn, "warning", f"行情接口失败，已使用样例数据：{warning}")
        record_snapshot(conn, market)
        conn.commit()
        return build_state(conn, market, signal, warning=warning)


def run_backtest_state() -> dict[str, Any]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        settings = all_settings(conn)
        market, warning = fetch_market(settings, int(settings.get("backtest_candle_limit", 1200)))
        signal = build_signal(market, settings)
        backtest = run_research_backtest(market["candles"], settings)
        cache_set(conn, "market", market)
        cache_set(conn, "signal", signal)
        cache_set(conn, "backtest", backtest)
        if warning:
            log_event(conn, "warning", f"行情接口失败，回测使用样例数据：{warning}")
        conn.commit()
        state = build_state(conn, market, signal, warning=warning)
        state["backtest"] = backtest
        return state


def run_strategy_step() -> dict[str, Any]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        settings = all_settings(conn)
        market, warning = fetch_market(settings)
        signal = build_signal(market, settings)
        cache_set(conn, "market", market)
        cache_set(conn, "signal", signal)
        update_position_mark(conn, market)
        action = maybe_trade(conn, market, signal, settings)
        if warning:
            log_event(conn, "warning", f"行情接口失败，已使用样例数据：{warning}")
        record_snapshot(conn, market)
        conn.commit()
        return build_state(conn, market, signal, action=action, warning=warning)


def load_state_without_fetch() -> dict[str, Any]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        settings = all_settings(conn)
        market = cache_get(conn, "market")
        if market is None:
            market = sample_market(int(settings.get("market_candle_limit", 160)))
            cache_set(conn, "market", market)
        signal = cache_get(conn, "signal")
        if signal is None:
            signal = build_signal(market, settings)
            cache_set(conn, "signal", signal)
        conn.commit()
        return build_state(conn, market, signal)


def build_state(
    conn: sqlite3.Connection,
    market: dict[str, Any],
    signal: dict[str, Any],
    action: dict[str, Any] | None = None,
    warning: str | None = None,
) -> dict[str, Any]:
    settings = all_settings(conn)
    position_row = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    position = None
    if position_row:
        qty = dec(position_row["quantity"])
        exe = execution_for("sell", market, qty, settings)
        net_value = usdt(exe.notional - exe.fee)
        unrealized = usdt(net_value - dec(position_row["cost_amount"]))
        pnl_pct = (unrealized / dec(position_row["cost_amount"]) * Decimal("100")) if dec(position_row["cost_amount"]) else Decimal("0")
        position = dict(position_row)
        position.update(
            {
                "last_price": market["last"],
                "gross_value": as_float(usdt(dec(market["last"]) * qty)),
                "estimated_sell_value": as_float(net_value),
                "estimated_exit_fee": as_float(exe.fee),
                "unrealized_pnl": as_float(unrealized),
                "unrealized_pct": round(float(pnl_pct), 3),
                "age_hours": round(position_age_hours(position_row["opened_at"]), 2),
            }
        )

    return {
        "ok": True,
        "timestamp": now_iso(),
        "warning": warning,
        "settings": settings,
        "market": {
            key: value for key, value in market.items() if key != "candles"
        },
        "candles": market["candles"][-80:],
        "signal": signal,
        "action": action or {"type": "none", "message": ""},
        "account": {
            "cash": float(get_account(conn, "cash")),
            "initial_cash": float(settings["initial_cash"]),
            "created_at": get_account(conn, "created_at", ""),
            "realized_pnl": float(get_account(conn, "realized_pnl", 0.0)),
            "total_fees": float(get_account(conn, "total_fees", 0.0)),
        },
        "metrics": snapshot_metrics(conn, market),
        "position": position,
        "trades": [
            dict(row)
            for row in conn.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 60").fetchall()
        ],
        "events": [
            dict(row)
            for row in conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 30").fetchall()
        ],
        "equity": [
            dict(row)
            for row in conn.execute("SELECT * FROM equity_snapshots ORDER BY id DESC LIMIT 160").fetchall()
        ][::-1],
        "backtest": cache_get(conn, "backtest"),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "BTCQuantSim/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/state"):
            self.send_json(load_state_without_fetch())
            return
        path = self.path.split("?", 1)[0]
        if path == "/":
            path = "/index.html"
        file_path = (STATIC_DIR / path.lstrip("/")).resolve()
        if not str(file_path).startswith(str(STATIC_DIR.resolve())) or not file_path.exists():
            self.send_error(404)
            return
        content_type = "text/plain; charset=utf-8"
        if file_path.suffix == ".html":
            content_type = "text/html; charset=utf-8"
        elif file_path.suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif file_path.suffix == ".js":
            content_type = "application/javascript; charset=utf-8"
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/api/refresh":
            self.send_json(refresh_market_only())
            return
        if self.path == "/api/step":
            self.send_json(run_strategy_step())
            return
        if self.path == "/api/backtest":
            self.send_json(run_backtest_state())
            return
        if self.path == "/api/reset":
            reset_account()
            self.send_json(load_state_without_fetch())
            return
        self.send_error(404)

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the BTC/USDT quant simulator.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8128)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    init_db()
    if args.reset:
        reset_account()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Serving BTC quant simulator at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
