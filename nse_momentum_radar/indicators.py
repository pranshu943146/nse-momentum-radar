"""Pure price/RSI indicator logic.

Definitions (kept intentionally identical to the GFS stock-screener rules):

* RSI: Wilder's RSI(period), seed = simple mean of the first ``period``
  changes, then ``avg = (prev_avg * (period - 1) + current) / period``.
* Weekly closes: last trading day's close of each W-FRI week.
* Monthly closes: last trading day's close of each ME month.
* The current, still-forming week/month uses the latest close available.
* Only real trading days are ever used - nothing is forward-filled onto
  weekends or exchange holidays.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd


# --------------------------------------------------------------------------- #
# RSI
# --------------------------------------------------------------------------- #
def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    """RSI from smoothed average gain/loss. Zero loss -> 100 (or 50 if flat)."""
    if avg_loss == 0.0:
        return 50.0 if avg_gain == 0.0 else 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def wilder_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder RSI(period). First valid value is at positional index ``period``."""
    if period < 1:
        raise ValueError("period must be >= 1")
    s = pd.Series(close, dtype="float64")
    values = s.to_numpy(dtype="float64", copy=True)
    n = len(values)
    out = np.full(n, np.nan)
    if n <= period:
        return pd.Series(out, index=s.index, dtype="float64")

    delta = np.diff(values)
    gain = np.clip(delta, 0.0, None)
    loss = np.clip(-delta, 0.0, None)

    avg_gain = float(gain[:period].mean())
    avg_loss = float(loss[:period].mean())
    out[period] = _rsi_value(avg_gain, avg_loss)
    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + float(gain[i - 1])) / period
        avg_loss = (avg_loss * (period - 1) + float(loss[i - 1])) / period
        out[i] = _rsi_value(avg_gain, avg_loss)
    return pd.Series(out, index=s.index, dtype="float64")


# --------------------------------------------------------------------------- #
# Resampling (trading days only)
# --------------------------------------------------------------------------- #
def _clean_close(close: pd.Series) -> pd.Series:
    s = pd.Series(close, dtype="float64").dropna()
    if not isinstance(s.index, pd.DatetimeIndex):
        s.index = pd.to_datetime(s.index)
    s = s.sort_index()
    s = s[~s.index.duplicated(keep="last")]
    return s


def resample_weekly(daily_close: pd.Series) -> pd.Series:
    """Last trading day's close of each W-FRI week (empty weeks are dropped)."""
    return _clean_close(daily_close).resample("W-FRI").last().dropna()


def resample_monthly(daily_close: pd.Series) -> pd.Series:
    """Last trading day's close of each month (empty months are dropped)."""
    return _clean_close(daily_close).resample("ME").last().dropna()


# --------------------------------------------------------------------------- #
# Snapshot GFS evaluator
# --------------------------------------------------------------------------- #
@dataclass
class GfsResult:
    matched: bool
    reason: str = ""
    close: Optional[float] = None
    daily_rsi: Optional[float] = None
    weekly_rsi: Optional[float] = None
    monthly_rsi: Optional[float] = None
    close_date: Optional[pd.Timestamp] = None
    daily_as_of: Optional[pd.Timestamp] = None
    weekly_as_of: Optional[pd.Timestamp] = None
    monthly_as_of: Optional[pd.Timestamp] = None
    monthly_closes: int = 0
    daily_pass: bool = False
    weekly_pass: bool = False
    monthly_pass: bool = False
    failed: list[str] = field(default_factory=list)


def evaluate_gfs(
    daily_close: pd.Series,
    period: int = 14,
    monthly_min: float = 60.0,
    weekly_min: float = 50.0,
    daily_min: float = 38.0,
    daily_max: float = 43.0,
    min_monthly_bars: int = 15,
) -> GfsResult:
    """Evaluate the GFS rules on one stock's daily closes (up to the last row).

    Rules (all evaluated on the latest Wilder RSI(14)):
        Monthly RSI > monthly_min   (strict, default 60)
        Weekly RSI  > weekly_min    (strict, default 50)
        daily_min <= Daily RSI <= daily_max (inclusive, default 38..43)
    """
    s = _clean_close(daily_close)
    if len(s) <= period + 1:
        return GfsResult(False, "insufficient daily history")

    monthly_close = resample_monthly(s)
    monthly_bars = len(monthly_close)
    if monthly_bars < min_monthly_bars:
        return GfsResult(
            False,
            f"only {monthly_bars} monthly closes; need {min_monthly_bars}",
            monthly_closes=monthly_bars,
        )

    weekly_close = resample_weekly(s)
    if len(weekly_close) <= period:
        return GfsResult(
            False, "insufficient weekly history", monthly_closes=monthly_bars
        )

    daily_rsi = wilder_rsi(s, period)
    weekly_rsi = wilder_rsi(weekly_close, period)
    monthly_rsi = wilder_rsi(monthly_close, period)

    d = daily_rsi.iloc[-1]
    w = weekly_rsi.iloc[-1]
    m = monthly_rsi.iloc[-1]
    if pd.isna(d) or pd.isna(w) or pd.isna(m):
        return GfsResult(False, "RSI not available", monthly_closes=monthly_bars)

    daily_pass = daily_min <= float(d) <= daily_max
    weekly_pass = float(w) > weekly_min
    monthly_pass = float(m) > monthly_min
    failed: list[str] = []
    if not monthly_pass:
        failed.append("Monthly")
    if not weekly_pass:
        failed.append("Weekly")
    if not daily_pass:
        failed.append("Daily")

    return GfsResult(
        matched=daily_pass and weekly_pass and monthly_pass,
        close=float(s.iloc[-1]),
        daily_rsi=float(d),
        weekly_rsi=float(w),
        monthly_rsi=float(m),
        close_date=s.index[-1],
        daily_as_of=daily_rsi.index[-1],
        weekly_as_of=weekly_rsi.index[-1],
        monthly_as_of=monthly_rsi.index[-1],
        monthly_closes=monthly_bars,
        daily_pass=daily_pass,
        weekly_pass=weekly_pass,
        monthly_pass=monthly_pass,
        failed=failed,
    )


# --------------------------------------------------------------------------- #
# As-of-period RSI for every trading day (used by history + backtest)
# --------------------------------------------------------------------------- #
def period_rsi_asof(
    dates: pd.DatetimeIndex,
    close: np.ndarray,
    period: int = 14,
    freq: str = "W-FRI",
) -> tuple[np.ndarray, np.ndarray]:
    """Wilder RSI on period closes, evaluated *as of every trading day*.

    For each trading day the period series is built exactly like
    ``resample(freq).last()`` on the data available up to that day: completed
    periods use their real last trading-day close, the still-forming period
    uses today's close. Only dates present in ``dates`` are evaluated.

    Returns ``(rsi, bars)`` arrays aligned to ``dates`` where ``bars`` is the
    number of period closes available as of that day (including the forming
    period). Empty periods (exchange holidays) never create a bar.
    """
    dates = pd.DatetimeIndex(dates)
    close = np.asarray(close, dtype="float64")
    n = len(close)
    out_rsi = np.full(n, np.nan)
    out_bars = np.zeros(n, dtype=int)
    if n == 0:
        return out_rsi, out_bars

    if freq == "W-FRI":
        key = dates.to_period("W-FRI")
    elif freq in ("ME", "M"):
        key = dates.to_period("M")
    else:  # pragma: no cover - defensive
        raise ValueError(f"unsupported freq: {freq}")

    codes, uniques = pd.factorize(key, sort=True)
    codes = np.asarray(codes, dtype=int)
    k = len(uniques)
    last_close = np.full(k, np.nan)
    last_close[codes] = close  # later (same-period) dates overwrite -> last close
    out_bars = codes + 1

    gain = np.zeros(max(k - 1, 0))
    loss = np.zeros(max(k - 1, 0))
    if k > 1:
        delta = np.diff(last_close)
        gain = np.clip(delta, 0.0, None)
        loss = np.clip(-delta, 0.0, None)

    avg_g = np.full(k, np.nan)
    avg_l = np.full(k, np.nan)
    if k > period:
        g = float(gain[:period].mean())
        l = float(loss[:period].mean())
        avg_g[period] = g
        avg_l[period] = l
        for j in range(period + 1, k):
            g = (g * (period - 1) + float(gain[j - 1])) / period
            l = (l * (period - 1) + float(loss[j - 1])) / period
            avg_g[j] = g
            avg_l[j] = l

    cum_gain = np.concatenate([[0.0], np.cumsum(gain)]) if k > 1 else np.zeros(1)
    cum_loss = np.concatenate([[0.0], np.cumsum(loss)]) if k > 1 else np.zeros(1)

    for i in range(n):
        m = int(codes[i])  # completed periods before the current one
        if m < 1:
            continue
        d = close[i] - last_close[m - 1]
        gd = d if d > 0.0 else 0.0
        ld = -d if d < 0.0 else 0.0
        if m == period:
            # seed = mean of the first `period` changes (completed + forming)
            g = (float(cum_gain[m - 1]) + gd) / period
            l = (float(cum_loss[m - 1]) + ld) / period
        elif m > period:
            g = (float(avg_g[m - 1]) * (period - 1) + gd) / period
            l = (float(avg_l[m - 1]) * (period - 1) + ld) / period
        else:
            continue
        out_rsi[i] = _rsi_value(g, l)

    return out_rsi, out_bars


# --------------------------------------------------------------------------- #
# Full per-trading-day indicator panel for one symbol
# --------------------------------------------------------------------------- #
def build_panel(
    ohlc: pd.DataFrame,
    calendar: pd.DatetimeIndex,
    benchmark_ret: pd.Series,
    period: int = 14,
    momentum_lookback: int = 21,
    rs_lookback: int = 63,
) -> pd.DataFrame:
    """Compute daily indicator rows (one per trading day) for a single symbol.

    ``ohlc`` is indexed by trading date with open/high/low/close columns.
    ``calendar`` is the market-wide list of trading days (from bhavcopy files);
    ``benchmark_ret`` is the benchmark's ``rs_lookback``-day return aligned to
    ``calendar``. No holiday rows are ever created.
    """
    o = ohlc.sort_index()
    o = o[~o.index.duplicated(keep="last")]
    dates = pd.DatetimeIndex(o.index)
    close = o["close"].astype("float64")
    close_arr = close.to_numpy()

    daily_rsi = wilder_rsi(close, period).to_numpy()
    weekly_rsi, _ = period_rsi_asof(dates, close_arr, period=period, freq="W-FRI")
    monthly_rsi, monthly_bars = period_rsi_asof(dates, close_arr, period=period, freq="M")

    momentum_1m = (close / close.shift(momentum_lookback) - 1.0) * 100.0
    change_1d = (close / close.shift(1) - 1.0) * 100.0

    s_cal = close.reindex(calendar)
    stock_ret = s_cal / s_cal.shift(rs_lookback) - 1.0
    bench_ret = benchmark_ret.reindex(calendar)
    rs_3m = ((stock_ret - bench_ret) * 100.0).reindex(dates)

    panel = pd.DataFrame(
        {
            "open": o["open"].astype("float64"),
            "high": o["high"].astype("float64"),
            "low": o["low"].astype("float64"),
            "close": close,
            "daily_rsi": daily_rsi,
            "weekly_rsi": weekly_rsi,
            "monthly_rsi": monthly_rsi,
            "monthly_closes": monthly_bars.astype(int),
            "change_1d_pct": change_1d,
            "momentum_1m_pct": momentum_1m,
            "rs_3m_pct": rs_3m.to_numpy(),
        },
        index=dates,
    )
    return panel
