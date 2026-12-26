"""Long-only event-driven backtest for the configured GFS screen.

Rules modelled
--------------
* Signal at the close of trading day ``t`` using only data available up to
  ``t`` (same indicator panels as the live screener).
* Entry at the open of the next trading day, with a fixed fraction
  ``equity / max_positions`` allocated per position and costs charged on both
  entry and exit.
* Exit at the first of: stop-loss (previous ``stop_lookback_days`` swing low,
  checked intraday from the entry day), or the close after ``hold_days``
  trading sessions.
* No pyramiding, no re-entry into a symbol that is already held.

This is an educational, survivorship-biased simulation using each index's
*current* constituents over the whole window. It is not investment advice.
"""

from __future__ import annotations

import math
from typing import Any, Optional

import numpy as np
import pandas as pd

from .config import ALL_KEY, rs_min_for, screen_by_id
from .screener import signal_mask


def _f(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return float("nan")
    return v


def _round(value: Any, digits: int = 2) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return round(v, digits)


def _metrics(equity: np.ndarray, dates: list[str], initial: float) -> dict[str, Any]:
    eq = np.asarray(equity, dtype="float64")
    if len(eq) == 0:
        return {}
    start_val = float(initial)
    end_val = eq[-1]
    total_ret = end_val / start_val - 1.0
    n_days = len(eq)
    years = n_days / 252.0
    cagr = (end_val / start_val) ** (1.0 / years) - 1.0 if years > 0 and end_val > 0 else None
    eq_ext = np.concatenate([[start_val], eq])
    rets = np.diff(eq_ext) / eq_ext[:-1]
    rets = rets[np.isfinite(rets)]
    vol = float(np.std(rets, ddof=1) * math.sqrt(252)) if len(rets) > 1 else 0.0
    mean_ann = float(np.mean(rets) * 252) if len(rets) else 0.0
    sharpe = None
    if len(rets) > 1 and np.std(rets, ddof=1) > 0:
        sharpe = float(np.mean(rets) / np.std(rets, ddof=1) * math.sqrt(252))
    downside = rets[rets < 0]
    sortino = None
    if len(downside) > 1 and np.std(downside, ddof=1) > 0:
        sortino = float(np.mean(rets) / np.std(downside, ddof=1) * math.sqrt(252))
    peak = np.maximum.accumulate(eq_ext)
    dd = eq_ext / peak - 1.0
    max_dd = float(np.min(dd)) if len(dd) else 0.0
    return {
        "start_equity": _round(start_val),
        "end_equity": _round(end_val),
        "total_return_pct": _round(total_ret * 100.0),
        "cagr_pct": _round(cagr * 100.0) if cagr is not None else None,
        "volatility_pct": _round(vol * 100.0),
        "sharpe": _round(sharpe),
        "sortino": _round(sortino),
        "max_drawdown_pct": _round(max_dd * 100.0),
        "trading_days": int(n_days),
        "start_date": dates[0] if dates else None,
        "end_date": dates[-1] if dates else None,
        "mean_daily_return_pct": _round(mean_ann / 252.0 * 100.0, 4),
    }


def _trade_stats(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {
            "closed_trades": 0,
            "win_rate_pct": None,
            "avg_return_pct": None,
            "avg_win_pct": None,
            "avg_loss_pct": None,
            "avg_holding_days": None,
            "profit_factor": None,
            "exit_reasons": {},
        }
    rets = np.array([_f(t["return_pct"]) for t in trades], dtype="float64")
    pnls = np.array([_f(t["pnl"]) for t in trades], dtype="float64")
    wins = rets > 0
    losses = rets < 0
    gross_profit = float(pnls[wins].sum()) if wins.any() else 0.0
    gross_loss = float(-pnls[losses].sum()) if losses.any() else 0.0
    reasons: dict[str, int] = {}
    for t in trades:
        reasons[t["exit_reason"]] = reasons.get(t["exit_reason"], 0) + 1
    return {
        "closed_trades": int(len(trades)),
        "win_rate_pct": _round(float(wins.mean()) * 100.0),
        "avg_return_pct": _round(float(rets.mean())),
        "avg_win_pct": _round(float(rets[wins].mean())) if wins.any() else None,
        "avg_loss_pct": _round(float(rets[losses].mean())) if losses.any() else None,
        "avg_holding_days": _round(float(np.mean([t["holding_days"] for t in trades])), 1),
        "profit_factor": _round(gross_profit / gross_loss) if gross_loss > 0 else None,
        "exit_reasons": reasons,
    }


def run_backtest(cfg: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """Run the configured backtest on the panels produced by ``compute_panels``."""
    bt_cfg = cfg["backtest"]
    screen = screen_by_id(cfg, bt_cfg["screen"])
    universe_key = bt_cfg.get("universe", ALL_KEY)
    hold_days = max(1, int(bt_cfg["hold_days"]))
    stop_lookback = max(1, int(bt_cfg["stop_lookback_days"]))
    use_stop = bool(bt_cfg.get("use_stop_loss", True))
    max_positions = max(1, int(bt_cfg["max_positions"]))
    cost_rate = float(bt_cfg.get("cost_bps", 0.0)) / 10000.0
    initial = float(bt_cfg.get("initial_capital", 10_000_000.0))
    rank_by = str(bt_cfg.get("rank_by", "monthly_rsi"))
    years = float(cfg.get("backtest_years", 3))
    min_bars = int(cfg["min_monthly_bars"])
    rs_min = rs_min_for(screen, universe_key)

    full_cal = pd.DatetimeIndex(data["calendar"])
    end_ts: pd.Timestamp = data["as_of"]
    start_ts = end_ts - pd.DateOffset(years=years)
    bstart = int(np.searchsorted(full_cal.values, np.datetime64(start_ts), side="left"))
    bend = len(full_cal) - 1
    if bend - bstart < 10:
        return {
            "available": False,
            "reason": "Not enough trading history for the configured backtest window.",
            "params": {},
            "metrics": {},
            "benchmark_metrics": {},
            "trade_stats": {},
            "equity_curve": [],
            "trades": [],
            "open_positions": [],
        }
    bt_idx = list(range(bstart, bend + 1))
    bt_cal = full_cal[bt_idx]
    bt_dates = [d.date().isoformat() for d in bt_cal]

    memberships = data["memberships"]
    if universe_key == ALL_KEY:
        symbols = sorted(data["panels"].keys())
    else:
        symbols = sorted(s for s in data["panels"] if universe_key in memberships.get(s, []))
    symbols = [s for s in symbols if s in data["meta"]]

    # Per-symbol arrays aligned to the full trading calendar (no row is ever
    # created for a non-trading day).
    arrays: dict[str, dict[str, np.ndarray]] = {}
    names: dict[str, str] = {}
    signal_days: dict[int, list[tuple[str, float]]] = {}
    for sym in symbols:
        panel = data["panels"][sym].reindex(full_cal)
        opens = panel["open"].to_numpy(dtype="float64")
        highs = panel["high"].to_numpy(dtype="float64")
        lows = panel["low"].to_numpy(dtype="float64")
        closes = panel["close"].to_numpy(dtype="float64")
        mask = signal_mask(data["panels"][sym], screen, rs_min, min_bars)
        mask = mask.reindex(full_cal, fill_value=False).to_numpy(dtype=bool)
        score_col = panel[rank_by].to_numpy(dtype="float64") if rank_by in panel.columns else panel["monthly_rsi"].to_numpy(dtype="float64")
        arrays[sym] = {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "low_last": lows.copy(),
        }
        names[sym] = data["meta"][sym]["name"]
        for i in range(max(0, bstart - 1), bend):
            if mask[i]:
                score = float(score_col[i]) if np.isfinite(score_col[i]) else float("-inf")
                signal_days.setdefault(i, []).append((sym, score))

    bench_full = data["benchmark_close"].reindex(full_cal).to_numpy(dtype="float64")
    bench_bt = bench_full[bstart : bend + 1]
    first_valid = next((v for v in bench_bt if np.isfinite(v) and v > 0), None)
    if first_valid is None:
        bench_eq = np.full(len(bt_idx), initial, dtype="float64")
    else:
        bench_eq = initial * bench_bt / first_valid
        bench_eq = pd.Series(bench_eq).ffill().bfill().to_numpy(dtype="float64")

    cash = initial
    positions: list[dict[str, Any]] = []
    closed_trades: list[dict[str, Any]] = []
    equity = np.zeros(len(bt_idx), dtype="float64")
    exposure = np.zeros(len(bt_idx), dtype="float64")
    position_counts = np.zeros(len(bt_idx), dtype="float64")
    pending: list[tuple[str, float]] = list(signal_days.get(bstart - 1, []))
    last_close = {s: float("nan") for s in symbols}

    for step, day_idx in enumerate(bt_idx):
        # ---- open: enter positions from the previous session's signals ----
        if pending and len(positions) < max_positions:
            equity_prev = cash + sum(
                p["shares"] * (last_close[p["symbol"]] if np.isfinite(last_close[p["symbol"]]) else p["entry_price"])
                for p in positions
            )
            held = {p["symbol"] for p in positions}
            ranked = sorted(pending, key=lambda item: (-item[1], item[0]))
            for sym, _score in ranked:
                if len(positions) >= max_positions:
                    break
                if sym in held:
                    continue
                arr = arrays[sym]
                o = arr["open"][day_idx]
                if not (np.isfinite(o) and o > 0):
                    continue
                # The signal day is day_idx - 1; the stop is the lowest low of
                # the prior `stop_lookback` sessions ending on the signal day.
                look = arr["low"][max(0, day_idx - stop_lookback) : day_idx]
                valid_look = look[np.isfinite(look) & (look > 0)]
                stop_price = float(valid_look.min()) if use_stop and len(valid_look) else 0.0
                if use_stop and o <= stop_price:
                    continue  # gapped below the swing low: setup invalidated
                per_position = equity_prev / max_positions
                allocation = min(per_position, cash / (1.0 + cost_rate))
                if allocation <= 0:
                    break
                notional = allocation / (1.0 + cost_rate)
                shares = notional / o
                entry_cost = allocation - notional
                cash -= allocation
                sig_idx = day_idx - 1
                pos = {
                    "symbol": sym,
                    "name": names[sym],
                    "signal_date": full_cal[sig_idx].date().isoformat() if sig_idx >= 0 else None,
                    "entry_date": full_cal[day_idx].date().isoformat(),
                    "entry_idx": day_idx,
                    "entry_price": float(o),
                    "shares": float(shares),
                    "allocated": float(allocation),
                    "entry_cost": float(entry_cost),
                    "stop_price": float(stop_price) if use_stop else None,
                    "target_exit_idx": day_idx + hold_days - 1,
                }
                positions.append(pos)
                held.add(sym)

        # ---- intraday stop check + scheduled exit at close ----
        still_open: list[dict[str, Any]] = []
        for p in positions:
            sym = p["symbol"]
            arr = arrays[sym]
            close_px = arr["close"][day_idx]
            if np.isfinite(close_px) and close_px > 0:
                last_close[sym] = float(close_px)
            open_px = arr["open"][day_idx]
            low_px = arr["low"][day_idx]
            exit_price: Optional[float] = None
            reason: Optional[str] = None
            stop = p["stop_price"]
            if use_stop and stop is not None and np.isfinite(open_px) and open_px <= stop:
                exit_price, reason = float(open_px), "stop_gap"
            elif use_stop and stop is not None and np.isfinite(low_px) and low_px <= stop:
                exit_price, reason = float(stop), "stop_loss"
            elif day_idx >= p["target_exit_idx"] and np.isfinite(close_px) and close_px > 0:
                exit_price, reason = float(close_px), "time_exit"
            if exit_price is None:
                still_open.append(p)
                continue
            exit_notional = p["shares"] * exit_price
            exit_cost = exit_notional * cost_rate
            cash += exit_notional - exit_cost
            pnl = exit_notional - exit_cost - p["allocated"]
            closed_trades.append(
                {
                    "symbol": sym,
                    "name": p["name"],
                    "signal_date": p["signal_date"],
                    "entry_date": p["entry_date"],
                    "entry_price": _round(p["entry_price"]),
                    "exit_date": full_cal[day_idx].date().isoformat(),
                    "exit_price": _round(exit_price),
                    "shares": _round(p["shares"], 4),
                    "allocated": _round(p["allocated"]),
                    "pnl": _round(pnl),
                    "return_pct": _round(pnl / p["allocated"] * 100.0 if p["allocated"] else None),
                    "holding_days": int(day_idx - p["entry_idx"] + 1),
                    "exit_reason": reason,
                    "stop_price": _round(stop) if stop is not None else None,
                }
            )
        positions = still_open

        # ---- mark to market at close ----
        pos_value = sum(
            p["shares"] * (last_close[p["symbol"]] if np.isfinite(last_close[p["symbol"]]) else p["entry_price"])
            for p in positions
        )
        eq = cash + pos_value
        equity[step] = eq
        exposure[step] = (pos_value / eq) if eq > 0 else 0.0
        position_counts[step] = len(positions)

        # ---- close: collect signals for the next session's open ----
        pending = list(signal_days.get(day_idx, [])) if day_idx < bend else []

    open_positions = []
    for p in positions:
        sym = p["symbol"]
        mark = last_close[sym] if np.isfinite(last_close[sym]) else p["entry_price"]
        value = p["shares"] * mark
        open_positions.append(
            {
                "symbol": sym,
                "name": p["name"],
                "signal_date": p["signal_date"],
                "entry_date": p["entry_date"],
                "entry_price": _round(p["entry_price"]),
                "last_price": _round(mark),
                "shares": _round(p["shares"], 4),
                "unrealized_pnl": _round(value - p["allocated"]),
                "unrealized_return_pct": _round((value - p["allocated"]) / p["allocated"] * 100.0 if p["allocated"] else None),
                "stop_price": _round(p["stop_price"]) if p["stop_price"] is not None else None,
            }
        )

    strat_metrics = _metrics(equity, bt_dates, initial)
    bench_metrics = _metrics(bench_eq, bt_dates, initial)
    stats = _trade_stats(closed_trades)
    stats["open_positions"] = len(open_positions)
    stats["average_exposure_pct"] = _round(float(np.mean(exposure) * 100.0), 1) if len(exposure) else 0.0
    stats["average_positions"] = _round(float(np.mean(position_counts)), 2) if len(position_counts) else 0.0
    eq_curve = [
        {
            "date": d,
            "strategy": _round(equity[i]),
            "benchmark": _round(bench_eq[i]) if np.isfinite(bench_eq[i]) else None,
        }
        for i, d in enumerate(bt_dates)
    ]

    return {
        "available": True,
        "params": {
            "screen": screen["id"],
            "screen_label": screen["label"],
            "universe": universe_key,
            "start_date": bt_dates[0],
            "end_date": bt_dates[-1],
            "years": years,
            "hold_days": hold_days,
            "stop_lookback_days": stop_lookback,
            "use_stop_loss": use_stop,
            "max_positions": max_positions,
            "rank_by": rank_by,
            "cost_bps": float(bt_cfg.get("cost_bps", 0.0)),
            "initial_capital": initial,
            "rs_min": rs_min,
            "entry_rule": "Enter at next trading day's open after a signal close.",
            "exit_rule": (
                f"Exit at close after {hold_days} trading sessions, or earlier on a stop "
                f"at the lowest low of the prior {stop_lookback} sessions."
            ),
        },
        "metrics": strat_metrics,
        "benchmark_metrics": bench_metrics,
        "trade_stats": stats,
        "equity_curve": eq_curve,
        "trades": closed_trades,
        "open_positions": open_positions,
        "notes": [
            "Educational simulation on NSE public end-of-day data; not investment advice.",
            "Uses each index's current constituents over the whole window, so results are affected by survivorship bias.",
            "Slippage and taxes are not modelled; costs are a flat round-trip charge in basis points per side.",
            "Dividends and corporate actions are not adjusted for in the raw bhavcopy series.",
            "Positions are sized at equity / max_positions at entry; idle cash earns no interest.",
            "An entry that opens at or below its stop is skipped; an open gap below the stop exits at the open.",
        ],
    }
