#!/usr/bin/env python3
"""Compatibility entrypoint for the BTC/USDT quant simulator.

The implementation lives in ``app.py`` and ``btc_quant/*``. Keep this file so
older commands such as ``python3 server.py`` still launch the v2 app.
"""
from __future__ import annotations

from app import main


if __name__ == "__main__":
    main()
