"""HTTP 路由层。"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler
from typing import Any

from btc_quant.config import STATIC_DIR
from btc_quant.db import (
    get_connection, _db_lock, all_settings, get_account, set_account,
    cache_set, cache_get, log_event, reset_account, get_trade_stats,
)
from btc_quant.utils import now_iso, dec, usdt, as_float
from btc_quant.market import fetch_market, sample_market
from btc_quant.signal import build_signal
from btc_quant.regime import detect_regime
from btc_quant.timeframes import multi_tf_confirmation
from btc_quant.execution import (
    execution_for, update_position_mark, maybe_trade,
    position_age_hours,
)
from btc_quant.backtest import run_research_backtest


def snapshot_metrics(conn, market):
    """计算当前资产快照。"""
    settings = all_settings(conn)
    cash = dec(get_account(conn, "cash"))
    initial = dec(settings["initial_cash"])
    position = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    btc_value = dec("0.00")
    net_btc_value = dec("0.00")
    unrealized = dec("0.00")
    exit_fee = dec("0.00")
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


def record_snapshot(conn, market):
    metrics = snapshot_metrics(conn, market)
    conn.execute(
        """INSERT INTO equity_snapshots(ts, gross_assets, net_assets, cash, btc_value,
           realized_pnl, unrealized_pnl, total_fees, source)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (now_iso(), metrics["gross_assets"], metrics["net_assets"],
         metrics["cash"], metrics["btc_value"], metrics["realized_pnl"],
         metrics["unrealized_pnl"], metrics["total_fees"], market["source"]),
    )
    return metrics


def build_state(conn, market, signal, regime_info=None, tf_info=None,
                action=None, warning=None):
    settings = all_settings(conn)
    position_row = conn.execute("SELECT * FROM position WHERE id=1").fetchone()
    position = None
    if position_row:
        qty = dec(position_row["quantity"])
        exe = execution_for("sell", market, qty, settings)
        net_value = usdt(exe.notional - exe.fee)
        unrealized = usdt(net_value - dec(position_row["cost_amount"]))
        pnl_pct = (unrealized / dec(position_row["cost_amount"]) * dec("100")
                    ) if dec(position_row["cost_amount"]) else dec("0")
        position = dict(position_row)
        position.update({
            "last_price": market["last"],
            "gross_value": as_float(usdt(dec(market["last"]) * qty)),
            "estimated_sell_value": as_float(net_value),
            "estimated_exit_fee": as_float(exe.fee),
            "unrealized_pnl": as_float(unrealized),
            "unrealized_pct": round(float(pnl_pct), 3),
            "age_hours": round(position_age_hours(position_row["opened_at"]), 2),
        })

    return {
        "ok": True,
        "timestamp": now_iso(),
        "warning": warning,
        "settings": settings,
        "market": {k: v for k, v in market.items() if k != "candles"},
        "candles": market["candles"][-80:],
        "signal": signal,
        "regime": regime_info,
        "timeframes": tf_info,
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
        "trades": [dict(r) for r in conn.execute(
            "SELECT * FROM trades ORDER BY id DESC LIMIT 60").fetchall()],
        "events": [dict(r) for r in conn.execute(
            "SELECT * FROM events ORDER BY id DESC LIMIT 30").fetchall()],
        "equity": [dict(r) for r in conn.execute(
            "SELECT * FROM equity_snapshots ORDER BY id DESC LIMIT 160").fetchall()][::-1],
        "backtest": cache_get(conn, "backtest"),
    }


def _compute_extras(market, settings):
    """计算市场状态和多时间框架信息。"""
    candles = market["candles"]
    closes = [float(c["close"]) for c in candles]
    regime_info = detect_regime(candles, closes) if settings.get("regime_filter_enabled", True) else None
    tf_info = multi_tf_confirmation(candles) if settings.get("multi_tf_enabled", True) and len(candles) >= 48 else None
    return regime_info, tf_info


def refresh_market_only():
    with _db_lock:
        with get_connection() as conn:
            settings = all_settings(conn)
            market, warning = fetch_market(settings)
            regime_info, tf_info = _compute_extras(market, settings)
            signal = build_signal(market, settings, regime_info)
            cache_set(conn, "market", market)
            cache_set(conn, "signal", signal)
            update_position_mark(conn, market)
            if warning:
                log_event(conn, "warning", f"行情接口失败，已使用样例数据：{warning}")
            record_snapshot(conn, market)
            conn.commit()
            return build_state(conn, market, signal, regime_info, tf_info, warning=warning)


def run_strategy_step():
    with _db_lock:
        with get_connection() as conn:
            settings = all_settings(conn)
            market, warning = fetch_market(settings)
            regime_info, tf_info = _compute_extras(market, settings)
            signal = build_signal(market, settings, regime_info)
            cache_set(conn, "market", market)
            cache_set(conn, "signal", signal)
            update_position_mark(conn, market)
            action = maybe_trade(conn, market, signal, settings, regime_info, tf_info)
            if warning:
                log_event(conn, "warning", f"行情接口失败，已使用样例数据：{warning}")
            record_snapshot(conn, market)
            conn.commit()
            return build_state(conn, market, signal, regime_info, tf_info, action=action, warning=warning)


def run_backtest_state():
    with _db_lock:
        with get_connection() as conn:
            settings = all_settings(conn)
            market, warning = fetch_market(settings, int(settings.get("backtest_candle_limit", 1200)))
            regime_info, tf_info = _compute_extras(market, settings)
            signal = build_signal(market, settings, regime_info)
            backtest = run_research_backtest(market["candles"], settings)
            cache_set(conn, "market", market)
            cache_set(conn, "signal", signal)
            cache_set(conn, "backtest", backtest)
            if warning:
                log_event(conn, "warning", f"行情接口失败，回测使用样例数据：{warning}")
            conn.commit()
            state = build_state(conn, market, signal, regime_info, tf_info, warning=warning)
            state["backtest"] = backtest
            return state


def load_state_without_fetch():
    with get_connection() as conn:
        settings = all_settings(conn)
        market = cache_get(conn, "market")
        if market is None:
            market = sample_market(int(settings.get("market_candle_limit", 160)))
            cache_set(conn, "market", market)
        regime_info, tf_info = _compute_extras(market, settings)
        signal = cache_get(conn, "signal")
        if signal is None:
            signal = build_signal(market, settings, regime_info)
            cache_set(conn, "signal", signal)
        conn.commit()
        return build_state(conn, market, signal, regime_info, tf_info)


def handle_reset():
    with _db_lock:
        with get_connection() as conn:
            reset_account(conn)
    return load_state_without_fetch()


class Handler(BaseHTTPRequestHandler):
    server_version = "BTCQuantSim/2.0"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}")

    def do_GET(self):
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
        ct_map = {".html": "text/html", ".css": "text/css", ".js": "application/javascript",
                   ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml"}
        ct = ct_map.get(file_path.suffix, "text/plain") + "; charset=utf-8"
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        routes = {
            "/api/refresh": refresh_market_only,
            "/api/step": run_strategy_step,
            "/api/backtest": run_backtest_state,
            "/api/reset": handle_reset,
        }
        handler = routes.get(self.path)
        if handler:
            self.send_json(handler())
        else:
            self.send_error(404)

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
