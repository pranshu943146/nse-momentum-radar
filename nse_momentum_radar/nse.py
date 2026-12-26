"""NSE public archive download + parsing helpers.

All market data in this project comes from NSE's public archive files:

* Daily security-wise bhavcopy:
  https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_DDMMYYYY.csv
* Daily index close file:
  https://nsearchives.nseindia.com/content/indices/ind_close_all_DDMMYYYY.csv
* Index constituent lists:
  https://nsearchives.nseindia.com/content/indices/<file>.csv

A 404 from the archive means "no file for that date" (weekend / trading
holiday / not published yet) and is never treated as an error or filled in.
"""

from __future__ import annotations

import io
import random
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

import pandas as pd
import requests

IST = timezone(timedelta(hours=5, minutes=30))

ARCHIVE_BASE = "https://nsearchives.nseindia.com"
BHAVCOPY_URL = ARCHIVE_BASE + "/products/content/sec_bhavdata_full_{ddmmyyyy}.csv"
INDEX_CLOSE_URL = ARCHIVE_BASE + "/content/indices/ind_close_all_{ddmmyyyy}.csv"
CONSTITUENT_URL = ARCHIVE_BASE + "/content/indices/{filename}"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}

_local = threading.local()


class NseDownloadError(RuntimeError):
    """Raised when an NSE archive URL keeps failing with a non-404 error."""


def today_ist() -> date:
    return datetime.now(IST).date()


def _session() -> requests.Session:
    sess = getattr(_local, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(HEADERS)
        _local.session = sess
    return sess


def fetch_bytes(
    url: str, timeout: int = 30, retries: int = 4, base_sleep: float = 1.0
) -> Optional[bytes]:
    """GET a URL. Returns bytes on 200, None on 404, raises on persistent errors."""
    last_error: Optional[BaseException] = None
    for attempt in range(max(1, retries)):
        try:
            resp = _session().get(url, timeout=timeout)
            if resp.status_code == 200:
                return resp.content
            if resp.status_code == 404:
                return None
            last_error = NseDownloadError(f"HTTP {resp.status_code} for {url}")
        except requests.RequestException as exc:  # network hiccup
            last_error = exc
        if attempt < retries - 1:
            time.sleep(base_sleep * (2**attempt) + random.random() * 0.25)
    raise NseDownloadError(str(last_error))


def bhavcopy_url(day: date) -> str:
    return BHAVCOPY_URL.format(ddmmyyyy=day.strftime("%d%m%Y"))


def index_close_url(day: date) -> str:
    return INDEX_CLOSE_URL.format(ddmmyyyy=day.strftime("%d%m%Y"))


def constituent_url(filename: str) -> str:
    return CONSTITUENT_URL.format(filename=filename)


def parse_bhavcopy(content: bytes, trade_date: date) -> pd.DataFrame:
    """Parse a full bhavcopy CSV into date/symbol/open/high/low/close EQ rows."""
    cols = ["date", "symbol", "open", "high", "low", "close"]
    try:
        df = pd.read_csv(io.BytesIO(content), skipinitialspace=True, low_memory=False)
    except Exception:
        return pd.DataFrame(columns=cols)
    if df.empty:
        return pd.DataFrame(columns=cols)
    df.columns = [str(c).strip().upper() for c in df.columns]
    # NSE's archive can return the previous session's bhavcopy file for a
    # holiday/weekend URL. The DATE1 column is the authoritative session date:
    # rows whose session date differs from the requested date are discarded, so
    # a holiday can never be stamped as a trading day.
    needed = ["SYMBOL", "SERIES", "DATE1", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE"]
    if not all(c in df.columns for c in needed):
        raise ValueError("unexpected bhavcopy layout")
    session_date = pd.to_datetime(df["DATE1"].astype(str).str.strip(), format="%d-%b-%Y", errors="coerce").dt.date
    df = df[(df["SERIES"].astype(str).str.strip() == "EQ") & (session_date == trade_date)].copy()
    if df.empty:
        return pd.DataFrame(columns=cols)
    out = pd.DataFrame(
        {
            "date": trade_date.isoformat(),
            "symbol": df["SYMBOL"].astype(str).str.strip().str.upper(),
            "open": pd.to_numeric(df["OPEN_PRICE"], errors="coerce"),
            "high": pd.to_numeric(df["HIGH_PRICE"], errors="coerce"),
            "low": pd.to_numeric(df["LOW_PRICE"], errors="coerce"),
            "close": pd.to_numeric(df["CLOSE_PRICE"], errors="coerce"),
        }
    )
    out = out.dropna(subset=["open", "high", "low", "close"])
    out = out[(out["open"] > 0) & (out["low"] > 0) & (out["close"] > 0)]
    out = out.drop_duplicates("symbol", keep="last")
    return out.reset_index(drop=True)


def parse_index_close(
    content: bytes, trade_date: date, index_names: Iterable[str]
) -> pd.DataFrame:
    """Parse ind_close_all CSV, keeping only the requested index names."""
    cols = ["date", "index_name", "close"]
    wanted = {str(n).strip().lower(): str(n).strip() for n in index_names}
    df = pd.read_csv(io.BytesIO(content), skipinitialspace=True, encoding="utf-8-sig")
    if df.empty:
        return pd.DataFrame(columns=cols)
    df.columns = [str(c).strip() for c in df.columns]
    if "Index Name" not in df.columns or "Closing Index Value" not in df.columns or "Index Date" not in df.columns:
        raise ValueError("unexpected index close layout")
    # Same archive quirk as bhavcopy: verify the file's own Index Date, not the URL date.
    row_date = pd.to_datetime(df["Index Date"].astype(str).str.strip(), format="%d-%m-%Y", errors="coerce").dt.date
    name_key = df["Index Name"].astype(str).str.strip().str.lower()
    mask = name_key.isin(wanted.keys()) & (row_date == trade_date)
    sub = df[mask].copy()
    if sub.empty:
        return pd.DataFrame(columns=cols)
    out = pd.DataFrame(
        {
            "date": trade_date.isoformat(),
            "index_name": name_key[mask].map(wanted).to_numpy(),
            "close": pd.to_numeric(sub["Closing Index Value"], errors="coerce").to_numpy(),
        }
    )
    out = out.dropna(subset=["close"])
    out = out.drop_duplicates("index_name", keep="last")
    return out.reset_index(drop=True)


def parse_constituents(content: bytes) -> list[dict]:
    """Parse an NSE index constituent CSV into symbol/name/industry/isin dicts."""
    df = pd.read_csv(io.BytesIO(content), skipinitialspace=True, encoding="utf-8-sig")
    df.columns = [str(c).strip() for c in df.columns]
    if "Symbol" not in df.columns:
        raise ValueError("unexpected constituent layout")
    rows: list[dict] = []
    seen: set[str] = set()
    for rec in df.to_dict("records"):
        sym = str(rec.get("Symbol", "") or "").strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        rows.append(
            {
                "symbol": sym,
                "name": str(rec.get("Company Name", "") or "").strip() or sym,
                "industry": str(rec.get("Industry", "") or "").strip(),
                "isin": str(rec.get("ISIN Code", "") or "").strip(),
            }
        )
    return rows
