import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import load_workbook

from nse_momentum_radar.config import load_config
from nse_momentum_radar.screener import MATCH_COLUMNS, TRACKER_COLUMNS, export_matches_frame
from nse_momentum_radar.tracker import (
    generate_tracker_rows,
    load_tracker_csv,
    merge_tracker,
    tracker_records,
    write_tracker_xlsx,
)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg["tracker_start_date"] = "2026-12-18"
        self.dates = pd.to_datetime(["2026-12-18", "2026-12-22", "2026-12-23", "2026-12-24"])
        n = len(self.dates)
        daily = np.array([50.0, 50.0, 40.0, 41.0])
        self.panel = pd.DataFrame(
            {
                "open": [100.0, 101.0, 102.0, 103.0],
                "high": [101.0, 102.0, 103.0, 104.0],
                "low": [99.0, 100.0, 101.0, 102.0],
                "close": [100.5, 101.5, 102.5, 103.5],
                "daily_rsi": daily,
                "weekly_rsi": np.full(n, 55.0),
                "monthly_rsi": np.full(n, 65.0),
                "monthly_closes": np.full(n, 30, dtype=int),
                "momentum_1m_pct": np.full(n, 4.5),
                "rs_3m_pct": np.full(n, 2.25),
                "change_1d_pct": np.full(n, 0.5),
            },
            index=self.dates,
        )
        self.data = {
            "calendar": pd.DatetimeIndex(self.dates),
            "as_of": self.dates[-1],
            "panels": {"AAA": self.panel},
            "meta": {"AAA": {"symbol": "AAA", "name": "AAA Ltd", "industry": "Test", "universes": ["NIFTY_500"]}},
        }

    def test_generated_rows_only_on_real_trading_dates_with_matches(self):
        df = generate_tracker_rows(self.cfg, self.data)
        self.assertEqual(list(df.columns), TRACKER_COLUMNS)
        self.assertEqual(list(df["Matched Date"]), ["2026-12-23", "2026-12-24"])
        # No rows for weekend/holiday gaps between the dates.
        for missing in ("2026-12-19", "2026-12-20", "2026-12-21"):
            self.assertNotIn(missing, set(df["Matched Date"]))
        self.assertEqual(df["Symbol"].tolist(), ["AAA", "AAA"])
        self.assertEqual(df["Matched In"].iloc[0], "Nifty 500")
        self.assertIn("reconstructed", df["Source"].iloc[0])
        self.assertIn("daily run", df["Source"].iloc[1])
        self.assertIn("Monthly 65.00 > 60", df["Criteria Matched"].iloc[0])
        self.assertIn("Weekly 55.00 > 50", df["Criteria Matched"].iloc[0])
        self.assertIn("Daily 40.00 in 38-43", df["Criteria Matched"].iloc[0])
        self.assertIn("Monthly closes 30 >= 15", df["Criteria Matched"].iloc[0])
        self.assertNotIn("3M RS", df["Criteria Matched"].iloc[0])  # GFS has no RS rule
        recs = tracker_records(df)
        self.assertEqual(recs[0]["symbol"], "AAA")
        self.assertEqual(recs[0]["monthly_closes"], 30)
        self.assertAlmostEqual(recs[0]["monthly_rsi"], 65.0)

    def test_merge_preserves_older_recorded_rows_and_refreshes_as_of(self):
        existing = pd.DataFrame(
            [
                [c if c != "Matched Date" else "2026-12-18" for c in TRACKER_COLUMNS],
                [c if c != "Matched Date" else "2026-12-23" for c in TRACKER_COLUMNS],
                [c if c != "Matched Date" else "2026-12-24" for c in TRACKER_COLUMNS],
            ],
            columns=TRACKER_COLUMNS,
        )
        existing.loc[0, ["Screen", "Symbol", "Stock Name", "Criteria Matched"]] = ["gfs", "OLD", "Old Ltd", "old row"]
        existing.loc[1, ["Screen", "Symbol", "Stock Name", "Criteria Matched"]] = ["gfs", "AAA", "Old duplicate", "stale duplicate"]
        existing.loc[2, ["Screen", "Symbol", "Stock Name", "Criteria Matched"]] = ["gfs", "STALE", "Stale Ltd", "stale today"]
        generated = generate_tracker_rows(self.cfg, self.data)
        merged = merge_tracker(existing, generated, "2026-12-24")
        keys = list(zip(merged["Matched Date"], merged["Symbol"]))
        self.assertIn(("2026-12-18", "OLD"), keys)  # older recorded rows are preserved
        self.assertNotIn(("2026-12-24", "STALE"), keys)  # today's rows are refreshed
        self.assertEqual(keys, [("2026-12-18", "OLD"), ("2026-12-23", "AAA"), ("2026-12-24", "AAA")])
        row23 = merged[merged["Matched Date"] == "2026-12-23"].iloc[0]
        self.assertIn("reconstructed", row23["Source"])  # generated row wins the duplicate

    def test_empty_generation(self):
        data = dict(self.data)
        panel = self.panel.copy()
        panel["daily_rsi"] = 55.0
        data["panels"] = {"AAA": panel}
        empty = generate_tracker_rows(self.cfg, data)
        self.assertTrue(empty.empty)
        self.assertEqual(list(empty.columns), TRACKER_COLUMNS)

    def test_load_write_xlsx_and_csv_roundtrip(self):
        df = generate_tracker_rows(self.cfg, self.data)
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "gfs_tracker.csv"
            xlsx_path = Path(td) / "gfs_tracker.xlsx"
            df.to_csv(csv_path, index=False)
            write_tracker_xlsx(df, xlsx_path)
            loaded = load_tracker_csv(csv_path)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(list(loaded.columns), TRACKER_COLUMNS)
            wb = load_workbook(xlsx_path)
            self.assertEqual(wb.sheetnames, ["Matched Stocks", "Read Me"])
            ws = wb["Matched Stocks"]
            self.assertEqual([c.value for c in ws[1]], TRACKER_COLUMNS)
            self.assertEqual(ws.max_row, 3)
            self.assertEqual(ws["A2"].value, "2026-12-23")
            self.assertEqual(ws["C2"].value, "AAA")
            self.assertEqual(wb["Read Me"]["A1"].value, "NSE Momentum Radar - GFS Matched Stocks Tracker")
            # load_tracker_csv tolerates missing files
            self.assertTrue(load_tracker_csv(Path(td) / "missing.csv").empty)


if __name__ == "__main__":
    unittest.main()
