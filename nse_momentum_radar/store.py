"""Local market-data cache (prices + index closes + constituents).

The cache lives in ``data/cache/`` (gitignored) and is refreshed from NSE's
public archive on every run. Only real trading days end up in the cache:
dates whose bhavcopy file returns 404 (weekends / holidays / not published yet)
are skipped and never filled in.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd

from . import nse
from .config import ALL_KEY

PRICE_COLUMNS = ["date", "symbol", "open", "high", "low", "close"]
INDEX_COLUMNS = ["date", "index_name", "close"]


def _empty(columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=columns)


def cache_dir_for(base: str | Path) -> Path:
    return Path(base) / "cache"


def load_prices(cache_dir: str | Path) -> pd.DataFrame:
    path = Path(cache_dir) / "prices.csv.gz"
    if not path.exists():
        return _empty(PRICE_COLUMNS)
    df = pd.read_csv(path, dtype={"date": str, "symbol": str})
    return df


def load_indices(cache_dir: str | Path) -> pd.DataFrame:
    path = Path(cache_dir) / "indices.csv.gz"
    if not path.exists():
        return _empty(INDEX_COLUMNS)
    df = pd.read_csv(path, dtype={"date": str, "index_name": str})
    return df


def load_constituents_file(cache_dir: str | Path) -> dict[str, Any]:
    path = Path(cache_dir) / "constituents.json"
    if not path.exists():
        return {"universes": {}}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"universes": {}}


def _atomic_csv_gz(df: pd.DataFrame, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    df.to_csv(tmp, index=False, compression="gzip")
    os.replace(tmp, path)


def _atomic_json(obj: Any, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _weekdays(start: date, end: date) -> list[date]:
    if start > end:
        return []
    days = pd.date_range(start, end, freq="B")  # Mon-Fri; NSE holidays are 404s
    return [d.date() for d in days]


def _fetch_one(
    day: date, index_names: list[str]
) -> tuple[date, Optional[pd.DataFrame], Optional[pd.DataFrame], Optional[str], Optional[str]]:
    price_bytes = None
    index_bytes = None
    price_err: Optional[str] = None
    index_err: Optional[str] = None
    try:
        price_bytes = nse.fetch_bytes(nse.bhavcopy_url(day))
    except Exception as exc:  # network / archive error -> retry next run
        price_err = str(exc)
    try:
        index_bytes = nse.fetch_bytes(nse.index_close_url(day))
    except Exception as exc:
        index_err = str(exc)

    prices_df = None
    indices_df = None
    if price_bytes is not None:
        try:
            prices_df = nse.parse_bhavcopy(price_bytes, day)
        except Exception as exc:
            price_err = f"parse error: {exc}"
    if index_bytes is not None:
        try:
            indices_df = nse.parse_index_close(index_bytes, day, index_names)
        except Exception as exc:
            index_err = f"parse error: {exc}"
    return day, prices_df, indices_df, price_err, index_err


def update_market_cache(
    cache_dir: str | Path,
    cfg: dict[str, Any],
    today: Optional[date] = None,
    offline: bool = False,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Bring the local price/index cache up to date. Returns summary + frames."""
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    today = today or nse.today_ist()
    years = int(cfg.get("history_years", 5))
    window_start = today - timedelta(days=int(years * 365.25) + 14)

    prices = load_prices(cdir)
    indices = load_indices(cdir)
    existing_max: Optional[date] = None
    if not prices.empty:
        prices["date"] = prices["date"].astype(str)
        existing_max = date.fromisoformat(prices["date"].max())

    bootstrap = existing_max is None or existing_max < window_start
    start = window_start if bootstrap else existing_max + timedelta(days=1)

    new_prices: list[pd.DataFrame] = []
    new_indices: list[pd.DataFrame] = []
    errors: list[str] = []
    index_gaps: list[str] = []
    fetched_days = 0

    if not offline and start <= today:
        days = _weekdays(start, today)
        workers = max(1, int(cfg.get("download_workers", 8)))
        index_names = list(cfg.get("index_names", [cfg["benchmark_index_name"]]))
        log(
            f"[cache] {'bootstrap' if bootstrap else 'update'}: "
            f"{len(days)} weekday(s) from {start} to {today} ({workers} workers)"
        )
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_fetch_one, d, index_names) for d in days]
            for fut in as_completed(futures):
                day, p_df, i_df, p_err, i_err = fut.result()
                done += 1
                if p_df is not None and not p_df.empty:
                    new_prices.append(p_df)
                    fetched_days += 1
                if i_df is not None and not i_df.empty:
                    new_indices.append(i_df)
                if p_err:
                    errors.append(f"{day}: bhavcopy: {p_err}")
                if i_err:
                    errors.append(f"{day}: index close: {i_err}")
                if p_err is None and i_err is None and i_df is None:
                    # Only a real trading session (one with bhavcopy rows) missing
                    # its index file is worth a warning. Holidays return no rows
                    # from parse_bhavcopy, so they are silently skipped.
                    if p_df is not None and not p_df.empty:
                        index_gaps.append(str(day))
                if done % 100 == 0 or done == len(days):
                    log(f"[cache] processed {done}/{len(days)} weekday(s)")
    elif offline and bootstrap:
        raise RuntimeError(
            "Price cache is empty or stale and --offline was requested. "
            "Run without --offline once to download NSE history."
        )

    price_frames = ([prices] if not prices.empty else []) + new_prices
    prices = pd.concat(price_frames, ignore_index=True) if price_frames else _empty(PRICE_COLUMNS)
    prices = prices[PRICE_COLUMNS].copy()
    prices["date"] = prices["date"].astype(str)
    prices = prices[prices["date"] >= window_start.isoformat()]
    prices = (
        prices.drop_duplicates(["date", "symbol"], keep="last")
        .sort_values(["date", "symbol"])
        .reset_index(drop=True)
    )

    index_frames = ([indices] if not indices.empty else []) + new_indices
    indices = pd.concat(index_frames, ignore_index=True) if index_frames else _empty(INDEX_COLUMNS)
    indices = indices[INDEX_COLUMNS].copy()
    indices["date"] = indices["date"].astype(str)
    indices = indices[indices["date"] >= window_start.isoformat()]
    indices = (
        indices.drop_duplicates(["date", "index_name"], keep="last")
        .sort_values(["date", "index_name"])
        .reset_index(drop=True)
    )

    if prices.empty:
        raise RuntimeError("No price data available - check network access to NSE archives.")

    _atomic_csv_gz(prices, cdir / "prices.csv.gz")
    _atomic_csv_gz(indices, cdir / "indices.csv.gz")

    for msg in errors[:10]:
        log(f"[cache] WARNING {msg}")
    if len(errors) > 10:
        log(f"[cache] WARNING ... and {len(errors) - 10} more download error(s)")
    if index_gaps:
        log(
            f"[cache] WARNING index close file missing for {len(index_gaps)} trading day(s) "
            f"(first: {index_gaps[0]}, last: {index_gaps[-1]})"
        )

    trading_days = sorted(prices["date"].unique().tolist())
    as_of = trading_days[-1]
    previous = trading_days[-2] if len(trading_days) > 1 else None
    log(
        f"[cache] {len(trading_days)} trading days ({trading_days[0]} .. {as_of}); "
        f"as_of={as_of}; added {fetched_days} new trading day(s)"
    )
    return {
        "prices": prices,
        "indices": indices,
        "as_of": as_of,
        "previous_trading_day": previous,
        "trading_days": trading_days,
        "added_days": fetched_days,
        "errors": errors,
        "bootstrap": bootstrap,
    }


def update_constituents(
    cache_dir: str | Path,
    cfg: dict[str, Any],
    today: Optional[date] = None,
    offline: bool = False,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Refresh index constituent lists. Keeps cached copy if a download fails."""
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    today = today or nse.today_ist()
    path = cdir / "constituents.json"
    existing = load_constituents_file(cdir)
    universes: dict[str, Any] = dict(existing.get("universes", {}))
    failures: list[str] = []
    refreshed = 0

    for u in cfg["universes"]:
        key = u["key"]
        got = None
        if not offline:
            try:
                content = nse.fetch_bytes(nse.constituent_url(u["file"]))
                if content is not None:
                    got = nse.parse_constituents(content)
            except Exception as exc:
                failures.append(f"{key}: {exc}")
        if got:
            universes[key] = {
                "label": u["label"],
                "file": u["file"],
                "updated": today.isoformat(),
                "constituents": got,
            }
            refreshed += 1
        elif key not in universes:
            failures.append(f"{key}: no cached copy available")
        else:
            log(f"[constituents] WARNING {key}: refresh failed, using cached copy")

    if not universes:
        raise RuntimeError(
            "No index constituents available. " + "; ".join(failures[:3])
        )
    _atomic_json(
        {"updated": today.isoformat(), "universes": universes}, path
    )
    total = len({c["symbol"] for u in universes.values() for c in u["constituents"]})
    log(f"[constituents] {len(universes)} universes refreshed ({refreshed} updated), {total} unique symbols")
    return universes
