"""Run the configured RSI/momentum screens over the tracked NSE universes.

Everything here works on real trading-day panels built by
``indicators.build_panel``. A symbol's row on a trading day only uses closes
up to and including that day, so the same helpers power the live snapshot,
the reconstructed GFS tracker and the backtest without look-ahead.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Iterable, Optional

import numpy as np
import pandas as pd

from . import nse
from .config import ALL_KEY, ALL_LABEL, rs_min_for, rule_texts, universe_label
from .indicators import build_panel


# --------------------------------------------------------------------------- #
# Universe helpers
# --------------------------------------------------------------------------- #
def build_universe_index(
    cfg: dict[str, Any], constituents: dict[str, Any]
) -> tuple[dict[str, dict[str, dict]], dict[str, list[str]]]:
    """Return ``universe -> symbol -> constituent`` and ``symbol -> universes``."""
    by_universe: dict[str, dict[str, dict]] = {}
    memberships: dict[str, list[str]] = {}
    for u in cfg["universes"]:
        key = u["key"]
        entry = constituents.get(key) or {}
        rows = entry.get("constituents", []) if isinstance(entry, dict) else []
        mapping: dict[str, dict] = {}
        for rec in rows:
            sym = str(rec.get("symbol", "")).strip().upper()
            if not sym or sym in mapping:
                continue
            mapping[sym] = rec
            memberships.setdefault(sym, []).append(key)
        by_universe[key] = mapping
    return by_universe, memberships


def trading_calendar(prices: pd.DataFrame, as_of: Optional[str] = None) -> pd.DatetimeIndex:
    dates = pd.to_datetime(prices["date"].astype(str), errors="coerce").dropna()
    if as_of:
        dates = dates[dates <= pd.Timestamp(as_of)]
    return pd.DatetimeIndex(sorted(dates.unique()))


def benchmark_series(
    indices: pd.DataFrame, name: str, calendar: pd.DatetimeIndex
) -> pd.Series:
    """Benchmark close aligned to the trading calendar (ffill only if a file is missing)."""
    if indices is None or indices.empty:
        return pd.Series(np.nan, index=calendar, dtype="float64")
    sub = indices[indices["index_name"].astype(str) == name].copy()
    if sub.empty:
        return pd.Series(np.nan, index=calendar, dtype="float64")
    s = pd.Series(
        pd.to_numeric(sub["close"], errors="coerce").to_numpy(),
        index=pd.to_datetime(sub["date"].astype(str)),
    ).dropna()
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.reindex(calendar).ffill()


def compute_panels(
    cfg: dict[str, Any],
    prices: pd.DataFrame,
    indices: pd.DataFrame,
    constituents: dict[str, Any],
    as_of: Optional[str] = None,
) -> dict[str, Any]:
    """Build a daily indicator panel for every tracked constituent."""
    by_universe, memberships = build_universe_index(cfg, constituents)
    tracked = set(memberships)
    calendar = trading_calendar(prices, as_of)
    if len(calendar) == 0:
        raise RuntimeError("No trading days available in the price cache.")
    as_of_ts = calendar[-1]

    bench_name = cfg["benchmark_index_name"]
    bench_close = benchmark_series(indices, bench_name, calendar)
    rs_lookback = int(cfg["rs_lookback_days"])
    bench_ret = bench_close.pct_change(rs_lookback)

    px = prices.copy()
    px["symbol"] = px["symbol"].astype(str).str.upper()
    px["_date"] = pd.to_datetime(px["date"].astype(str), errors="coerce")
    px = px[
        px["symbol"].isin(tracked)
        & px["_date"].notna()
        & (px["_date"] <= as_of_ts)
    ]
    for col in ("open", "high", "low", "close"):
        px[col] = pd.to_numeric(px[col], errors="coerce")
    px = px.dropna(subset=["open", "high", "low", "close"])

    meta: dict[str, dict[str, Any]] = {}
    panels: dict[str, pd.DataFrame] = {}
    for sym, grp in px.groupby("symbol", sort=True):
        grp = grp.sort_values("_date").drop_duplicates("_date", keep="last")
        if len(grp) < 2:
            continue
        ohlc = grp.set_index("_date")[["open", "high", "low", "close"]]
        panel = build_panel(
            ohlc,
            calendar,
            bench_ret,
            period=int(cfg["rsi_period"]),
            momentum_lookback=int(cfg["momentum_lookback_days"]),
            rs_lookback=rs_lookback,
        )
        panels[sym] = panel
        u_keys = memberships.get(sym, [])
        name = sym
        industry = ""
        for u_key in u_keys:
            rec = by_universe.get(u_key, {}).get(sym)
            if rec:
                name = rec.get("name") or name
                industry = industry or (rec.get("industry") or "")
        meta[sym] = {
            "symbol": sym,
            "name": name,
            "industry": industry,
            "universes": u_keys,
        }

    return {
        "calendar": calendar,
        "as_of": as_of_ts,
        "panels": panels,
        "meta": meta,
        "by_universe": by_universe,
        "memberships": memberships,
        "benchmark_close": bench_close,
        "indices": indices,
    }


# --------------------------------------------------------------------------- #
# Rule evaluation
# --------------------------------------------------------------------------- #
def signal_mask(
    panel: pd.DataFrame,
    screen: dict[str, Any],
    rs_min: Optional[float],
    min_monthly_bars: int,
) -> pd.Series:
    """Boolean mask of days where ``screen`` passes on ``panel`` (as of each day)."""
    if panel.empty:
        return pd.Series(dtype=bool)
    mask = (
        (panel["monthly_closes"] >= int(min_monthly_bars))
        & panel["monthly_rsi"].notna()
        & panel["weekly_rsi"].notna()
        & panel["daily_rsi"].notna()
        & (panel["monthly_rsi"] > float(screen["monthly_min"]))
        & (panel["weekly_rsi"] > float(screen["weekly_min"]))
        & (panel["daily_rsi"] >= float(screen["daily_min"]))
        & (panel["daily_rsi"] <= float(screen["daily_max"]))
    )
    if rs_min is not None:
        mask &= panel["rs_3m_pct"].notna() & (panel["rs_3m_pct"] > float(rs_min))
    return mask.fillna(False)


def evaluate_row(
    panel_row: pd.Series,
    screen: dict[str, Any],
    rs_min: Optional[float],
    min_monthly_bars: int,
) -> dict[str, Any]:
    """Evaluate the rules on a single panel row and explain what passed/failed."""
    fails: list[str] = []
    rsi_passed = 0
    monthly_bars = int(panel_row.get("monthly_closes", 0) or 0)
    healthy = monthly_bars >= int(min_monthly_bars) and all(
        not pd.isna(panel_row.get(k)) for k in ("daily_rsi", "weekly_rsi", "monthly_rsi")
    )
    if not healthy:
        fails.append("History")
    else:
        monthly_ok = float(panel_row["monthly_rsi"]) > float(screen["monthly_min"])
        weekly_ok = float(panel_row["weekly_rsi"]) > float(screen["weekly_min"])
        daily_ok = float(screen["daily_min"]) <= float(panel_row["daily_rsi"]) <= float(screen["daily_max"])
        rsi_passed = int(monthly_ok) + int(weekly_ok) + int(daily_ok)
        if not monthly_ok:
            fails.append("Monthly")
        if not weekly_ok:
            fails.append("Weekly")
        if not daily_ok:
            fails.append("Daily")
        if rs_min is not None:
            rs_val = panel_row.get("rs_3m_pct")
            if pd.isna(rs_val) or not (float(rs_val) > float(rs_min)):
                fails.append("Relative strength")
    matched = healthy and not fails
    return {
        "matched": bool(matched),
        "near_miss": bool(healthy and not matched and len(fails) == 1),
        "failed_criteria": fails,
        "rsi_passed": rsi_passed,
        "eligible": bool(healthy),
    }


def _clean_number(value: Any, digits: int = 2) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, digits)


def make_row(
    symbol: str,
    meta: dict[str, Any],
    panel: pd.DataFrame,
    as_of_ts: pd.Timestamp,
    screen: dict[str, Any],
    rs_min: Optional[float],
    min_monthly_bars: int,
) -> Optional[dict[str, Any]]:
    if as_of_ts not in panel.index:
        return None
    p = panel.loc[as_of_ts]
    ev = evaluate_row(p, screen, rs_min, min_monthly_bars)
    return {
        "symbol": symbol,
        "name": meta["name"],
        "industry": meta["industry"],
        "universes": meta["universes"],
        "close": _clean_number(p["close"]),
        "change_1d_pct": _clean_number(p.get("change_1d_pct")),
        "momentum_1m_pct": _clean_number(p.get("momentum_1m_pct")),
        "rs_3m_pct": _clean_number(p.get("rs_3m_pct")),
        "daily_rsi": _clean_number(p.get("daily_rsi")),
        "weekly_rsi": _clean_number(p.get("weekly_rsi")),
        "monthly_rsi": _clean_number(p.get("monthly_rsi")),
        "monthly_closes": int(p.get("monthly_closes", 0) or 0),
        "criteria_passed": int(ev["rsi_passed"]) + (1 if rs_min is not None and "Relative strength" not in ev["failed_criteria"] and ev["eligible"] else 0),
        "criteria_total": 3 + (1 if rs_min is not None else 0),
        "rsi_passed": int(ev["rsi_passed"]),
        "eligible": bool(ev["eligible"]),
        "matched": bool(ev["matched"]),
        "near_miss": bool(ev["near_miss"]),
        "failed_criteria": ev["failed_criteria"],
        "rs_min": rs_min,
    }


def _row_sort_key(row: dict[str, Any]) -> tuple:
    def num(key: str) -> float:
        v = row.get(key)
        return float("-inf") if v is None else float(v)

    return (
        0 if row["matched"] else 1,
        0 if row["near_miss"] else 1,
        -int(row.get("criteria_passed", 0)),
        -num("monthly_rsi"),
        -num("momentum_1m_pct"),
        row["symbol"],
    )


# --------------------------------------------------------------------------- #
# Snapshot
# --------------------------------------------------------------------------- #
def _index_summary(bench_close: pd.Series, indices: pd.DataFrame, names: Iterable[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    cal = bench_close.index
    for name in names:
        if indices is not None and not indices.empty:
            sub = indices[indices["index_name"].astype(str) == name]
        else:
            sub = pd.DataFrame()
        close = None
        prev = None
        if not sub.empty:
            s = pd.Series(
                pd.to_numeric(sub["close"], errors="coerce").to_numpy(),
                index=pd.to_datetime(sub["date"].astype(str)),
            ).dropna().sort_index()
            if not s.empty:
                close = float(s.iloc[-1])
                if len(s) > 1:
                    prev = float(s.iloc[-2])
        if close is None:
            continue
        chg = None
        if prev not in (None, 0):
            chg = round((close / prev - 1.0) * 100.0, 2)
        out[name] = {"close": round(close, 2), "change_1d_pct": chg}
    return out


def screen_snapshot(
    cfg: dict[str, Any],
    data: dict[str, Any],
    constituents: dict[str, Any],
    generated_at: Optional[str] = None,
) -> dict[str, Any]:
    """Run every screen on every universe and return the JSON-ready snapshot."""
    panels = data["panels"]
    meta = data["meta"]
    memberships = data["memberships"]
    as_of_ts: pd.Timestamp = data["as_of"]
    period = int(cfg["rsi_period"])
    min_bars = int(cfg["min_monthly_bars"])

    # Rows are evaluated once per (screen, symbol, rs threshold).
    rows_cache: dict[tuple[str, str, Optional[float]], Optional[dict[str, Any]]] = {}
    for screen in cfg["screens"]:
        sid = screen["id"]
        thresholds: set[Optional[float]] = {rs_min_for(screen, ALL_KEY)}
        for u in cfg["universes"]:
            thresholds.add(rs_min_for(screen, u["key"]))
        for sym, panel in panels.items():
            for rs_min in thresholds:
                key = (sid, sym, rs_min)
                rows_cache[key] = make_row(
                    sym, meta[sym], panel, as_of_ts, screen, rs_min, min_bars
                )

    universes_out: dict[str, Any] = {}
    universe_keys = [ALL_KEY] + [u["key"] for u in cfg["universes"]]
    for u_key in universe_keys:
        if u_key == ALL_KEY:
            symbols = list(panels.keys())
            label = ALL_LABEL
            constituent_count = len(memberships)
        else:
            symbols = sorted(s for s in panels if u_key in memberships.get(s, []))
            label = universe_label(cfg, u_key)
            constituent_count = len(data["by_universe"].get(u_key, {}))
        screens_out: dict[str, Any] = {}
        for screen in cfg["screens"]:
            sid = screen["id"]
            rs_min = rs_min_for(screen, u_key)
            rows = [rows_cache[(sid, s, rs_min)] for s in symbols if rows_cache.get((sid, s, rs_min))]
            rows.sort(key=_row_sort_key)
            matches = [r for r in rows if r["matched"]]
            near = [r for r in rows if r["near_miss"]]
            screens_out[sid] = {
                "rs_min": rs_min,
                "rules": rule_texts(cfg, screen, u_key),
                "available": len(rows),
                "matched_count": len(matches),
                "near_miss_count": len(near),
                "matched": matches,
                "near_miss": near,
                "rows": rows,
            }
        universes_out[u_key] = {
            "key": u_key,
            "label": label,
            "constituent_count": constituent_count,
            "available": len(symbols),
            "screens": screens_out,
        }

    screens_meta = []
    for screen in cfg["screens"]:
        screens_meta.append(
            {
                "id": screen["id"],
                "label": screen["label"],
                "short_label": screen["short_label"],
                "description": screen["description"],
                "monthly_min": screen["monthly_min"],
                "weekly_min": screen["weekly_min"],
                "daily_min": screen["daily_min"],
                "daily_max": screen["daily_max"],
                "rs_min": screen.get("rs_min"),
                "rs_min_overrides": screen.get("rs_min_overrides") or {},
                "rules": {
                    u_key: rule_texts(cfg, screen, u_key) for u_key in universe_keys
                },
            }
        )

    snap = {
        "as_of": as_of_ts.date().isoformat(),
        "generated_at": generated_at or datetime.now(nse.IST).isoformat(timespec="seconds"),
        "source": "NSE public archive: sec_bhavdata_full (EQ) + ind_close_all index closes",
        "benchmark": {"name": cfg["benchmark_index_name"], "index": "NIFTY 50"},
        "indices": _index_summary(
            data["benchmark_close"], data.get("indices"), cfg.get("index_names", [])
        ),
        "methodology": {
            "rsi_period": period,
            "rsi_method": "Wilder RSI; seed = simple mean of first 14 changes",
            "weekly_bars": "last trading day of each W-FRI week (current week uses latest close)",
            "monthly_bars": "last trading day of each month (current month uses latest close)",
            "min_monthly_bars": min_bars,
            "momentum_1m": f"{int(cfg['momentum_lookback_days'])}-trading-day % price change (self-computed proxy; not StockEdge MS1M)",
            "rs_3m": f"{int(cfg['rs_lookback_days'])}-trading-session return minus {cfg['benchmark_index_name']} return",
            "trading_days_only": True,
        },
        "screens": screens_meta,
        "universe_order": universe_keys,
        "universes": universes_out,
    }
    return snap


# --------------------------------------------------------------------------- #
# Flattening matches for CSV / tracker / history
# --------------------------------------------------------------------------- #
def matches_dataframe(
    cfg: dict[str, Any], snapshot: dict[str, Any], screen_id: str
) -> pd.DataFrame:
    """All symbols that matched ``screen_id`` in at least one universe, de-duplicated.

    A symbol can match in one universe and not another when a screen has an
    ``rs_min_overrides`` entry (e.g. the Momentum screen has no RS filter for
    Nifty Midcap 150). ``Matched_Universes`` records where it matched.
    """
    screen = next(s for s in snapshot["screens"] if s["id"] == screen_id)
    merged: dict[str, dict[str, Any]] = {}
    matched_in: dict[str, list[str]] = {}
    for u_key in snapshot["universe_order"]:
        u_out = snapshot["universes"][u_key]
        for row in u_out["screens"][screen_id]["matched"]:
            sym = row["symbol"]
            if sym not in merged:
                merged[sym] = dict(row)
                matched_in[sym] = []
            if u_key != ALL_KEY:
                matched_in[sym].append(u_out["label"])
    if not merged:
        return pd.DataFrame(columns=MATCH_COLUMNS)

    records = []
    for sym, row in merged.items():
        r = dict(row)
        matched_labels = matched_in.get(sym) or [ALL_LABEL]
        r["matched_universes"] = matched_labels
        r["as_of"] = snapshot["as_of"]
        r["screen_id"] = screen_id
        r["criteria_text"] = criteria_text(r, screen, cfg, row.get("rs_min"))
        records.append(r)
    df = pd.DataFrame(records)
    df["_monthly"] = pd.to_numeric(df["monthly_rsi"], errors="coerce")
    df["_univ"] = df["matched_universes"].apply(lambda x: "; ".join(x))
    df = df.sort_values(["_univ", "_monthly", "symbol"], ascending=[True, False, True])
    return df.drop(columns=["_monthly", "_univ"]).reset_index(drop=True)


MATCH_COLUMNS = [
    "Symbol",
    "Name",
    "Industry",
    "Close",
    "Date",
    "Daily_RSI",
    "Weekly_RSI",
    "Monthly_RSI",
    "Monthly_Closes",
    "Momentum_1M_Pct",
    "RS_3M_Pct",
    "Matched_Universes",
    "Criteria",
    "Screen",
]

TRACKER_COLUMNS = [
    "Matched Date",
    "Screen",
    "Symbol",
    "Stock Name",
    "Industry",
    "Close",
    "Daily RSI (14)",
    "Weekly RSI (14)",
    "Monthly RSI (14)",
    "1M Momentum %",
    "3M RS %",
    "Monthly Closes",
    "Criteria Matched",
    "Matched In",
    "Source",
]


def criteria_text(
    row: dict[str, Any],
    screen_meta: dict[str, Any],
    cfg: dict[str, Any],
    rs_min: Optional[float],
) -> str:
    """Build the human-readable criteria string stored with matches."""
    parts = []
    if row.get("monthly_rsi") is not None:
        parts.append(f"Monthly {float(row['monthly_rsi']):.2f} > {float(screen_meta['monthly_min']):g}")
    if row.get("weekly_rsi") is not None:
        parts.append(f"Weekly {float(row['weekly_rsi']):.2f} > {float(screen_meta['weekly_min']):g}")
    if row.get("daily_rsi") is not None:
        parts.append(
            f"Daily {float(row['daily_rsi']):.2f} in {float(screen_meta['daily_min']):g}-{float(screen_meta['daily_max']):g}"
        )
    if row.get("monthly_closes") is not None:
        parts.append(
            f"Monthly closes {int(row['monthly_closes'])} >= {int(cfg['min_monthly_bars'])}"
        )
    if rs_min is not None and row.get("rs_3m_pct") is not None:
        parts.append(f"3M RS {float(row['rs_3m_pct']):+.2f}% > {float(rs_min):g}%")
    return "; ".join(parts)


def export_matches_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Rename a flattened matches frame to the tidy CSV export layout."""
    if df.empty:
        return pd.DataFrame(columns=MATCH_COLUMNS)
    out = pd.DataFrame(
        {
            "Symbol": df["symbol"],
            "Name": df["name"],
            "Industry": df["industry"],
            "Close": df["close"],
            "Date": df["as_of"],
            "Daily_RSI": df["daily_rsi"],
            "Weekly_RSI": df["weekly_rsi"],
            "Monthly_RSI": df["monthly_rsi"],
            "Monthly_Closes": df["monthly_closes"],
            "Momentum_1M_Pct": df["momentum_1m_pct"],
            "RS_3M_Pct": df["rs_3m_pct"],
            "Matched_Universes": df["matched_universes"].apply(lambda x: "; ".join(x)),
            "Criteria": df["criteria_text"],
            "Screen": df["screen_id"],
        }
    )
    return out[MATCH_COLUMNS]


def matches_for_history(df: pd.DataFrame, max_rows: int = 200) -> list[dict[str, Any]]:
    """Compact match records for the dated JSON history file."""
    if df.empty:
        return []
    out = []
    for _, r in df.head(max_rows).iterrows():
        out.append(
            {
                "symbol": r["symbol"],
                "name": r["name"],
                "industry": r["industry"],
                "close": r["close"],
                "daily_rsi": r["daily_rsi"],
                "weekly_rsi": r["weekly_rsi"],
                "monthly_rsi": r["monthly_rsi"],
                "monthly_closes": int(r["monthly_closes"]),
                "momentum_1m_pct": r["momentum_1m_pct"],
                "rs_3m_pct": r["rs_3m_pct"],
                "matched_universes": r["matched_universes"],
                "criteria": r["criteria_text"],
            }
        )
    return out
