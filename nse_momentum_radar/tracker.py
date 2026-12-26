"""Cumulative GFS matched-stocks tracker (CSV + Excel + JSON).

Mirrors the bundle's ``GFS_Matched_Stocks.xlsx`` idea: one row per
(date, screen, symbol) match. Historical rows are reconstructed from real
NSE bhavcopy closes for dates on/after ``tracker_start_date``; rows already in
the committed tracker are preserved. No value is ever invented or backfilled
onto a holiday because only dates present in the trading calendar are used.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from .config import ALL_KEY, rs_min_for, screen_by_id, universe_label
from .screener import TRACKER_COLUMNS, criteria_text, signal_mask


def _clean(value: Any, digits: int = 2) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return round(v, digits)


def _empty_tracker() -> pd.DataFrame:
    return pd.DataFrame(columns=TRACKER_COLUMNS)


def generate_tracker_rows(
    cfg: dict[str, Any], data: dict[str, Any], generated_at: Optional[str] = None
) -> pd.DataFrame:
    """Reconstruct tracker rows for every trading day since tracker_start_date."""
    screen = screen_by_id(cfg, cfg.get("tracker_screen", "gfs"))
    rs_min = rs_min_for(screen, ALL_KEY)
    min_bars = int(cfg["min_monthly_bars"])
    as_of_ts: pd.Timestamp = data["as_of"]
    as_of = as_of_ts.date().isoformat()
    start = cfg.get("tracker_start_date") or as_of
    calendar = data["calendar"]
    dates = [d for d in calendar if d >= pd.Timestamp(start) and d <= as_of_ts]
    if not dates:
        return _empty_tracker()

    records: list[dict[str, Any]] = []
    for sym, panel in data["panels"].items():
        meta = data["meta"][sym]
        mask = signal_mask(panel, screen, rs_min, min_bars)
        mask = mask[mask.index.isin(dates)]
        matched_dates = mask[mask].index
        if len(matched_dates) == 0:
            continue
        raw_panel = panel.loc[matched_dates]
        matched_in = "; ".join(universe_label(cfg, k) for k in meta.get("universes", []))
        for ts, row in raw_panel.iterrows():
            d_iso = ts.date().isoformat()
            r = {
                "monthly_rsi": float(row["monthly_rsi"]),
                "weekly_rsi": float(row["weekly_rsi"]),
                "daily_rsi": float(row["daily_rsi"]),
                "monthly_closes": int(row["monthly_closes"]),
                "rs_3m_pct": float(row["rs_3m_pct"]) if pd.notna(row["rs_3m_pct"]) else None,
            }
            crit = criteria_text(r, screen, cfg, rs_min)
            source = (
                "NSE public bhavcopy daily closes (daily run)"
                if d_iso == as_of
                else "NSE public bhavcopy daily closes (reconstructed from historical closes)"
            )
            records.append(
                {
                    "Matched Date": d_iso,
                    "Screen": screen["id"],
                    "Symbol": sym,
                    "Stock Name": meta["name"],
                    "Industry": meta["industry"],
                    "Close": _clean(row["close"]),
                    "Daily RSI (14)": _clean(row["daily_rsi"]),
                    "Weekly RSI (14)": _clean(row["weekly_rsi"]),
                    "Monthly RSI (14)": _clean(row["monthly_rsi"]),
                    "1M Momentum %": _clean(row.get("momentum_1m_pct")),
                    "3M RS %": _clean(row.get("rs_3m_pct")),
                    "Monthly Closes": int(row["monthly_closes"]),
                    "Criteria Matched": crit,
                    "Matched In": matched_in,
                    "Source": source,
                }
            )
    if not records:
        return _empty_tracker()
    df = pd.DataFrame(records)
    return _sort_tracker(df)


def _sort_tracker(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return _empty_tracker()
    out = df.copy()
    out["_date"] = pd.to_datetime(out["Matched Date"].astype(str), errors="coerce")
    out["_monthly"] = pd.to_numeric(out["Monthly RSI (14)"], errors="coerce")
    out = out.sort_values(["Screen", "_date", "_monthly", "Symbol"], ascending=[True, True, False, True])
    return out.drop(columns=["_date", "_monthly"]).reset_index(drop=True)[TRACKER_COLUMNS]


def merge_tracker(existing: pd.DataFrame, generated: pd.DataFrame, as_of: str) -> pd.DataFrame:
    """Keep recorded history before ``as_of`` and freshly generated rows for ``as_of``."""
    frames = []
    if existing is not None and not existing.empty:
        old = existing.copy()
        old["Matched Date"] = old["Matched Date"].astype(str)
        old = old[old["Matched Date"] < as_of]
        frames.append(old)
    if generated is not None and not generated.empty:
        frames.append(generated.copy())
    if not frames:
        return _empty_tracker()
    combined = pd.concat(frames, ignore_index=True, sort=False)
    for col in TRACKER_COLUMNS:
        if col not in combined.columns:
            combined[col] = ""
    combined = combined[TRACKER_COLUMNS]
    combined = combined.drop_duplicates(["Matched Date", "Screen", "Symbol"], keep="last")
    return _sort_tracker(combined)


def load_tracker_csv(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return _empty_tracker()
    try:
        df = pd.read_csv(p, dtype={"Matched Date": str, "Symbol": str, "Screen": str})
    except Exception:
        return _empty_tracker()
    for col in TRACKER_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    return df[TRACKER_COLUMNS]


def write_tracker_xlsx(df: pd.DataFrame, path: str | Path) -> None:
    """Write the cumulative tracker workbook with basic formatting."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Matched Stocks"
    ws.append(TRACKER_COLUMNS)
    header_fill = PatternFill("solid", fgColor="0F766E")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center")
    for rec in df.itertuples(index=False):
        ws.append([None if (isinstance(v, float) and math.isnan(v)) else v for v in rec])
    widths = {
        "Matched Date": 13,
        "Screen": 9,
        "Symbol": 13,
        "Stock Name": 34,
        "Industry": 24,
        "Close": 11,
        "Daily RSI (14)": 12,
        "Weekly RSI (14)": 13,
        "Monthly RSI (14)": 14,
        "1M Momentum %": 13,
        "3M RS %": 10,
        "Monthly Closes": 13,
        "Criteria Matched": 78,
        "Matched In": 28,
        "Source": 58,
    }
    for idx, col in enumerate(TRACKER_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = widths.get(col, 14)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=6):
        for cell in row:
            cell.number_format = "0.00"
    for row in ws.iter_rows(min_row=2, min_col=10, max_col=11):
        for cell in row:
            cell.number_format = "0.00"

    info = wb.create_sheet("Read Me")
    notes = [
        ["NSE Momentum Radar - GFS Matched Stocks Tracker"],
        [],
        ["Column", "Meaning"],
        ["Matched Date", "NSE trading day (bhavcopy date) on which all GFS rules passed at the close."],
        ["Screen", "Screen id from config/screens.json (gfs by default)."],
        ["Symbol / Stock Name / Industry", "NSE symbol and the name/industry from the NSE index constituent file."],
        ["Close", "NSE bhavcopy close price (EQ series) in INR on the matched date."],
        ["Daily RSI (14)", "Wilder RSI(14) on daily closes."],
        ["Weekly RSI (14)", "Wilder RSI(14) on weekly closes (last trading day of each W-FRI week; latest close for the forming week)."],
        ["Monthly RSI (14)", "Wilder RSI(14) on monthly closes (last trading day of each month; latest close for the forming month)."],
        ["1M Momentum %", "Self-computed proxy: % price change over the last 21 trading days. Not StockEdge MS1M."],
        ["3M RS %", "63-trading-session stock return minus Nifty 50 return, in percentage points."],
        ["Monthly Closes", "Number of monthly closes available (minimum 15)."],
        ["Criteria Matched", "Human-readable list of rules passed with the actual values."],
        ["Matched In", "Index universes in which the symbol is a current constituent."],
        ["Source", "NSE public archive bhavcopy closes only; daily runs are appended and earlier dates are reconstructed from real historical closes."],
        [],
        ["Notes"],
        ["No holiday or weekend rows are ever created; only dates with an actual NSE bhavcopy file are used."],
        ["Rows dated before the first daily run are reconstructed from historical NSE closes using current index constituents."],
        ["Educational and informational only. Not investment advice."],
    ]
    for line in notes:
        info.append(line)
    info.column_dimensions["A"].width = 24
    info.column_dimensions["B"].width = 112
    for cell in info[1]:
        cell.font = Font(bold=True, size=14, color="0F766E")
    for cell in info[3]:
        cell.font = Font(bold=True)
    wb.save(p)


def tracker_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Tidy list of tracker rows for the dashboard JSON."""
    if df.empty:
        return []
    out: list[dict[str, Any]] = []
    for rec in df.to_dict("records"):
        out.append(
            {
                "date": str(rec["Matched Date"]),
                "screen": str(rec["Screen"]),
                "symbol": str(rec["Symbol"]),
                "name": str(rec["Stock Name"]),
                "industry": str(rec["Industry"]),
                "close": _clean(rec["Close"]),
                "daily_rsi": _clean(rec["Daily RSI (14)"]),
                "weekly_rsi": _clean(rec["Weekly RSI (14)"]),
                "monthly_rsi": _clean(rec["Monthly RSI (14)"]),
                "momentum_1m_pct": _clean(rec["1M Momentum %"]),
                "rs_3m_pct": _clean(rec["3M RS %"]),
                "monthly_closes": int(float(rec["Monthly Closes"])) if str(rec["Monthly Closes"]) not in ("", "nan") else 0,
                "criteria": str(rec["Criteria Matched"]),
                "matched_in": str(rec["Matched In"]),
                "source": str(rec["Source"]),
            }
        )
    return out
