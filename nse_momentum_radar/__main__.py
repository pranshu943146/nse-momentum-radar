"""Command line entry point: ``python -m nse_momentum_radar``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import REPO_ROOT, load_config
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="nse-momentum-radar",
        description=(
            "GFS RSI(14) and momentum screens on Nifty indices using public NSE "
            "end-of-day data. Builds the static dashboard data in docs/data."
        ),
    )
    p.add_argument("--config", default=None, help="Path to screens.json (default: config/screens.json)")
    p.add_argument(
        "--offline",
        action="store_true",
        help="Use the local cache only (no NSE downloads). Fails if the cache is empty/stale.",
    )
    p.add_argument("--as-of", default=None, help="Evaluate as of YYYY-MM-DD using cached data up to that date")
    p.add_argument("--data-dir", default=str(REPO_ROOT / "data"), help="Directory for cache and tracker files")
    p.add_argument("--docs-dir", default=str(REPO_ROOT / "docs"), help="Directory for the static dashboard and its data")
    p.add_argument("--cache-dir", default=None, help="Market-data cache directory (default: <data-dir>/cache)")
    p.add_argument("--no-backtest", action="store_true", help="Skip the backtest section")
    p.add_argument("--no-notify", action="store_true", help="Do not send an optional Discord notification")
    p.add_argument(
        "--force",
        action="store_true",
        help="Rebuild outputs even when no new NSE trading session was found",
    )
    p.add_argument("--quiet", action="store_true", help="Only print warnings/errors")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    quiet = bool(args.quiet)

    def log(message: str) -> None:
        if quiet and "[cache] WARNING" not in message and "WARNING" not in message:
            return
        print(message, flush=True)

    try:
        # Validate config early so mistakes fail fast with a clear message.
        load_config(args.config)
        run_pipeline(
            config_path=args.config,
            offline=args.offline,
            as_of=args.as_of,
            data_dir=args.data_dir,
            docs_dir=args.docs_dir,
            cache_dir=args.cache_dir,
            do_backtest=not args.no_backtest,
            do_notify=not args.no_notify,
            force=args.force,
            log=log,
        )
    except Exception as exc:  # pragma: no cover - CLI top-level guard
        print(f"[error] {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
