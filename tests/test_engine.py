import unittest

import server


class BtcEngineTests(unittest.TestCase):
    def setUp(self):
        self.settings = server.DEFAULT_SETTINGS.copy()
        self.settings["factor_weights"] = server.DEFAULT_SETTINGS["factor_weights"].copy()
        self.market = server.sample_market()

    def test_signal_has_extended_crypto_factors(self):
        signal = server.build_signal(self.market, self.settings)
        self.assertIn("trend_alignment", signal["factors"])
        self.assertIn("liquidity_spread", signal["factors"])
        self.assertIn("rsi_balance", signal["factors"])
        self.assertGreaterEqual(signal["score"], 0)

    def test_buy_execution_charges_fee_and_slippage(self):
        qty = server.btc("0.01")
        exe = server.execution_for("buy", self.market, qty, self.settings)
        self.assertGreater(float(exe.fee), 0)
        self.assertGreater(float(exe.slippage_cost), 0)
        self.assertGreater(float(exe.fill_price), float(exe.quote_price))

    def test_sell_execution_charges_fee_and_slippage(self):
        qty = server.btc("0.01")
        exe = server.execution_for("sell", self.market, qty, self.settings)
        self.assertGreater(float(exe.fee), 0)
        self.assertGreater(float(exe.slippage_cost), 0)
        self.assertLess(float(exe.fill_price), float(exe.quote_price))

    def test_buy_quantity_keeps_cash_buffer(self):
        qty, exe = server.buy_quantity(server.dec("50"), self.market, self.settings)
        self.assertGreater(float(qty), 0)
        self.assertIsNotNone(exe)
        self.assertLessEqual(float(exe.notional + exe.fee), 45)

    def test_backtest_declares_leakage_control(self):
        result = server.run_backtest_from_candles(self.market["candles"], self.settings, warmup=30)
        self.assertIn("candle i close", result["leakage_control"])
        self.assertIn("candle i+1 open", result["leakage_control"])
        self.assertGreater(result["summary"]["bars"], result["summary"]["warmup_bars"])

    def test_backtest_trade_times_are_after_warmup_signal(self):
        result = server.run_backtest_from_candles(self.market["candles"], self.settings, warmup=30)
        if result["trades"]:
            first_trade_ts = result["trades"][0]["ts"]
            self.assertEqual(first_trade_ts, self.market["candles"][31]["ts"])

    def test_sample_backtest_no_longer_fails_default_warmup(self):
        market = server.sample_market()
        result = server.run_backtest_from_candles(market["candles"], self.settings)
        self.assertGreater(result["summary"]["tested_bars"], 0)

    def test_research_backtest_includes_benchmark_and_optimization(self):
        market = server.sample_market(220)
        result = server.run_research_backtest(market["candles"], self.settings)
        self.assertIn("benchmark", result)
        self.assertIn("optimization", result)
        self.assertIn("total_return_pct", result["benchmark"])
        self.assertEqual(result["summary"]["initial_cash"], 50.0)
        self.assertEqual(result["benchmark"]["initial_cash"], 50.0)


if __name__ == "__main__":
    unittest.main()
