"""工具函数：时间、精度、HTTP 请求。"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from typing import Any


def now_iso() -> str:
    """当前时间 ISO 格式（含时区）。"""
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def utc_ms_to_iso(value: str | int | float) -> str:
    """毫秒时间戳转 ISO 字符串。"""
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
    return dec(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def btc_qty(value: Any) -> Decimal:
    return dec(value).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)


def price_q(value: Any) -> Decimal:
    return dec(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def as_float(value: Any) -> float:
    return float(value)


def fetch_json(url: str, timeout: int = 10) -> dict[str, Any]:
    """发起 HTTP GET 请求并解析 JSON。"""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) BTCQuantSim/2.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))
