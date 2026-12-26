"""Optional Discord webhook notification (set DISCORD_WEBHOOK_URL to enable)."""

from __future__ import annotations

import os
from typing import Any

import requests


def build_message(cfg: dict[str, Any], snapshot: dict[str, Any], gfs_df) -> dict[str, Any]:
    as_of = snapshot["as_of"]
    n_all = snapshot["universes"].get("ALL", {}).get("screens", {}).get("gfs", {}).get("matched_count", 0)
    mom_all = snapshot["universes"].get("ALL", {}).get("screens", {}).get("momentum", {}).get("matched_count", 0)
    lines: list[str] = [f"**GFS matches (All tracked indices): {n_all}** | Momentum (55/60 + RS): {mom_all}"]
    if gfs_df is not None and not gfs_df.empty:
        for rec in gfs_df.head(12).to_dict("records"):
            lines.append(
                f"`{rec['symbol']}` {rec['name'][:38]} — close {rec['close']}, "
                f"RSI D/W/M {rec['daily_rsi']}/{rec['weekly_rsi']}/{rec['monthly_rsi']}, "
                f"1M {rec['momentum_1m_pct']:+.1f}%"
            )
        if len(gfs_df) > 12:
            lines.append(f"…and {len(gfs_df) - 12} more")
    else:
        lines.append("No GFS matches on this trading day.")
    site = cfg.get("site_url") or ""
    if site:
        lines.append(f"[Open the dashboard]({site})")
    description = "\n".join(lines)
    if len(description) > 3800:
        description = description[:3797] + "…"
    embed: dict[str, Any] = {
        "title": f"NSE Momentum Radar — {as_of}",
        "description": description,
        "color": 0x0F766E,
        "footer": {"text": "NSE public data · educational, not investment advice"},
    }
    return {"embeds": [embed], "allowed_mentions": {"parse": []}}


def notify(cfg: dict[str, Any], snapshot: dict[str, Any], gfs_df, log=print) -> bool:
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook:
        log("[notify] DISCORD_WEBHOOK_URL not set; skipping Discord notification")
        return False
    try:
        resp = requests.post(webhook, json=build_message(cfg, snapshot, gfs_df), timeout=20)
        if resp.status_code >= 300:
            log(f"[notify] Discord webhook returned HTTP {resp.status_code}; continuing without notification")
            return False
        log("[notify] Discord notification sent")
        return True
    except Exception as exc:  # never fail the data run because of a notification
        log(f"[notify] Discord notification failed ({type(exc).__name__}); continuing")
        return False
