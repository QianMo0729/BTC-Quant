import unittest
import tempfile
import sqlite3
from pathlib import Path

from btc_quant.backtest import run_backtest_from_candles, run_research_backtest
from btc_quant.config import DEFAULT_SETTINGS
from btc_quant.data_provider import CandleProvider, validate_candles
from btc_quant.execution import (
    ExecutionModel, bt_execution, buy_quantity, execution_for, market_from_execution_price,
    maybe_trade,
)
from btc_quant.features import build_feature_row, build_feature_series
from btc_quant.labels import triple_barrier_labels
from btc_quant.market import sample_market
from btc_quant.montecarlo import monte_carlo_validation
from btc_quant.signal import build_signal
from btc_quant.utils import btc_qty, dec, now_iso


class BtcEngineTests(unittest.TestCase):
    def setUp(self):
        self.settings = DEFAULT_SETTINGS.copy()
        self.settings["factor_weights"] = DEFAULT_SETTINGS["factor_weights"].copy()
        self.market = sample_market()

    def memory_conn(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE account(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE position(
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
            CREATE TABLE trades(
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
            CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL);
            """
        )
        conn.execute("INSERT INTO account(key, value) VALUES ('cash', '50.0')")
        conn.execute("INSERT INTO account(key, value) VALUES ('trade_count', '0')")
        conn.execute("INSERT INTO account(key, value) VALUES ('win_count', '0')")
        conn.execute("INSERT INTO account(key, value) VALUES ('gross_profit', '0.0')")
        conn.execute("INSERT INTO account(key, value) VALUES ('gross_loss', '0.0')")
        conn.execute("INSERT INTO account(key, value) VALUES ('total_fees', '0.0')")
        conn.execute("INSERT INTO account(key, value) VALUES ('realized_pnl', '0.0')")
        return conn

    def test_signal_has_extended_crypto_factors(self):
        signal = build_signal(self.market, self.settings)
        self.assertIn("trend_alignment", signal["factors"])
        self.assertIn("liquidity_spread", signal["factors"])
        self.assertIn("rsi_balance", signal["factors"])
        self.assertIn("adx_filter", signal["factors"])
        self.assertIn("regime_confidence", signal["factors"])
        self.assertGreaterEqual(signal["score"], 0)

    def test_signal_uses_settings_factor_weights(self):
        baseline = build_signal(self.market, self.settings)
        adjusted = self.settings.copy()
        adjusted["factor_weights"] = self.settings["factor_weights"].copy()
        adjusted["factor_weights"]["trend_alignment"] = 0
        changed = build_signal(self.market, adjusted)
        self.assertGreater(baseline["factors"]["trend_alignment"], 0)
        self.assertEqual(changed["factors"]["trend_alignment"], 0)
        self.assertLess(changed["score"], baseline["score"])

    def test_buy_execution_charges_fee_and_slippage(self):
        qty = btc_qty("0.01")
        exe = execution_for("buy", self.market, qty, self.settings)
        self.assertGreater(float(exe.fee), 0)
        self.assertGreater(float(exe.slippage_cost), 0)
        self.assertGreater(float(exe.fill_price), float(exe.quote_price))

    def test_sell_execution_charges_fee_and_slippage(self):
        qty = btc_qty("0.01")
        exe = execution_for("sell", self.market, qty, self.settings)
        self.assertGreater(float(exe.fee), 0)
        self.assertGreater(float(exe.slippage_cost), 0)
        self.assertLess(float(exe.fill_price), float(exe.quote_price))

    def test_buy_quantity_keeps_cash_buffer(self):
        qty, exe = buy_quantity(dec("50"), self.market, self.settings)
        self.assertGreater(float(qty), 0)
        self.assertIsNotNone(exe)
        self.assertLessEqual(float(exe.notional + exe.fee), 40)

    def test_trade_gate_blocks_low_expected_edge(self):
        conn = self.memory_conn()
        signal = build_signal(self.market, self.settings)
        settings = self.settings.copy()
        settings["factor_weights"] = self.settings["factor_weights"].copy()
        settings["min_expected_edge_pct"] = 100.0
        result = maybe_trade(conn, self.market, signal, settings)
        self.assertEqual(result["type"], "hold")
        self.assertIn("edge_block", result["message"])

    def test_trade_gate_blocks_cooldown_after_exit(self):
        conn = self.memory_conn()
        conn.execute(
            """INSERT INTO trades(ts, side, symbol, quote_price, fill_price, quantity, notional, fee,
               slippage_cost, cash_after, reason) VALUES (?, 'sell', 'BTC-USDT', 1, 1, 1, 1, 0.01, 0, 50, 'test')""",
            (now_iso(),),
        )
        signal = build_signal(self.market, self.settings)
        settings = self.settings.copy()
        settings["factor_weights"] = self.settings["factor_weights"].copy()
        settings["min_expected_edge_pct"] = 0.0
        result = maybe_trade(conn, self.market, signal, settings)
        self.assertEqual(result["type"], "hold")
        self.assertIn("cooldown_block", result["message"])

    def test_trade_gate_blocks_multi_timeframe_conflict(self):
        conn = self.memory_conn()
        signal = build_signal(self.market, self.settings)
        settings = self.settings.copy()
        settings["factor_weights"] = self.settings["factor_weights"].copy()
        settings["min_expected_edge_pct"] = 0.0
        result = maybe_trade(conn, self.market, signal, settings, tf_info={"can_trade": False})
        self.assertEqual(result["type"], "hold")
        self.assertIn("multi_tf_block", result["message"])

    def test_backtest_execution_reuses_shared_execution_model(self):
        qty = btc_qty("0.01")
        fill_open = 70000.0
        model = ExecutionModel(self.settings)
        market = market_from_execution_price(fill_open)
        self.assertEqual(execution_for("buy", market, qty, self.settings),
                         model.execution_for_price("buy", fill_open, qty))
        self.assertEqual(bt_execution("sell", fill_open, qty, self.settings),
                         model.execution_for("sell", market, qty))

    def test_backtest_declares_leakage_control(self):
        result = run_backtest_from_candles(self.market["candles"], self.settings, warmup=30)
        self.assertIn("candle i close", result["leakage_control"])
        self.assertIn("candle i+1 open", result["leakage_control"])
        self.assertGreater(result["summary"]["bars"], result["summary"]["warmup_bars"])

    def test_backtest_trade_times_are_after_warmup_signal(self):
        result = run_backtest_from_candles(self.market["candles"], self.settings, warmup=30)
        if result["trades"]:
            first_trade_ts = result["trades"][0]["ts"]
            self.assertEqual(first_trade_ts, self.market["candles"][31]["ts"])

    def test_backtest_buy_trades_obey_order_constraints(self):
        result = run_backtest_from_candles(self.market["candles"], self.settings, warmup=30)
        max_notional = self.settings["initial_cash"] * self.settings["max_position_pct"]
        for trade in result["trades"]:
            if trade["side"] == "buy":
                self.assertGreaterEqual(trade["notional"], self.settings["min_trade_usdt"])
                self.assertLessEqual(trade["notional"] + trade["fee"], max_notional)

    def test_sample_backtest_no_longer_fails_default_warmup(self):
        market = sample_market()
        result = run_backtest_from_candles(market["candles"], self.settings)
        self.assertGreater(result["summary"]["tested_bars"], 0)

    def test_research_backtest_includes_benchmark_and_optimization(self):
        market = sample_market(220)
        result = run_research_backtest(market["candles"], self.settings)
        self.assertIn("benchmark", result)
        self.assertIn("baselines", result)
        self.assertIn("data_quality", result)
        self.assertIn("optimization", result)
        self.assertIn("total_return_pct", result["benchmark"])
        self.assertIn("ema_8_21_cross", result["baselines"]["items"])
        self.assertEqual(result["summary"]["initial_cash"], 50.0)
        self.assertEqual(result["benchmark"]["initial_cash"], 50.0)

    def test_monte_carlo_bootstrap_distribution_is_not_degenerate(self):
        trades = [
            {"side": "sell", "pnl": 1.0},
            {"side": "sell", "pnl": -1.0},
            {"side": "sell", "pnl": 2.0},
            {"side": "sell", "pnl": -2.0},
        ]
        result = monte_carlo_validation(trades, n_simulations=1000, initial_capital=50.0)
        self.assertEqual(result["n_trades"], 4)
        self.assertNotEqual(result["p05_final_return_pct"], result["p95_final_return_pct"])
        self.assertIn("p95_max_drawdown_pct", result)
        self.assertIn("longest_loss_streak_p95", result)

    def test_candle_provider_cache_roundtrip_and_quality_report(self):
        candles = sample_market(12)["candles"][:3]
        with tempfile.TemporaryDirectory() as tmp:
            provider = CandleProvider(Path(tmp) / "candles.sqlite")
            self.assertEqual(provider.update_local_cache("BTC-USDT", "1H", candles), 3)
            loaded = provider.load_candles("BTC-USDT", "1H")
        self.assertEqual([c["ts"] for c in loaded], [c["ts"] for c in candles])
        quality = validate_candles([candles[1], candles[0], candles[0]])
        self.assertEqual(quality["duplicate_count"], 1)
        self.assertEqual(quality["out_of_order_count"], 1)

    def test_feature_series_does_not_look_ahead(self):
        candles = sample_market(120)["candles"]
        baseline = build_feature_series(candles, self.settings, start_index=80)[0]
        modified = [c.copy() for c in candles]
        modified[100]["close"] = modified[100]["close"] * 10
        changed = build_feature_series(modified, self.settings, start_index=80)[0]
        self.assertEqual(baseline["ts"], changed["ts"])
        self.assertEqual(baseline["ret_1h"], changed["ret_1h"])
        self.assertEqual(baseline["weighted_factor_trend_alignment"], changed["weighted_factor_trend_alignment"])

    def test_feature_row_contains_research_feature_groups(self):
        row = build_feature_row(sample_market(120)["candles"][:90], self.settings)
        for key in ["ret_24h", "atr_pct", "ema8_21_gap", "rsi14", "volume_z_24h",
                    "vwap_deviation", "spread_pct", "raw_factor_trend_alignment"]:
            self.assertIn(key, row)

    def test_triple_barrier_label_uses_first_barrier_hit(self):
        candles = [
            {"ts": f"2026-01-01T0{i}:00:00+00:00", "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
             "volume_btc": 1.0, "volume_usdt": 100.0}
            for i in range(6)
        ]
        candles[3]["high"] = 103.0
        candles[4]["low"] = 95.0
        labels = triple_barrier_labels(
            candles, [1], self.settings, pt_mult=0.1, sl_mult=0.1,
            horizon_bars=4, min_profit_after_cost_pct=0.2,
        )
        self.assertEqual(labels[0]["label"], 1)
        self.assertEqual(labels[0]["exit_reason"], "take_profit")
        self.assertEqual(labels[0]["exit_index"], 3)


if __name__ == "__main__":
    unittest.main()
