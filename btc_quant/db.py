"""数据库层：SQLite 初始化、CRUD、缓存、快照。"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from btc_quant.config import DATA_DIR, DB_PATH, DEFAULT_SETTINGS
from btc_quant.utils import now_iso, dec, usdt, as_float

_db_lock = threading.Lock()


def get_connection() -> sqlite3.Connection:
    """获取带 WAL 模式和 row_factory 的连接。"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _db_lock:
        with get_connection() as conn:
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
                set_account(conn, "trade_count", 0)
                set_account(conn, "win_count", 0)
                set_account(conn, "gross_profit", 0.0)
                set_account(conn, "gross_loss", 0.0)
            conn.commit()


def get_setting(conn: sqlite3.Connection, key: str) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return DEFAULT_SETTINGS.get(key)
    return json.loads(row["value"])


def all_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    settings = DEFAULT_SETTINGS.copy()
    settings["factor_weights"] = DEFAULT_SETTINGS["factor_weights"].copy()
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


def reset_account(conn: sqlite3.Connection | None = None) -> None:
    def _do(c: sqlite3.Connection) -> None:
        settings = all_settings(c)
        c.execute("DELETE FROM position")
        c.execute("DELETE FROM trades")
        c.execute("DELETE FROM equity_snapshots")
        c.execute("DELETE FROM events")
        c.execute("DELETE FROM market_cache")
        set_account(c, "cash", settings["initial_cash"])
        set_account(c, "created_at", now_iso())
        set_account(c, "realized_pnl", 0.0)
        set_account(c, "total_fees", 0.0)
        set_account(c, "trade_count", 0)
        set_account(c, "win_count", 0)
        set_account(c, "gross_profit", 0.0)
        set_account(c, "gross_loss", 0.0)
        log_event(c, "info", "账户已重置为 50 USDT BTC 现货模拟模式")
        c.commit()

    with _db_lock:
        if conn:
            _do(conn)
        else:
            with get_connection() as c:
                _do(c)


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


def get_trade_stats(conn: sqlite3.Connection) -> dict[str, float]:
    """从历史交易中提取胜率、平均盈亏等统计信息（用于 Kelly 准则）。"""
    trade_count = int(get_account(conn, "trade_count", 0))
    win_count = int(get_account(conn, "win_count", 0))
    gross_profit = float(get_account(conn, "gross_profit", 0.0))
    gross_loss = float(get_account(conn, "gross_loss", 0.0))
    if trade_count < 5:
        return {"win_rate": 0.5, "avg_win": 1.0, "avg_loss": 1.0, "sufficient": False}
    win_rate = win_count / trade_count if trade_count else 0.5
    loss_count = trade_count - win_count
    avg_win = gross_profit / win_count if win_count else 1.0
    avg_loss = abs(gross_loss) / loss_count if loss_count else 1.0
    return {
        "win_rate": win_rate,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "sufficient": trade_count >= 10,
    }
