import unittest
import tempfile
from pathlib import Path

from btc_quant.backtest import run_backtest_from_candles, run_research_backtest
from btc_quant.config import DEFAULT_SETTINGS
from btc_quant.data_provider import CandleProvider, validate_candles
from btc_quant.execution import (
    ExecutionModel, bt_execution, buy_quantity, execution_for, market_from_execution_price,
)
from btc_quant.market import sample_market
from btc_quant.montecarlo import monte_carlo_validation
from btc_quant.signal import build_signal
from btc_quant.utils import btc_qty, dec


class BtcEngineTests(unittest.TestCase):
    def setUp(self):
        self.settings = DEFAULT_SETTINGS.copy()
        self.settings["factor_weights"] = DEFAULT_SETTINGS["factor_weights"].copy()
        self.market = sample_market()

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
        self.assertLessEqual(float(exe.notional + exe.fee), 45)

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


if __name__ == "__main__":
    unittest.main()
