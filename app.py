#!/usr/bin/env python3
"""BTC/USDT 量化模拟盘 v2.0 — 多因子择时 + 市场状态检测 + 智能仓位管理。

运行: python3 app.py
重置: python3 app.py --reset
"""
from __future__ import annotations

import argparse
from http.server import ThreadingHTTPServer

from btc_quant.db import init_db, reset_account
from btc_quant.router import Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the BTC/USDT quant simulator v2.0.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8128)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    init_db()
    if args.reset:
        reset_account()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"🚀 BTC/USDT Quant Simulator v2.0 at http://{args.host}:{args.port}")
    print(f"   14 因子信号引擎 | 市场状态检测 | 智能仓位管理 | Chandelier Exit")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
