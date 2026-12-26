"""Pipeline-level guards: non-trading days must never rewrite or add outputs."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nse_momentum_radar.pipeline import run_pipeline


class HolidaySkipTests(unittest.TestCase):
    def test_no_new_trading_day_skips_all_rewrites(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docs = root / "docs"
            (docs / "data").mkdir(parents=True)
            latest_path = docs / "data" / "latest.json"
            original = {"as_of": "2026-12-24", "generated_at": "2026-12-24T19:00:00+05:30", "sentinel": 1}
            latest_path.write_text(json.dumps(original), encoding="utf-8")

            market = {
                "prices": None,
                "indices": None,
                "as_of": "2026-12-24",
                "added_days": 0,
                "errors": [],
                "trading_days": ["2026-12-23", "2026-12-24"],
            }
            with (
                patch("nse_momentum_radar.pipeline.update_constituents", return_value={}),
                patch("nse_momentum_radar.pipeline.update_market_cache", return_value=market),
                patch(
                    "nse_momentum_radar.pipeline.compute_panels",
                    side_effect=AssertionError("panels must not be rebuilt on a non-trading day"),
                ),
            ):
                result = run_pipeline(
                    data_dir=root / "data",
                    docs_dir=docs,
                    do_notify=False,
                    log=lambda _msg: None,
                )

            self.assertTrue(result["skipped"])
            self.assertEqual(result["as_of"], "2026-12-24")
            self.assertEqual(json.loads(latest_path.read_text(encoding="utf-8")), original)
            self.assertFalse((docs / "data" / "tracker.json").exists())
            self.assertFalse((docs / "data" / "history").exists())


if __name__ == "__main__":
    unittest.main()
