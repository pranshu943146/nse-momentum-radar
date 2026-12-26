import unittest

import numpy as np
import pandas as pd

from nse_momentum_radar.config import ALL_KEY, load_config, rs_min_for, screen_by_id
from nse_momentum_radar.screener import (
    evaluate_row,
    matches_dataframe,
    screen_snapshot,
    signal_mask,
)


GFS_RULES = {"monthly_min": 60.0, "weekly_min": 50.0, "daily_min": 38.0, "daily_max": 43.0}


class EvaluateRowTests(unittest.TestCase):
    def base(self, **kw):
        row = {
            "monthly_rsi": 65.0,
            "weekly_rsi": 55.0,
            "daily_rsi": 40.0,
            "monthly_closes": 30,
            "rs_3m_pct": 3.0,
        }
        row.update(kw)
        return pd.Series(row)

    def test_all_pass(self):
        ev = evaluate_row(self.base(), GFS_RULES, None, 15)
        self.assertTrue(ev["matched"])
        self.assertFalse(ev["near_miss"])
        self.assertEqual(ev["failed_criteria"], [])
        self.assertEqual(ev["rsi_passed"], 3)

    def test_monthly_must_be_strictly_above_60(self):
        self.assertFalse(evaluate_row(self.base(monthly_rsi=60.0), GFS_RULES, None, 15)["matched"])
        self.assertTrue(evaluate_row(self.base(monthly_rsi=60.0001), GFS_RULES, None, 15)["matched"])
        ev = evaluate_row(self.base(monthly_rsi=55.0), GFS_RULES, None, 15)
        self.assertEqual(ev["failed_criteria"], ["Monthly"])
        self.assertTrue(ev["near_miss"])

    def test_weekly_must_be_strictly_above_50(self):
        self.assertFalse(evaluate_row(self.base(weekly_rsi=50.0), GFS_RULES, None, 15)["matched"])
        self.assertTrue(evaluate_row(self.base(weekly_rsi=50.0001), GFS_RULES, None, 15)["matched"])
        ev = evaluate_row(self.base(weekly_rsi=45.0), GFS_RULES, None, 15)
        self.assertEqual(ev["failed_criteria"], ["Weekly"])

    def test_daily_bounds_are_inclusive(self):
        self.assertTrue(evaluate_row(self.base(daily_rsi=38.0), GFS_RULES, None, 15)["matched"])
        self.assertTrue(evaluate_row(self.base(daily_rsi=43.0), GFS_RULES, None, 15)["matched"])
        self.assertFalse(evaluate_row(self.base(daily_rsi=37.99), GFS_RULES, None, 15)["matched"])
        self.assertFalse(evaluate_row(self.base(daily_rsi=43.01), GFS_RULES, None, 15)["matched"])
        self.assertEqual(evaluate_row(self.base(daily_rsi=37.99), GFS_RULES, None, 15)["failed_criteria"], ["Daily"])

    def test_minimum_monthly_bars(self):
        ev = evaluate_row(self.base(monthly_closes=14), GFS_RULES, None, 15)
        self.assertFalse(ev["matched"])
        self.assertFalse(ev["near_miss"])
        self.assertFalse(ev["eligible"])
        self.assertEqual(ev["failed_criteria"], ["History"])
        self.assertTrue(evaluate_row(self.base(monthly_closes=15), GFS_RULES, None, 15)["matched"])

    def test_rs_filter_and_nan(self):
        self.assertFalse(evaluate_row(self.base(rs_3m_pct=0.0), GFS_RULES, 0.0, 15)["matched"])
        self.assertTrue(evaluate_row(self.base(rs_3m_pct=0.01), GFS_RULES, 0.0, 15)["matched"])
        ev = evaluate_row(self.base(rs_3m_pct=np.nan), GFS_RULES, 0.0, 15)
        self.assertFalse(ev["matched"])
        self.assertIn("Relative strength", ev["failed_criteria"])
        self.assertEqual(ev["failed_criteria"], ["Relative strength"])
        self.assertTrue(ev["near_miss"])
        # Without an RS filter a negative RS is fine.
        self.assertTrue(evaluate_row(self.base(rs_3m_pct=-20.0), GFS_RULES, None, 15)["matched"])

    def test_signal_mask_agrees_with_row_evaluator(self):
        n = 20
        panel = pd.DataFrame(
            {
                "monthly_rsi": np.linspace(55, 70, n),
                "weekly_rsi": np.linspace(45, 60, n),
                "daily_rsi": np.linspace(35, 45, n),
                "monthly_closes": [10] * 5 + [20] * (n - 5),
                "rs_3m_pct": np.linspace(-5, 5, n),
            }
        )
        mask = signal_mask(panel, GFS_RULES, None, 15)
        for i in range(n):
            ev = evaluate_row(panel.iloc[i], GFS_RULES, None, 15)
            self.assertEqual(bool(mask.iloc[i]), ev["matched"], f"row {i}")


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.dates = pd.to_datetime(["2026-12-23", "2026-12-24"])
        self.as_of = self.dates[-1]
        self.universe_constituents = {
            "NIFTY_50": ["AAA", "CCC"],
            "NIFTY_NEXT_50": [],
            "NIFTY_MIDCAP_150": ["BBB"],
            "NIFTY_SMALLCAP_250": [],
            "NIFTY_MICROCAP_250": ["BBB"],
            "NIFTY_500": ["AAA", "BBB", "CCC"],
        }
        # Build a fake data bundle matching compute_panels' output contract.
        self.cfg["universes"] = [u for u in self.cfg["universes"] if u["key"] in self.universe_constituents]
        self.by_universe = {
            u["key"]: {
                s: {"symbol": s, "name": f"{s} Ltd", "industry": "Test", "isin": "INE000000000"}
                for s in self.universe_constituents[u["key"]]
            }
            for u in self.cfg["universes"]
        }
        self.memberships = {}
        for u_key, syms in self.universe_constituents.items():
            for s in syms:
                self.memberships.setdefault(s, []).append(u_key)
        meta = {
            s: {"symbol": s, "name": f"{s} Ltd", "industry": "Test", "universes": self.memberships[s]}
            for s in ("AAA", "BBB", "CCC")
        }
        # Values as of the last day:
        # AAA: M 68, W 65, D 40, RS +5 -> GFS pass, Momentum pass (W > 60, RS > 0)
        # BBB: M 62, W 62, D 41, RS -5 -> GFS pass, Momentum fails RS except where no RS filter (Midcap 150 override)
        # CCC: M 66, W 64, D 50, RS +2 -> GFS fail (Daily only), Momentum fails Daily only => near miss
        rows = {
            "AAA": (68.0, 65.0, 40.0, 5.0),
            "BBB": (62.0, 62.0, 41.0, -5.0),
            "CCC": (66.0, 64.0, 50.0, 2.0),
        }
        panels = {}
        for sym, (m, w, d, rs) in rows.items():
            panels[sym] = pd.DataFrame(
                {
                    "open": [100.0, 101.0],
                    "high": [102.0, 103.0],
                    "low": [99.0, 100.0],
                    "close": [100.0, 101.5],
                    "change_1d_pct": [0.0, 1.5],
                    "daily_rsi": [45.0, d],
                    "weekly_rsi": [50.0, w],
                    "monthly_rsi": [60.0, m],
                    "monthly_closes": [39, 40],
                    "momentum_1m_pct": [2.0, 3.0],
                    "rs_3m_pct": [1.0, rs],
                },
                index=self.dates,
            )
        self.data = {
            "calendar": pd.DatetimeIndex(self.dates),
            "as_of": self.as_of,
            "panels": panels,
            "meta": meta,
            "by_universe": self.by_universe,
            "memberships": self.memberships,
            "benchmark_close": pd.Series([25000.0, 25200.0], index=self.dates),
            "indices": pd.DataFrame(
                {
                    "date": ["2026-12-23", "2026-12-24"],
                    "index_name": ["Nifty 50", "Nifty 50"],
                    "close": [25000.0, 25200.0],
                }
            ),
        }
        self.snap = screen_snapshot(self.cfg, self.data, {"universes": {}})

    def test_gfs_matches_all_three_universes(self):
        gfs_all = self.snap["universes"][ALL_KEY]["screens"]["gfs"]
        self.assertEqual(gfs_all["matched_count"], 2)  # AAA and BBB
        self.assertEqual([r["symbol"] for r in gfs_all["matched"]], ["AAA", "BBB"])
        self.assertEqual(gfs_all["near_miss_count"], 1)  # CCC fails only Daily
        self.assertEqual(gfs_all["near_miss"][0]["symbol"], "CCC")
        self.assertEqual(self.snap["universes"]["NIFTY_50"]["screens"]["gfs"]["matched_count"], 1)
        self.assertEqual(self.snap["universes"]["NIFTY_MIDCAP_150"]["screens"]["gfs"]["matched_count"], 1)

    def test_momentum_rs_filter_and_midcap_override(self):
        self.assertEqual(rs_min_for(screen_by_id(self.cfg, "momentum"), ALL_KEY), 0.0)
        self.assertEqual(rs_min_for(screen_by_id(self.cfg, "momentum"), "NIFTY_50"), 0.0)
        self.assertIsNone(rs_min_for(screen_by_id(self.cfg, "momentum"), "NIFTY_MIDCAP_150"))
        all_mom = self.snap["universes"][ALL_KEY]["screens"]["momentum"]
        self.assertEqual([r["symbol"] for r in all_mom["matched"]], ["AAA"])
        mid = self.snap["universes"]["NIFTY_MIDCAP_150"]["screens"]["momentum"]
        self.assertEqual([r["symbol"] for r in mid["matched"]], ["BBB"])
        n500 = self.snap["universes"]["NIFTY_500"]["screens"]["momentum"]
        self.assertEqual([r["symbol"] for r in n500["matched"]], ["AAA"])
        self.assertEqual(n500["near_miss_count"], 2)  # BBB fails RS only, CCC fails Daily only

    def test_matches_dataframe_unions_universes(self):
        mom_df = matches_dataframe(self.cfg, self.snap, "momentum")
        self.assertEqual(sorted(mom_df["symbol"]), ["AAA", "BBB"])
        b = mom_df[mom_df["symbol"] == "BBB"].iloc[0]
        self.assertEqual(b["matched_universes"], ["Nifty Midcap 150"])
        self.assertTrue(pd.isna(b["rs_min"]))
        self.assertNotIn("3M RS", b["criteria_text"])
        a = mom_df[mom_df["symbol"] == "AAA"].iloc[0]
        self.assertTrue(any("NSE" not in u for u in a["matched_universes"]))
        self.assertIn("3M RS +5.00% > 0%", a["criteria_text"])
        gfs_df = matches_dataframe(self.cfg, self.snap, "gfs")
        self.assertEqual(sorted(gfs_df["symbol"]), ["AAA", "BBB"])
        self.assertIn("Monthly 68.00 > 60", gfs_df.set_index("symbol").loc["AAA", "criteria_text"])

    def test_snapshot_metadata(self):
        self.assertEqual(self.snap["as_of"], "2026-12-24")
        self.assertEqual(self.snap["indices"]["Nifty 50"]["close"], 25200.0)
        self.assertEqual(self.snap["indices"]["Nifty 50"]["change_1d_pct"], 0.8)
        self.assertTrue(self.snap["methodology"]["trading_days_only"])
        rows = self.snap["universes"][ALL_KEY]["screens"]["gfs"]["rows"]
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[0]["matched"])
        # AAA retained both its Nifty 50 and Nifty 500 memberships.
        self.assertEqual(set(rows[0]["universes"]), {"NIFTY_50", "NIFTY_500"})


if __name__ == "__main__":
    unittest.main()
