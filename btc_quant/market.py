"""行情拉取：OKX 公共 API + 样例数据降级。"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
from decimal import Decimal
from typing import Any

from btc_quant.config import SAMPLE_CANDLES
from btc_quant.utils import now_iso, utc_ms_to_iso, dec, fetch_json


def sample_market(size: int = 180) -> dict[str, Any]:
    """生成样例行情数据（离线回测/降级时使用）。"""
    size = max(size, len(SAMPLE_CANDLES))
    candles: list[dict[str, Any]] = []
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
        candles.append({
            "ts": utc_ms_to_iso(start + idx * 3600 * 1000),
            "open": float(open_dec),
            "high": float(high),
            "low": float(low),
            "close": float(close_dec),
            "volume_btc": 1200 + idx * 9,
            "volume_usdt": float(close_dec * Decimal(1200 + idx * 9)),
        })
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
        candles.append({
            "ts": utc_ms_to_iso(item[0]),
            "open": float(item[1]),
            "high": float(item[2]),
            "low": float(item[3]),
            "close": float(item[4]),
            "volume_btc": float(item[5]),
            "volume_usdt": float(item[7]) if len(item) > 7 else float(item[6]),
        })
    return candles


def dedupe_candles(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_ts = {candle["ts"]: candle for candle in candles}
    return [by_ts[ts] for ts in sorted(by_ts)]


def fetch_okx_candles(symbol: str, limit: int = 120) -> list[dict[str, Any]]:
    target = max(1, int(limit))
    first_batch_limit = min(300, target)
    latest_payload = fetch_json(
        okx_url("/api/v5/market/candles", {"instId": symbol, "bar": "1H", "limit": first_batch_limit})
    )
    latest_rows = latest_payload.get("data") or []
    if not latest_rows:
        raise RuntimeError("OKX candles returned no data")
    candles = parse_okx_candles(latest_rows)
    oldest_ms = min(int(row[0]) for row in latest_rows)
    while len(candles) < target:
        page_payload = fetch_json(
            okx_url("/api/v5/market/history-candles", {
                "instId": symbol, "bar": "1H",
                "limit": min(300, target - len(candles) + 5),
                "after": oldest_ms,
            })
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
    """拉取行情，失败时降级到样例数据。只捕获网络相关异常。"""
    requested_limit = int(candle_limit or settings.get("market_candle_limit", 120))
    try:
        return fetch_okx_market(settings["symbol"], requested_limit), None
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError, RuntimeError) as exc:
        if settings.get("sample_fallback", True):
            return sample_market(requested_limit), str(exc)
        raise


def market_from_candles(candles: list[dict[str, Any]], source: str = "backtest") -> dict[str, Any]:
    """从 K 线数据构造 market 字典（回测用）。"""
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
