"""配置常量与默认参数。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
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
    "min_cash_buffer": 10.0,
    "buy_cash_fraction": 0.20,
    "max_position_pct": 0.35,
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
    "smart_sizing_enabled": True,
    "regime_filter_enabled": True,
    "multi_tf_enabled": True,
    "require_multi_tf_confirmation": True,
    "min_expected_edge_pct": 0.50,
    "cooldown_hours_after_exit": 12,
    "max_trades_per_day": 1,
    "min_hold_hours": 6,
    "max_fees_per_rolling_30d_pct": 1.0,
    "max_daily_loss_pct": 1.0,
    "tiered_tp_enabled": True,
    "factor_weights": {
        "trend_alignment": 14,
        "momentum_stack": 12,
        "volatility_control": 10,
        "volume_confirmation": 8,
        "liquidity_spread": 8,
        "rsi_balance": 8,
        "drawdown_control": 8,
        "cost_efficiency": 8,
        "adx_filter": 6,
        "vwap_bias": 6,
        "macd_momentum": 5,
        "stoch_rsi_signal": 5,
        "volume_divergence": 4,
        "regime_confidence": 4,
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
