"""Write dashboard JSON, dated CSV history, tracker workbooks and downloads."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from .screener import export_matches_frame, matches_for_history
from .tracker import tracker_records


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_json(path: str | Path, obj: Any, pretty: bool = False) -> None:
    p = Path(path)
    if pretty:
        text = json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)
    else:
        text = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    _atomic_write_text(p, text + "\n")


def write_csv(path: str | Path, df: pd.DataFrame) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    df.to_csv(tmp, index=False)
    os.replace(tmp, p)


def slim_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Drop duplicated ``matched`` lists; dashboard filters ``rows`` by flag."""
    out = dict(snapshot)
    universes: dict[str, Any] = {}
    for u_key, u_out in snapshot["universes"].items():
        screens: dict[str, Any] = {}
        for sid, s_out in u_out["screens"].items():
            screens[sid] = {
                "rs_min": s_out.get("rs_min"),
                "rules": s_out.get("rules", []),
                "available": s_out.get("available", 0),
                "matched_count": s_out.get("matched_count", 0),
                "near_miss_count": s_out.get("near_miss_count", 0),
                "rows": s_out.get("rows", []),
            }
        universes[u_key] = {
            "key": u_out["key"],
            "label": u_out["label"],
            "constituent_count": u_out.get("constituent_count", 0),
            "available": u_out.get("available", 0),
            "screens": screens,
        }
    out["universes"] = universes
    return out


def build_history_index(history_dir: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not history_dir.exists():
        return entries
    for path in sorted(history_dir.glob("????-??-??.json")):
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        d = str(obj.get("date") or path.stem)
        gfs = obj.get("gfs_matches", []) or []
        mom = obj.get("momentum_matches", []) or []
        entry: dict[str, Any] = {
            "date": d,
            "generated_at": obj.get("generated_at"),
            "gfs_count": len(gfs),
            "momentum_count": len(mom),
            "gfs_symbols": [m.get("symbol") for m in gfs[:12]],
            "momentum_symbols": [m.get("symbol") for m in mom[:12]],
            "files": {
                "json": f"history/{d}.json",
                "gfs_csv": f"history/gfs_matches_{d}.csv",
                "momentum_csv": f"history/momentum_matches_{d}.csv",
            },
        }
        entries.append(entry)
    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries


def write_outputs(
    cfg: dict[str, Any],
    snapshot: dict[str, Any],
    gfs_df: pd.DataFrame,
    momentum_df: pd.DataFrame,
    tracker_df: pd.DataFrame,
    backtest: Optional[dict[str, Any]],
    tracker_csv_path: str | Path,
    tracker_xlsx_path: str | Path,
    docs_dir: str | Path,
    log=print,
) -> dict[str, Any]:
    """Persist everything the static dashboard and users need."""
    docs = Path(docs_dir)
    data_dir = docs / "data"
    downloads = data_dir / "downloads"
    history_dir = data_dir / "history"
    downloads.mkdir(parents=True, exist_ok=True)
    history_dir.mkdir(parents=True, exist_ok=True)

    as_of = snapshot["as_of"]

    # ---- latest snapshot (slim) ----
    write_json(data_dir / "latest.json", slim_snapshot(snapshot))

    # ---- current matches CSV exports ----
    gfs_export = export_matches_frame(gfs_df)
    mom_export = export_matches_frame(momentum_df)
    write_csv(downloads / "latest_gfs_matches.csv", gfs_export)
    write_csv(downloads / "latest_momentum_matches.csv", mom_export)

    # ---- dated history (CSV + JSON), trading days only ----
    write_csv(history_dir / f"gfs_matches_{as_of}.csv", gfs_export)
    write_csv(history_dir / f"momentum_matches_{as_of}.csv", mom_export)
    history_obj = {
        "date": as_of,
        "generated_at": snapshot["generated_at"],
        "source": snapshot["source"],
        "counts": {"gfs": len(gfs_export), "momentum": len(mom_export)},
        "gfs_matches": matches_for_history(gfs_df),
        "momentum_matches": matches_for_history(momentum_df),
    }
    write_json(history_dir / f"{as_of}.json", history_obj, pretty=True)
    history_index = build_history_index(history_dir)
    write_json(
        history_dir / "index.json",
        {"as_of": as_of, "updated_at": snapshot["generated_at"], "dates": history_index},
        pretty=True,
    )

    # ---- tracker: repo copy + dashboard downloads ----
    t_csv = Path(tracker_csv_path)
    t_xlsx = Path(tracker_xlsx_path)
    t_csv.parent.mkdir(parents=True, exist_ok=True)
    write_csv(t_csv, tracker_df)
    shutil.copyfile(t_csv, downloads / "gfs_tracker.csv")
    if t_xlsx.exists():
        _atomic_write_bytes(downloads / "gfs_tracker.xlsx", t_xlsx.read_bytes())
    write_json(
        data_dir / "tracker.json",
        {
            "as_of": as_of,
            "updated_at": snapshot["generated_at"],
            "screen": cfg.get("tracker_screen", "gfs"),
            "columns": list(tracker_df.columns) if not tracker_df.empty else [],
            "rows": tracker_records(tracker_df),
            "downloads": {"csv": "data/downloads/gfs_tracker.csv", "xlsx": "data/downloads/gfs_tracker.xlsx"},
        },
    )

    # ---- backtest ----
    if backtest is not None:
        write_json(data_dir / "backtest.json", backtest)

    log(
        f"[report] wrote dashboard data: latest.json, tracker.json, "
        f"backtest.json={bool(backtest)}, history dates={len(history_index)}"
    )
    return {
        "docs_dir": str(docs),
        "history_index": history_index,
        "latest_gfs_csv": str(downloads / "latest_gfs_matches.csv"),
        "latest_momentum_csv": str(downloads / "latest_momentum_matches.csv"),
    }
