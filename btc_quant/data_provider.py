"""历史 K 线缓存与质量检查。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from btc_quant.config import DB_PATH
from btc_quant.market import fetch_okx_candles


class CandleProvider:
    """SQLite-backed OHLCV cache for research backtests."""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candle_cache (
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                ts TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume_btc REAL NOT NULL,
                volume_usdt REAL NOT NULL,
                PRIMARY KEY(symbol, timeframe, ts)
            )
            """
        )
        return conn

    def fetch_ohlcv(self, symbol: str, timeframe: str = "1H", limit: int = 1200) -> list[dict[str, Any]]:
        if timeframe != "1H":
            raise ValueError("only 1H timeframe is currently supported")
        return fetch_okx_candles(symbol, limit)

    def update_local_cache(self, symbol: str, timeframe: str, candles: list[dict[str, Any]]) -> int:
        conn = self.connect()
        try:
            conn.executemany(
                """
                INSERT OR REPLACE INTO candle_cache(
                    symbol, timeframe, ts, open, high, low, close, volume_btc, volume_usdt
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        symbol, timeframe, c["ts"], c["open"], c["high"], c["low"], c["close"],
                        c.get("volume_btc", 0.0), c.get("volume_usdt", 0.0),
                    )
                    for c in candles
                ],
            )
            conn.commit()
        finally:
            conn.close()
        return len(candles)

    def load_candles(
        self,
        symbol: str,
        timeframe: str = "1H",
        start: str | None = None,
        end: str | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM candle_cache WHERE symbol=? AND timeframe=?"
        params: list[Any] = [symbol, timeframe]
        if start:
            query += " AND ts >= ?"
            params.append(start)
        if end:
            query += " AND ts <= ?"
            params.append(end)
        query += " ORDER BY ts"
        conn = self.connect()
        try:
            rows = conn.execute(query, params).fetchall()
        finally:
            conn.close()
        return [
            {
                "ts": row["ts"],
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume_btc": row["volume_btc"],
                "volume_usdt": row["volume_usdt"],
            }
            for row in rows
        ]


def validate_candles(candles: list[dict[str, Any]], expected_seconds: int = 3600) -> dict[str, Any]:
    """Report duplicate, out-of-order and gap issues without mutating data."""
    if not candles:
        return {"count": 0, "duplicate_count": 0, "out_of_order_count": 0, "gap_count": 0, "gaps": []}

    from datetime import datetime

    seen: set[str] = set()
    duplicate_count = 0
    out_of_order_count = 0
    gaps: list[dict[str, Any]] = []
    previous_ts: str | None = None
    previous_dt: datetime | None = None

    for candle in candles:
        ts = candle["ts"]
        if ts in seen:
            duplicate_count += 1
        seen.add(ts)
        current_dt = datetime.fromisoformat(ts)
        if previous_ts is not None:
            if ts < previous_ts:
                out_of_order_count += 1
            if previous_dt is not None:
                delta = int((current_dt - previous_dt).total_seconds())
                if delta > expected_seconds:
                    gaps.append({"from": previous_ts, "to": ts, "missing_seconds": delta - expected_seconds})
        previous_ts = ts
        previous_dt = current_dt

    return {
        "count": len(candles),
        "duplicate_count": duplicate_count,
        "out_of_order_count": out_of_order_count,
        "gap_count": len(gaps),
        "gaps": gaps[:20],
    }
