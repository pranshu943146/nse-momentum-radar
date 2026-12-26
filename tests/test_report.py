import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from nse_momentum_radar.config import load_config
from nse_momentum_radar.report import build_history_index, slim_snapshot, write_outputs
from nse_momentum_radar.screener import TRACKER_COLUMNS
from nse_momentum_radar.tracker import write_tracker_xlsx


def match_frame(symbol="AAA"):
    return pd.DataFrame(
        [
            {
                "symbol": symbol,
                "name": f"{symbol} Ltd",
                "industry": "Test",
                "universes": ["NIFTY_500"],
                "close": 101.5,
                "change_1d_pct": 1.5,
                "momentum_1m_pct": 3.0,
                "rs_3m_pct": 5.0,
                "daily_rsi": 40.0,
                "weekly_rsi": 55.0,
                "monthly_rsi": 68.0,
                "monthly_closes": 30,
                "criteria_passed": 3,
                "criteria_total": 3,
                "rsi_passed": 3,
                "eligible": True,
                "matched": True,
                "near_miss": False,
                "failed_criteria": [],
                "matched_universes": ["Nifty 500"],
                "as_of": "2026-12-24",
                "screen_id": "gfs",
                "criteria_text": "Monthly 68.00 > 60; Weekly 55.00 > 50; Daily 40.00 in 38-43; Monthly closes 30 >= 15",
            }
        ]
    )


def snapshot():
    return {
        "as_of": "2026-12-24",
        "generated_at": "2026-12-26T10:00:00+05:30",
        "source": "NSE public archive",
        "universe_order": ["ALL"],
        "indices": {"Nifty 50": {"close": 25200.0, "change_1d_pct": 0.8}},
        "screens": [{"id": "gfs"}],
        "universes": {
            "ALL": {
                "key": "ALL",
                "label": "All tracked indices",
                "constituent_count": 1,
                "available": 1,
                "screens": {
                    "gfs": {
                        "rs_min": None,
                        "rules": ["Monthly RSI(14) > 60"],
                        "available": 1,
                        "matched_count": 1,
                        "near_miss_count": 0,
                        "matched": [{"symbol": "AAA"}],
                        "rows": [{"symbol": "AAA", "matched": True}],
                    }
                },
            }
        },
    }


class ReportTests(unittest.TestCase):
    def test_write_outputs_creates_dashboard_data_and_history(self):
        cfg = load_config()
        gfs_df = match_frame()
        empty_mom = pd.DataFrame(columns=list(gfs_df.columns))
        tracker_df = pd.DataFrame(
            [
                {
                    "Matched Date": "2026-12-24",
                    "Screen": "gfs",
                    "Symbol": "AAA",
                    "Stock Name": "AAA Ltd",
                    "Industry": "Test",
                    "Close": 101.5,
                    "Daily RSI (14)": 40.0,
                    "Weekly RSI (14)": 55.0,
                    "Monthly RSI (14)": 68.0,
                    "1M Momentum %": 3.0,
                    "3M RS %": 5.0,
                    "Monthly Closes": 30,
                    "Criteria Matched": "Monthly 68.00 > 60",
                    "Matched In": "Nifty 500",
                    "Source": "NSE public bhavcopy daily closes (daily run)",
                }
            ],
            columns=TRACKER_COLUMNS,
        )
        backtest = {"available": True, "metrics": {"total_return_pct": 1.0}, "equity_curve": [], "trades": []}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docs = root / "docs"
            tracker_csv = root / "data" / "tracker" / "gfs_tracker.csv"
            tracker_xlsx = root / "data" / "tracker" / "gfs_tracker.xlsx"
            write_tracker_xlsx(tracker_df, tracker_xlsx)
            write_outputs(cfg, snapshot(), gfs_df, empty_mom, tracker_df, backtest, tracker_csv, tracker_xlsx, docs, log=lambda m: None)

            latest = json.loads((docs / "data" / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual(latest["as_of"], "2026-12-24")
            gfs = latest["universes"]["ALL"]["screens"]["gfs"]
            self.assertNotIn("matched", gfs)  # duplicated list stripped from web JSON
            self.assertEqual(gfs["matched_count"], 1)
            self.assertEqual(gfs["rows"][0]["symbol"], "AAA")

            self.assertTrue((docs / "data" / "tracker.json").exists())
            self.assertTrue((docs / "data" / "backtest.json").exists())
            self.assertTrue((docs / "data" / "downloads" / "gfs_tracker.csv").exists())
            self.assertTrue((docs / "data" / "downloads" / "gfs_tracker.xlsx").exists())
            self.assertTrue((docs / "data" / "downloads" / "latest_gfs_matches.csv").exists())
            self.assertTrue((docs / "data" / "downloads" / "latest_momentum_matches.csv").exists())
            self.assertTrue((docs / "data" / "history" / "2026-12-24.json").exists())
            self.assertTrue((docs / "data" / "history" / "gfs_matches_2026-12-24.csv").exists())

            hist = json.loads((docs / "data" / "history" / "2026-12-24.json").read_text(encoding="utf-8"))
            self.assertEqual(hist["counts"], {"gfs": 1, "momentum": 0})
            self.assertEqual(hist["gfs_matches"][0]["symbol"], "AAA")

            idx = json.loads((docs / "data" / "history" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual([e["date"] for e in idx["dates"]], ["2026-12-24"])
            self.assertEqual(idx["dates"][0]["gfs_count"], 1)

            # No holiday entry is created just because it is between weekdays.
            hist_dir = docs / "data" / "history"
            (hist_dir / "2026-12-25.json").write_text(
                json.dumps({"date": "2026-12-25", "gfs_matches": [], "momentum_matches": []}), encoding="utf-8"
            )
            # build_history_index only reads files; it never synthesises dates.
            entries = build_history_index(hist_dir)
            self.assertEqual([e["date"] for e in entries], ["2026-12-25", "2026-12-24"])

            tracker_json = json.loads((docs / "data" / "tracker.json").read_text(encoding="utf-8"))
            self.assertEqual(tracker_json["rows"][0]["symbol"], "AAA")

            # CSV export header format is stable.
            header = (docs / "data" / "downloads" / "latest_gfs_matches.csv").read_text(encoding="utf-8").splitlines()[0]
            self.assertTrue(header.startswith("Symbol,Name,Industry,Close,Date,Daily_RSI,Weekly_RSI,Monthly_RSI"))


if __name__ == "__main__":
    unittest.main()
