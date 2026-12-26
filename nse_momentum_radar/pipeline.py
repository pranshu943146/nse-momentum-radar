"""End-to-end daily pipeline: refresh cache -> screen -> tracker -> backtest -> dashboard."""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from . import nse
from .backtest import run_backtest
from .config import REPO_ROOT, load_config, screen_by_id
from .notify import notify
from .report import write_outputs
from .screener import (
    compute_panels,
    matches_dataframe,
    screen_snapshot,
)
from .store import update_constituents, update_market_cache
from .tracker import (
    generate_tracker_rows,
    load_tracker_csv,
    merge_tracker,
    write_tracker_xlsx,
)


def default_log(message: str) -> None:
    print(message, flush=True)


def run_pipeline(
    config_path: Optional[str | Path] = None,
    offline: bool = False,
    as_of: Optional[str] = None,
    data_dir: Optional[str | Path] = None,
    docs_dir: Optional[str | Path] = None,
    cache_dir: Optional[str | Path] = None,
    do_backtest: bool = True,
    do_notify: bool = True,
    force: bool = False,
    log=default_log,
) -> dict[str, Any]:
    started = time.time()
    cfg = load_config(config_path)
    data_root = Path(data_dir) if data_dir else REPO_ROOT / "data"
    docs_root = Path(docs_dir) if docs_dir else REPO_ROOT / "docs"
    cache_root = Path(cache_dir) if cache_dir else data_root / "cache"
    cache_root.mkdir(parents=True, exist_ok=True)

    log(f"[run] NSE Momentum Radar | offline={offline} | as_of={as_of or 'latest available'}")
    constituents = update_constituents(cache_root, cfg, offline=offline, log=log)
    market = update_market_cache(cache_root, cfg, offline=offline, log=log)

    effective_as_of = as_of or market["as_of"]

    # Weekend / exchange-holiday / bhavcopy-not-yet-published guard: when the
    # refresh found no new real trading session, and the dashboard already
    # reflects the latest real session, leave every output untouched so the
    # workflow produces no commit and no dated row is ever created for a
    # non-trading day.
    if (
        not offline
        and as_of is None
        and not force
        and int(market.get("added_days") or 0) == 0
        and not market.get("errors")
    ):
        latest_path = docs_root / "data" / "latest.json"
        try:
            existing_latest = json.loads(latest_path.read_text(encoding="utf-8"))
        except Exception:
            existing_latest = None
        if existing_latest and existing_latest.get("as_of") == effective_as_of:
            log(
                f"[run] no new NSE trading session (latest real session {effective_as_of}); "
                "weekend, exchange holiday, or bhavcopy not published yet — skipping rewrite."
            )
            return {
                "as_of": effective_as_of,
                "skipped": True,
                "reason": "no_new_trading_session",
                "elapsed_seconds": round(time.time() - started, 1),
            }

    log(f"[run] building indicator panels for {effective_as_of} ...")
    data = compute_panels(
        cfg,
        market["prices"],
        market["indices"],
        constituents,
        as_of=effective_as_of,
    )
    log(
        f"[run] panels built: {len(data['panels'])} symbols across "
        f"{len(data['calendar'])} trading days"
    )

    generated_at = datetime.now(nse.IST).isoformat(timespec="seconds")
    snapshot = screen_snapshot(cfg, data, constituents, generated_at=generated_at)
    gfs_df = matches_dataframe(cfg, snapshot, "gfs")
    try:
        screen_by_id(cfg, "momentum")
        momentum_df = matches_dataframe(cfg, snapshot, "momentum")
    except KeyError:
        momentum_df = matches_dataframe(cfg, snapshot, cfg["screens"][0]["id"])

    for u_key in snapshot["universe_order"]:
        u_out = snapshot["universes"][u_key]
        parts = []
        for screen in cfg["screens"]:
            s_out = u_out["screens"][screen["id"]]
            parts.append(f"{screen['short_label']} {s_out['matched_count']}")
        of_part = "" if u_key == "ALL" else f" of {u_out['constituent_count']} constituents"
        log(
            f"[screen] {u_out['label']}: {u_out['available']} scanned{of_part} | "
            + " | ".join(parts)
        )

    tracker_csv = data_root / "tracker" / "gfs_tracker.csv"
    tracker_xlsx = data_root / "tracker" / "gfs_tracker.xlsx"
    generated_tracker = generate_tracker_rows(cfg, data, generated_at=generated_at)
    existing_tracker = load_tracker_csv(tracker_csv)
    tracker_df = merge_tracker(existing_tracker, generated_tracker, snapshot["as_of"])
    write_tracker_xlsx(tracker_df, tracker_xlsx)
    log(
        f"[tracker] {len(tracker_df)} cumulative row(s); "
        f"generated {len(generated_tracker)} from tracker_start_date"
    )

    backtest: Optional[dict[str, Any]] = None
    if do_backtest:
        log("[backtest] running configured screen backtest ...")
        backtest = run_backtest(cfg, data)
        if backtest.get("available"):
            m = backtest["metrics"]
            bm = backtest["benchmark_metrics"]
            ts = backtest["trade_stats"]
            log(
                f"[backtest] {m.get('start_date')} .. {m.get('end_date')} | "
                f"strategy {m.get('total_return_pct')}% (CAGR {m.get('cagr_pct')}%, maxDD {m.get('max_drawdown_pct')}%) "
                f"vs benchmark {bm.get('total_return_pct')}% | trades {ts.get('closed_trades')} "
                f"win rate {ts.get('win_rate_pct')}%"
            )
        else:
            log(f"[backtest] skipped: {backtest.get('reason')}")

    outputs = write_outputs(
        cfg,
        snapshot,
        gfs_df,
        momentum_df,
        tracker_df,
        backtest,
        tracker_csv,
        tracker_xlsx,
        docs_root,
        log=log,
    )

    if do_notify:
        notify(cfg, snapshot, gfs_df, log=log)

    elapsed = round(time.time() - started, 1)
    log(f"[run] done in {elapsed}s | as_of={snapshot['as_of']} | dashboard data in {docs_root / 'data'}")
    return {
        "as_of": snapshot["as_of"],
        "generated_at": generated_at,
        "skipped": False,
        "snapshot": snapshot,
        "gfs_matches": gfs_df,
        "momentum_matches": momentum_df,
        "tracker": tracker_df,
        "backtest": backtest,
        "outputs": outputs,
        "elapsed_seconds": elapsed,
    }
