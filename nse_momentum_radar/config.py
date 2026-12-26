"""Configuration helpers for NSE Momentum Radar."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "screens.json"
ALL_KEY = "ALL"
ALL_LABEL = "All tracked indices"


def load_config(path: Optional[str | Path] = None) -> dict[str, Any]:
    """Load and lightly validate config/screens.json."""
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    with open(p, "r", encoding="utf-8") as fh:
        cfg: dict[str, Any] = json.load(fh)

    cfg.setdefault("history_years", 5)
    cfg.setdefault("backtest_years", 3)
    cfg.setdefault("rsi_period", 14)
    cfg.setdefault("min_monthly_bars", 15)
    cfg.setdefault("momentum_lookback_days", 21)
    cfg.setdefault("rs_lookback_days", 63)
    cfg.setdefault("download_workers", 8)
    cfg.setdefault("benchmark_index_name", "Nifty 50")
    cfg.setdefault("index_names", [cfg["benchmark_index_name"]])
    cfg.setdefault("tracker_start_date", None)
    cfg.setdefault("universes", [])
    cfg.setdefault("screens", [])
    cfg.setdefault("backtest", {})
    cfg["backtest"].setdefault("screen", "gfs")
    cfg["backtest"].setdefault("hold_days", 21)
    cfg["backtest"].setdefault("stop_lookback_days", 10)
    cfg["backtest"].setdefault("use_stop_loss", True)
    cfg["backtest"].setdefault("max_positions", 10)
    cfg["backtest"].setdefault("cost_bps", 10)
    cfg["backtest"].setdefault("initial_capital", 10_000_000)

    for screen in cfg["screens"]:
        screen.setdefault("rs_min", None)
        screen.setdefault("rs_min_overrides", {})
        screen.setdefault("short_label", screen.get("label", screen["id"]))
        screen.setdefault("description", "")
    return cfg


def screen_by_id(cfg: dict[str, Any], screen_id: str) -> dict[str, Any]:
    for screen in cfg["screens"]:
        if screen["id"] == screen_id:
            return screen
    raise KeyError(f"Unknown screen id: {screen_id}")


def universe_label(cfg: dict[str, Any], key: str) -> str:
    if key == ALL_KEY:
        return ALL_LABEL
    for u in cfg["universes"]:
        if u["key"] == key:
            return u["label"]
    return key


def universe_keys(cfg: dict[str, Any]) -> list[str]:
    """Universe keys in display order, with ALL first."""
    return [ALL_KEY] + [u["key"] for u in cfg["universes"]]


def rs_min_for(screen: dict[str, Any], universe_key: str) -> Optional[float]:
    overrides = screen.get("rs_min_overrides") or {}
    if universe_key in overrides:
        return overrides[universe_key]
    return screen.get("rs_min")


def rule_texts(
    cfg: dict[str, Any], screen: dict[str, Any], universe_key: Optional[str] = None
) -> list[str]:
    """Human-readable rule list for a screen (optionally with a universe override)."""
    period = int(cfg["rsi_period"])
    rs_min = (
        rs_min_for(screen, universe_key)
        if universe_key is not None
        else screen.get("rs_min")
    )
    rules = [
        f"Monthly RSI({period}) > {screen['monthly_min']:g}",
        f"Weekly RSI({period}) > {screen['weekly_min']:g}",
        f"Daily RSI({period}) between {screen['daily_min']:g} and {screen['daily_max']:g} (inclusive)",
    ]
    if rs_min is not None:
        rules.append(
            f"Relative strength (3M return minus Nifty 50) > {rs_min:g} percentage points"
        )
    rules.append(f"At least {int(cfg['min_monthly_bars'])} monthly closes of history")
    return rules
