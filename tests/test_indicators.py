import unittest

import numpy as np
import pandas as pd

from nse_momentum_radar.indicators import (
    build_panel,
    evaluate_gfs,
    period_rsi_asof,
    resample_monthly,
    resample_weekly,
    wilder_rsi,
)


def gfs_series(seed=25, n=900):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2022-01-03", periods=n)
    drift = np.where(np.arange(n) < n - 12, 0.0020, -0.010)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0, 0.011, n) + drift))
    return pd.Series(close, index=dates)


class WilderRsiTests(unittest.TestCase):
    def test_strictly_rising_is_100(self):
        s = pd.Series(np.arange(1, 25, dtype=float))
        r = wilder_rsi(s, 14)
        self.assertTrue(np.isnan(r.iloc[13]))
        self.assertAlmostEqual(r.iloc[14], 100.0)

    def test_strictly_falling_is_0(self):
        s = pd.Series(np.arange(25, 0, -1, dtype=float))
        r = wilder_rsi(s, 14)
        self.assertAlmostEqual(r.iloc[14], 0.0)

    def test_flat_is_50(self):
        s = pd.Series(np.full(25, 10.0))
        r = wilder_rsi(s, 14)
        self.assertAlmostEqual(r.iloc[14], 50.0)

    def test_manual_wilder_seed_and_smoothing(self):
        close = pd.Series([10, 11, 10, 12, 11, 13, 12], dtype=float)
        # period=3: first 3 changes: +1, -1, +2 -> avg_gain=1.0, avg_loss=1/3
        r = wilder_rsi(close, 3)
        self.assertTrue(np.isnan(r.iloc[2]))
        expected3 = 100 - 100 / (1 + (1.0 / (1.0 / 3.0)))
        self.assertAlmostEqual(r.iloc[3], expected3)
        # next change is -1: avg_gain=(1*2+0)/3, avg_loss=(1/3*2+1)/3
        ag = (1.0 * 2 + 0.0) / 3
        al = ((1.0 / 3.0) * 2 + 1.0) / 3
        self.assertAlmostEqual(r.iloc[4], 100 - 100 / (1 + ag / al))

    def test_first_valid_position_is_period(self):
        s = pd.Series(np.linspace(10, 20, 30) + np.sin(np.arange(30)))
        r = wilder_rsi(s, 14)
        self.assertTrue(r.iloc[:14].isna().all())
        self.assertFalse(pd.isna(r.iloc[14]))


class ResampleTests(unittest.TestCase):
    def test_weekly_uses_last_trading_day_and_drops_empty_weeks(self):
        idx = pd.to_datetime(
            ["2026-01-02", "2026-01-05", "2026-01-08", "2026-01-12"]
        )  # Fri, Mon, Thu (Fri 9th holiday), Mon
        s = pd.Series([10.0, 11.0, 12.0, 13.0], index=idx)
        w = resample_weekly(s)
        self.assertEqual(len(w), 3)
        self.assertEqual(w.iloc[0], 10.0)  # week ending 2026-01-02
        self.assertEqual(w.iloc[1], 12.0)  # week ending 2026-01-09: last trading day was Thu 8th
        self.assertEqual(w.index[1], pd.Timestamp("2026-01-09"))
        self.assertEqual(w.iloc[2], 13.0)  # forming week ending 2026-01-16 gets latest close
        # empty week 2026-01-23 must not exist
        self.assertNotIn(pd.Timestamp("2026-01-23"), w.index)

    def test_monthly_uses_last_trading_day(self):
        idx = pd.to_datetime(["2026-01-29", "2026-01-30", "2026-02-27", "2026-03-02"])
        s = pd.Series([1.0, 2.0, 3.0, 4.0], index=idx)
        m = resample_monthly(s)
        self.assertEqual(list(m.values), [2.0, 3.0, 4.0])
        self.assertEqual(m.index[0], pd.Timestamp("2026-01-31"))
        self.assertEqual(m.index[1], pd.Timestamp("2026-02-28"))
        self.assertEqual(m.index[2], pd.Timestamp("2026-03-31"))


class EvaluateGfsTests(unittest.TestCase):
    def test_seed_25_series_matches_with_expected_values(self):
        s = gfs_series(25)
        r = evaluate_gfs(s, period=14, monthly_min=60, weekly_min=50, daily_min=38, daily_max=43, min_monthly_bars=15)
        self.assertTrue(r.matched, r.reason)
        self.assertAlmostEqual(r.daily_rsi, 38.17, places=2)
        self.assertAlmostEqual(r.weekly_rsi, 60.13, places=2)
        self.assertAlmostEqual(r.monthly_rsi, 81.31, places=2)
        self.assertEqual(r.monthly_closes, len(resample_monthly(s)))
        self.assertEqual(r.close_date, s.index[-1])

    def test_strict_monthly_and_weekly_thresholds(self):
        # Daily 38..43 inclusive; monthly must be strictly > 60, weekly strictly > 50.
        base = gfs_series(25)
        r = evaluate_gfs(base, monthly_min=float(evaluate_gfs(base).monthly_rsi), weekly_min=0, daily_min=0, daily_max=100)
        self.assertFalse(r.matched)
        self.assertFalse(r.monthly_pass)
        r2 = evaluate_gfs(base, monthly_min=0, weekly_min=float(evaluate_gfs(base).weekly_rsi), daily_min=0, daily_max=100)
        self.assertFalse(r2.matched)
        self.assertFalse(r2.weekly_pass)

    def test_daily_bounds_inclusive(self):
        s = gfs_series(25)
        dr = evaluate_gfs(s).daily_rsi
        self.assertTrue(evaluate_gfs(s, monthly_min=0, weekly_min=0, daily_min=dr - 0.001, daily_max=dr + 0.001).matched)
        self.assertFalse(evaluate_gfs(s, monthly_min=0, weekly_min=0, daily_min=dr + 1e-9, daily_max=50).matched)
        self.assertFalse(evaluate_gfs(s, monthly_min=0, weekly_min=0, daily_min=0, daily_max=dr - 1e-9).matched)

    def test_insufficient_monthly_history(self):
        s = gfs_series(25)
        r = evaluate_gfs(s, min_monthly_bars=1000)
        self.assertFalse(r.matched)
        self.assertIn("monthly closes", r.reason)

    def test_only_real_trading_rows_in_panel(self):
        s = gfs_series(25)
        # Remove a holiday week from the daily series.
        holiday = pd.Timestamp("2023-04-14")
        s2 = s[s.index != holiday]
        bench = pd.Series(0.0, index=s2.index)
        panel = build_panel(
            pd.DataFrame({"open": s2, "high": s2 * 1.01, "low": s2 * 0.99, "close": s2}),
            calendar=s2.index,
            benchmark_ret=bench,
        )
        self.assertEqual(len(panel), len(s2))
        self.assertNotIn(holiday, panel.index)
        self.assertEqual(list(panel.index), list(s2.index))


class PeriodRsiAsOfTests(unittest.TestCase):
    def test_matches_snapshot_resample_for_every_day(self):
        s = gfs_series(7, n=420)
        close = s.to_numpy()
        dates = pd.DatetimeIndex(s.index)
        for freq, resample_fn in (("W-FRI", resample_weekly), ("M", resample_monthly)):
            rsi, bars = period_rsi_asof(dates, close, period=14, freq=freq)
            for i in (0, 5, 14, 40, 120, 260, len(dates) - 1):
                sub = s.iloc[: i + 1]
                res = resample_fn(sub)
                expected = wilder_rsi(res, 14).iloc[-1]
                got = rsi[i]
                if pd.isna(expected):
                    self.assertTrue(np.isnan(got), (freq, i))
                else:
                    self.assertAlmostEqual(got, expected, places=9, msg=f"{freq} at {i}")
                self.assertEqual(int(bars[i]), len(res), f"{freq} bars at {i}")

    def test_bars_do_not_increment_on_holiday_gap(self):
        dates = pd.DatetimeIndex(
            ["2026-01-28", "2026-01-29", "2026-01-30", "2026-02-02", "2026-02-03"]
        )
        close = np.array([10.0, 11.0, 12.0, 12.5, 13.0])
        _, bars = period_rsi_asof(dates, close, period=2, freq="M")
        self.assertEqual(list(bars), [1, 1, 1, 2, 2])


class PanelIndicatorTests(unittest.TestCase):
    def test_momentum_and_relative_strength(self):
        dates = pd.bdate_range("2026-01-01", periods=80)
        close = np.arange(1, 81, dtype=float) * 10
        bench = 100 * (1.0 + 0.0005) ** np.arange(80)
        bench_ret = pd.Series(bench, index=dates).pct_change(63)
        panel = build_panel(
            pd.DataFrame({"open": close, "high": close, "low": close, "close": close}, index=dates),
            calendar=dates,
            benchmark_ret=bench_ret,
            momentum_lookback=21,
            rs_lookback=63,
        )
        self.assertAlmostEqual(panel["momentum_1m_pct"].iloc[-1], (800.0 / 590.0 - 1) * 100, places=9)
        stock_ret = 800.0 / 170.0 - 1
        exp_rs = (stock_ret - float(bench_ret.iloc[-1])) * 100
        self.assertAlmostEqual(panel["rs_3m_pct"].iloc[-1], exp_rs, places=9)
        self.assertAlmostEqual(panel["change_1d_pct"].iloc[-1], (800.0 / 790.0 - 1) * 100, places=9)


if __name__ == "__main__":
    unittest.main()
