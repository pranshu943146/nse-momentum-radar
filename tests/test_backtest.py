import copy
import unittest

import numpy as np
import pandas as pd

from nse_momentum_radar.backtest import run_backtest


def make_cfg(**backtest_overrides):
    cfg = {
        "rsi_period": 14,
        "min_monthly_bars": 15,
        "backtest_years": 3,
        "benchmark_index_name": "Nifty 50",
        "benchmark_index_code": "NIFTY 50",
        "universes": [],
        "index_names": ["Nifty 50"],
        "screens": [
            {
                "id": "gfs",
                "label": "GFS RSI(14)",
                "short_label": "GFS",
                "description": "",
                "monthly_min": 60.0,
                "weekly_min": 50.0,
                "daily_min": 38.0,
                "daily_max": 43.0,
                "rs_min": None,
                "rs_min_overrides": {},
            }
        ],
        "backtest": {
            "screen": "gfs",
            "universe": "ALL",
            "hold_days": 3,
            "stop_lookback_days": 2,
            "use_stop_loss": True,
            "max_positions": 1,
            "rank_by": "monthly_rsi",
            "cost_bps": 0.0,
            "initial_capital": 100000.0,
        },
    }
    cfg["backtest"].update(backtest_overrides)
    return cfg


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.dates = pd.bdate_range("2026-11-02", periods=14)
        n = len(self.dates)
        self.open = np.array([100, 101, 102, 105, 106, 104, 100, 100, 101, 101, 104, 104, 104, 104], dtype=float)
        self.high = np.array([101, 102, 103, 107, 107, 105, 101, 103, 104, 104, 105, 105, 105, 105], dtype=float)
        self.low = np.array([100, 100, 99, 104, 102, 98, 99, 99, 99, 99, 103, 103, 103, 103], dtype=float)
        self.close = np.array([100, 101, 101, 106, 103, 100, 100, 102, 104, 103, 104, 104, 104, 104], dtype=float)
        self.bench = np.linspace(100.0, 110.0, n)

        def make_panel(signal_days):
            daily = np.full(n, 50.0)
            daily[list(signal_days)] = 40.0
            return pd.DataFrame(
                {
                    "open": self.open,
                    "high": self.high,
                    "low": self.low,
                    "close": self.close,
                    "daily_rsi": daily,
                    "weekly_rsi": np.full(n, 60.0),
                    "monthly_rsi": np.full(n, 70.0),
                    "monthly_closes": np.full(n, 30, dtype=int),
                    "momentum_1m_pct": np.full(n, 1.0),
                    "rs_3m_pct": np.full(n, 5.0),
                },
                index=self.dates,
            )

        aaa = make_panel([2, 6])
        self.data = {
            "calendar": pd.DatetimeIndex(self.dates),
            "as_of": self.dates[-1],
            "panels": {"AAA": aaa},
            "meta": {"AAA": {"symbol": "AAA", "name": "AAA Ltd", "industry": "Test", "universes": ["NIFTY_500"]}},
            "memberships": {"AAA": ["NIFTY_500"]},
            "by_universe": {},
            "benchmark_close": pd.Series(self.bench, index=self.dates),
            "indices": pd.DataFrame(),
        }

    def test_entry_next_open_stop_loss_and_time_exit(self):
        res = run_backtest(make_cfg(), self.data)
        self.assertTrue(res["available"])
        ps = res["params"]
        self.assertEqual(ps["entry_rule"], "Enter at next trading day's open after a signal close.")
        self.assertEqual(ps["start_date"], self.dates[0].date().isoformat())
        self.assertEqual(ps["end_date"], self.dates[-1].date().isoformat())
        trades = res["trades"]
        self.assertEqual(len(trades), 2)

        t1, t2 = trades
        # Signal at idx 2 close -> entry idx 3 open (105), not idx 2 (no look-ahead).
        self.assertEqual(t1["signal_date"], self.dates[2].date().isoformat())
        self.assertEqual(t1["entry_date"], self.dates[3].date().isoformat())
        self.assertEqual(t1["entry_price"], 105.0)
        self.assertEqual(t1["stop_price"], 99.0)  # min(low[idx1], low[idx2])
        self.assertEqual(t1["exit_date"], self.dates[5].date().isoformat())
        self.assertEqual(t1["exit_price"], 99.0)
        self.assertEqual(t1["exit_reason"], "stop_loss")
        self.assertEqual(t1["holding_days"], 3)
        self.assertAlmostEqual(t1["allocated"], 100000.0, places=2)
        self.assertAlmostEqual(t1["pnl"], 100000.0 * (99.0 / 105.0 - 1.0), places=2)
        self.assertAlmostEqual(t1["return_pct"], (99.0 / 105.0 - 1.0) * 100.0, places=2)

        # Second signal at idx 6 close -> entry idx 7 open 100, time exit at idx 9 close 103.
        self.assertEqual(t2["signal_date"], self.dates[6].date().isoformat())
        self.assertEqual(t2["entry_date"], self.dates[7].date().isoformat())
        self.assertEqual(t2["entry_price"], 100.0)
        self.assertEqual(t2["stop_price"], 98.0)  # min(low[idx5], low[idx6])
        self.assertEqual(t2["exit_date"], self.dates[9].date().isoformat())
        self.assertEqual(t2["exit_price"], 103.0)
        self.assertEqual(t2["exit_reason"], "time_exit")
        self.assertEqual(t2["holding_days"], 3)

        cash_after_t1 = 100000.0 * 99.0 / 105.0
        expected_final = cash_after_t1 * 103.0 / 100.0
        self.assertAlmostEqual(res["metrics"]["end_equity"], expected_final, places=2)
        self.assertAlmostEqual(res["metrics"]["total_return_pct"], (expected_final / 100000.0 - 1.0) * 100.0, places=2)
        self.assertEqual(res["open_positions"], [])

        ts = res["trade_stats"]
        self.assertEqual(ts["closed_trades"], 2)
        self.assertEqual(ts["win_rate_pct"], 50.0)
        self.assertEqual(ts["exit_reasons"], {"stop_loss": 1, "time_exit": 1})
        self.assertAlmostEqual(ts["avg_holding_days"], 3.0)

        # Benchmark: 100 -> 110 = +10%.
        self.assertAlmostEqual(res["benchmark_metrics"]["total_return_pct"], 10.0, places=2)
        self.assertEqual(len(res["equity_curve"]), len(self.dates))
        self.assertEqual(res["equity_curve"][0]["strategy"], 100000.0)

    def test_costs_reduce_returns(self):
        no_cost = run_backtest(make_cfg(cost_bps=0.0), self.data)
        with_cost = run_backtest(make_cfg(cost_bps=50.0), self.data)
        self.assertLess(with_cost["metrics"]["end_equity"], no_cost["metrics"]["end_equity"])
        self.assertLess(with_cost["trades"][0]["return_pct"], no_cost["trades"][0]["return_pct"])

    def test_max_positions_and_ranking(self):
        data = copy.deepcopy(self.data)
        bbb = data["panels"]["AAA"].copy()
        bbb["monthly_rsi"] = 80.0  # ranks above AAA (70)
        data["panels"]["BBB"] = bbb
        data["meta"]["BBB"] = {"symbol": "BBB", "name": "BBB Ltd", "industry": "Test", "universes": ["NIFTY_500"]}
        res = run_backtest(make_cfg(max_positions=1), data)
        # Both signal on idx 2 and 6; with one slot, BBB (higher monthly RSI) wins both.
        self.assertEqual([t["symbol"] for t in res["trades"]], ["BBB", "BBB"])

        res2 = run_backtest(make_cfg(max_positions=2), data)
        self.assertEqual(len(res2["open_positions"]), 0)
        self.assertEqual(len(res2["trades"]), 4)
        self.assertEqual(sorted({t["symbol"] for t in res2["trades"]}), ["AAA", "BBB"])

    def test_gap_below_stop_skips_entry(self):
        data = copy.deepcopy(self.data)
        # Gap the idx 3 open below the stop of 99 so the setup is invalidated.
        data["panels"]["AAA"].loc[self.dates[3], "open"] = 98.0
        data["panels"]["AAA"].loc[self.dates[3], "low"] = 96.0
        res = run_backtest(make_cfg(hold_days=3), data)
        # First signal skipped; only the second signal trades.
        self.assertEqual(len(res["trades"]), 1)
        self.assertEqual(res["trades"][0]["signal_date"], self.dates[6].date().isoformat())

    def test_no_signals_gives_flat_equity(self):
        data = copy.deepcopy(self.data)
        data["panels"]["AAA"]["daily_rsi"] = 55.0
        res = run_backtest(make_cfg(), data)
        self.assertTrue(res["available"])
        self.assertEqual(res["trades"], [])
        self.assertAlmostEqual(res["metrics"]["end_equity"], 100000.0, places=2)
        self.assertEqual(res["metrics"]["total_return_pct"], 0.0)
        self.assertAlmostEqual(res["benchmark_metrics"]["total_return_pct"], 10.0, places=2)

    def test_open_position_marked_to_market_at_end(self):
        data = copy.deepcopy(self.data)
        data["panels"]["AAA"]["daily_rsi"] = 50.0
        data["panels"]["AAA"].loc[self.dates[10], "low"] = 90.0
        data["panels"]["AAA"].loc[self.dates[11], "low"] = 91.0
        data["panels"]["AAA"].loc[self.dates[11], "daily_rsi"] = 40.0  # entry idx 12, no time to exit
        res = run_backtest(make_cfg(), data)
        self.assertEqual(res["trades"], [])
        self.assertEqual(len(res["open_positions"]), 1)
        op = res["open_positions"][0]
        self.assertEqual(op["entry_date"], self.dates[12].date().isoformat())
        self.assertEqual(op["last_price"], 104.0)
        self.assertEqual(res["trade_stats"]["open_positions"], 1)
        self.assertAlmostEqual(res["metrics"]["end_equity"], 100000.0 * 104.0 / 104.0, places=2)


if __name__ == "__main__":
    unittest.main()
