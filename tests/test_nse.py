import tempfile
import unittest
from pathlib import Path

import pandas as pd

from nse_momentum_radar import nse
from nse_momentum_radar.store import (
    _weekdays,
    load_constituents_file,
    update_market_cache,
    update_constituents,
)


BHAV = b"""SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER
RELIANCE, EQ, 24-Dec-2026, 1500.00, 1510.00, 1520.00, 1500.00, 1515.00, 1518.50, 1512.00, 1000, 100, 10, 500, 50
XYZ, BE, 24-Dec-2026, 10, 10, 11, 9, 10.5, 10.5, 10, 100, 1, 1, 50, 50
BAD, EQ, 24-Dec-2026, 10, 0, 11, 9, 10.5, 0, 10, 100, 1, 1, 50, 50
DUP, EQ, 24-Dec-2026, 10, 10, 11, 9, 10.5, 10.5, 10, 100, 1, 1, 50, 50
DUP, EQ, 24-Dec-2026, 10, 10, 12, 9, 11.5, 11.5, 10, 100, 1, 1, 50, 50
"""

INDEX = (
    "\ufeffIndex Name,Index Date,Open Index Value,High Index Value,Low Index Value,"
    "Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield\n"
    "Nifty 50,24-12-2026,25000,25200,24900,25100,100,0.4,1,1,20,3,1\n"
    "Nifty Midcap 150,24-12-2026,20000,20200,19900,20100,50,0.25,1,1,25,3,1\n"
    "Some Other Index,24-12-2026,1,1,1,1,0,0,0,0,0,0,0\n"
).encode("utf-8")

CONSTITUENTS = (
    "Company Name,Industry,Symbol,Series,ISIN Code\n"
    "Alpha Ltd.,Financial Services,ALPHA,EQ,INE000000001\n"
    "Beta & Co.,Capital Goods,BETA,EQ,INE000000002\n"
    "Alpha Ltd.,Financial Services,ALPHA,EQ,INE000000001\n"
).encode("utf-8")


class ParseTests(unittest.TestCase):
    def test_parse_bhavcopy_keeps_only_valid_eq_rows(self):
        df = nse.parse_bhavcopy(BHAV, __import__("datetime").date(2026, 12, 24))
        self.assertEqual(list(df["symbol"]), ["RELIANCE", "DUP"])
        self.assertEqual(df["date"].iloc[0], "2026-12-24")
        self.assertAlmostEqual(float(df.loc[df["symbol"] == "RELIANCE", "close"].iloc[0]), 1518.50)
        # Duplicate symbol keeps the last row.
        self.assertAlmostEqual(float(df.loc[df["symbol"] == "DUP", "close"].iloc[0]), 11.5)

    def test_parse_bhavcopy_empty_or_bad_layout(self):
        self.assertTrue(nse.parse_bhavcopy(b"", __import__("datetime").date(2026, 12, 24)).empty)
        with self.assertRaises(ValueError):
            nse.parse_bhavcopy(b"A,B\n1,2\n", __import__("datetime").date(2026, 12, 24))

    def test_parse_index_close_filters_names(self):
        df = nse.parse_index_close(INDEX, __import__("datetime").date(2026, 12, 24), ["Nifty 50", "Nifty Midcap 150"])
        self.assertEqual(set(df["index_name"]), {"Nifty 50", "Nifty Midcap 150"})
        self.assertAlmostEqual(float(df.loc[df["index_name"] == "Nifty 50", "close"].iloc[0]), 25100.0)

    def test_parse_constituents_dedupes_symbols(self):
        rows = nse.parse_constituents(CONSTITUENTS)
        self.assertEqual([r["symbol"] for r in rows], ["ALPHA", "BETA"])
        self.assertEqual(rows[0]["name"], "Alpha Ltd.")
        self.assertEqual(rows[1]["name"], "Beta & Co.")
        with self.assertRaises(ValueError):
            nse.parse_constituents(b"Foo,Bar\n1,2\n")

    def test_urls_and_weekdays(self):
        import datetime as dt

        self.assertEqual(
            nse.bhavcopy_url(dt.date(2026, 12, 24)),
            "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_24122026.csv",
        )
        days = _weekdays(dt.date(2026, 12, 25), dt.date(2026, 12, 29))
        self.assertEqual([d.isoformat() for d in days], ["2026-12-25", "2026-12-28", "2026-12-29"])
        self.assertEqual(_weekdays(dt.date(2026, 12, 29), dt.date(2026, 12, 25)), [])


class CacheTests(unittest.TestCase):
    def test_offline_with_empty_cache_fails_clearly(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(RuntimeError):
                update_market_cache(td, {"history_years": 5, "index_names": ["Nifty 50"]}, offline=True, log=lambda m: None)
        with self.assertRaises(RuntimeError):
            update_constituents(td, {"universes": []}, offline=True, log=lambda m: None)

    def test_offline_uses_existing_cache_without_network(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pd.DataFrame(
                {
                    "date": ["2026-12-23", "2026-12-24"],
                    "symbol": ["AAA", "AAA"],
                    "open": [10.0, 11.0],
                    "high": [12.0, 13.0],
                    "low": [9.0, 10.0],
                    "close": [11.0, 12.0],
                }
            ).to_csv(root / "prices.csv.gz", index=False, compression="gzip")
            pd.DataFrame({"date": ["2026-12-23", "2026-12-24"], "index_name": ["Nifty 50", "Nifty 50"], "close": [100.0, 101.0]}).to_csv(
                root / "indices.csv.gz", index=False, compression="gzip"
            )
            res = update_market_cache(root, {"history_years": 5, "index_names": ["Nifty 50"]}, offline=True, log=lambda m: None)
            self.assertEqual(res["as_of"], "2026-12-24")
            self.assertEqual(res["previous_trading_day"], "2026-12-23")
            self.assertEqual(res["trading_days"], ["2026-12-23", "2026-12-24"])
            self.assertEqual(res["added_days"], 0)
            # Existing cached constituents survive an offline refresh.
            (root / "constituents.json").write_text(
                '{"universes": {"NIFTY_50": {"label": "Nifty 50", "file": "x.csv", "updated": "2026-12-24", "constituents": [{"symbol": "AAA", "name": "AAA Ltd", "industry": "Test", "isin": "INE1"}]}}}',
                encoding="utf-8",
            )
            cfg = {"universes": [{"key": "NIFTY_50", "label": "Nifty 50", "file": "x.csv"}]}
            universes = update_constituents(root, cfg, offline=True, log=lambda m: None)
            self.assertIn("NIFTY_50", universes)
            loaded = load_constituents_file(root)
            self.assertEqual(loaded["universes"]["NIFTY_50"]["constituents"][0]["symbol"], "AAA")


if __name__ == "__main__":
    unittest.main()
