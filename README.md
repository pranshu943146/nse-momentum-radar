# NSE Momentum Radar

Open-source GFS RSI(14) and momentum screener for Nifty indices, built only from public NSE end-of-day data. It runs after every NSE close, publishes a static dashboard on GitHub Pages, keeps dated CSV/JSON history, a cumulative GFS tracker (CSV + Excel), and a transparent backtest.

- **Dashboard:** https://pranshu943146.github.io/nse-momentum-radar/
- **Repository:** https://github.com/pranshu943146/nse-momentum-radar
- **License:** MIT

> Educational research tool only. Not SEBI-registered investment advice and not a recommendation to buy or sell any security.

---

## What it does

| Universe (current NSE constituents) | RS filter in Momentum screen |
| --- | --- |
| Nifty 50 | RS > 0 |
| Nifty Next 50 | RS > 0 |
| Nifty Midcap 150 | **Not applied** (`rs_min_overrides`) |
| Nifty Smallcap 250 | RS > 0 |
| Nifty Microcap 250 | RS > 0 |
| Nifty 500 | RS > 0 |
| **All tracked indices** (deduplicated union) | RS > 0 (a stock is matched if its own universe passes) |

### Screens

| Screen | Monthly RSI(14) | Weekly RSI(14) | Daily RSI(14) | 3M relative strength vs Nifty 50 | History |
| --- | --- | --- | --- | --- | --- |
| **GFS** (`gfs`) | > 60 | > 50 | 38–43 inclusive | Not required | ≥ 15 monthly closes |
| **Momentum 55/60** (`momentum`) | > 55 | > 60 | 38–43 inclusive | > 0 percentage points | ≥ 15 monthly closes |

- In the **Momentum** screen the RS rule is skipped for stocks scanned inside **Nifty Midcap 150** (the rule stays on for the same stock when viewed in Nifty 500, the union, or any other index).
- "Near misses" are stocks that fail **exactly one** requirement; they are shown separately and never added to the GFS tracker.
- Matches are computed on the latest real NSE trading session; nothing is forward-filled.

### Indicator definitions

- **RSI(14):** Wilder's RSI with an SMA seed over the first 14 price changes (`alpha = 1/14` smoothing afterwards).
- **Weekly bar:** close on the last trading day of each W-FRI week. The current, still-forming week uses the latest close.
- **Monthly bar:** close on the last trading day of each calendar month. The current, still-forming month uses the latest close.
- **History:** at least 15 monthly closes are required for a stock to be eligible.
- **1M momentum:** percentage price change over the last **21 trading sessions**. This is a self-computed proxy — it is **not** StockEdge's MS1M metric.
- **3M relative strength:** the stock's 63-session return minus Nifty 50's 63-session return, in percentage points.

Knobs live in [`config/screens.json`](config/screens.json) (`rsi_period`, `min_monthly_bars`, `momentum_lookback_days`, `rs_lookback_days`, thresholds, universes, backtest settings).

---

## Data: real NSE sessions only

| Data | Source |
| --- | --- |
| Prices (open/high/low/close, EQ series) | NSE public daily security-wise bhavcopy `sec_bhavdata_full` |
| Index closes | NSE public `ind_close_all` |
| Universes | NSE published index constituent CSVs (`ind_nifty50list.csv`, etc.) |

**Holidays and stale archive files.** NSE's archive sometimes answers a holiday URL with the previous session's bhavcopy (HTTP 200) instead of a 404. The parsers therefore verify the file's own date column (`DATE1` for bhavcopy, `Index Date` for index closes) against the requested date and discard any mismatch. A non-trading day produces no rows, is never forward-filled, and never enters prices, indices, screens, history or the tracker.

**Holiday no-op.** On a weekend, exchange holiday, or when today's bhavcopy is not yet published, the refresh finds no new trading session. If the dashboard already reflects the latest real session, the pipeline exits successfully without rewriting outputs, so the Action makes no commit and no row is fabricated (`--force` rebuilds anyway).

**Bootstrap.** The first run downloads ~5 years of weekday archives (roughly 2 minutes locally with 8 workers; a few minutes on Actions); later runs fetch only new weekdays.

---

## Dashboard & outputs

The static dashboard in [`docs/`](docs/) has no CDN or build step. It loads JSON files shipped alongside it:

| Path | Purpose |
| --- | --- |
| `docs/data/latest.json` | Slim snapshot: methodology, index closes, every universe × screen with matches, near misses and all scanned rows |
| `docs/data/tracker.json` | Cumulative GFS tracker rows and download links |
| `docs/data/backtest.json` | Backtest metrics, equity curve, trades, open positions, notes |
| `docs/data/history/index.json` | Index of dated snapshots |
| `docs/data/history/YYYY-MM-DD.json` | Dated snapshot for a trading day |
| `docs/data/history/gfs_matches_YYYY-MM-DD.csv` | Dated GFS matches |
| `docs/data/history/momentum_matches_YYYY-MM-DD.csv` | Dated momentum matches |
| `docs/data/downloads/latest_gfs_matches.csv` | Latest GFS matches (all tracked indices) |
| `docs/data/downloads/latest_momentum_matches.csv` | Latest momentum matches (all tracked indices) |
| `docs/data/downloads/gfs_tracker.csv` / `.xlsx` | Cumulative GFS tracker downloads |
| `data/tracker/gfs_tracker.csv` / `.xlsx` | Canonical tracker files committed by the Action |
| `docs/assets/` | Theme, controller, favicon (vanilla JS/CSS/SVG) |

The dashboard supports screen and universe tabs, Matches / Near misses / All scanned views, search, sortable columns, a cumulative tracker with filters, an interactive equity/drawdown chart with trade filters, and dated history downloads.

**Cumulative tracker.** History from `tracker_start_date` (currently `2026-12-18`) is reconstructed from real closes on each run. Previously recorded rows before the current `as_of` date are preserved; rows for the current `as_of` date are refreshed from the latest run. Rows are unique by trading date + symbol. The Excel workbook is regenerated from the full cumulative table.

**Data cache.** `data/cache/` (`prices.csv.gz`, `indices.csv.gz`, `constituents.json`) is gitignored and rebuilt automatically. In GitHub Actions it is persisted with `actions/cache`.

---

## Backtest

Configured in `config/screens.json` under `backtest`:

| Setting | Value |
| --- | --- |
| Screen / universe | GFS screen across all tracked indices |
| Window | Last 3 years of cached history |
| Holding period | 21 trading sessions |
| Stop | Stop at the lowest low of the prior 10 sessions ending on the signal day; checked intraday from the entry day |
| Max positions | 10, ranked by monthly RSI |
| Entry | Next session's open after the signal close; if the open gaps at or below the stop, the setup is skipped |
| Exit | Gap below stop exits at the open; otherwise stop intraday at the stop price; or close after the holding limit |
| Costs | 10 bps per side (entry and exit) |
| Initial capital | ₹1,00,00,000 |
| Sizing | Equal-fraction (equity / 10) at entry |
| Benchmark | Nifty 50 over the same window |

**Limitations (also shown in the dashboard):**

- **Survivorship bias:** current index constituents are used across the whole window, so delisted or removed stocks are absent.
- Prices are not split/bonus adjusted beyond the exchange's raw bhavcopy closes; corporate actions, dividends and taxes are ignored.
- Slippage is modelled only via the 10 bps per-side cost plus gap fills at the open; real liquidity and impact can differ.
- Signals and fills are evaluated on daily closes; no intraday path is known, so the stop is approximated conservatively when the open gaps below it.
- The backtest is an educational simulation of the rule set, not a prediction. In the initial run it underperformed the benchmark — that result is published as-is.

---

## Run locally

Requirements: Python 3.10+ (Actions uses 3.12).

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# Refresh NSE data, run screens/tracker/backtest and rebuild docs/data
python -m nse_momentum_radar

# Useful variants
python -m nse_momentum_radar --no-notify      # skip optional Discord push
python -m nse_momentum_radar --force          # rebuild even with no new session
python -m nse_momentum_radar --offline        # use local cache only
python -m nse_momentum_radar --as-of 2026-12-24 --offline
python -m nse_momentum_radar --no-backtest
```

Options: `--config`, `--offline`, `--as-of YYYY-MM-DD`, `--data-dir`, `--docs-dir`, `--cache-dir`, `--no-backtest`, `--no-notify`, `--force`, `--quiet`, `--version`.

Preview the dashboard over HTTP (browsers block `fetch` on `file://` URLs):

```bash
python -m http.server -d docs 8000
# open http://localhost:8000/
```

Run the tests:

```bash
python -m unittest discover -s tests -v
```

---

## GitHub Actions & Pages

- **Workflow:** [`.github/workflows/daily.yml`](.github/workflows/daily.yml) runs at **13:30 UTC (19:00 IST), Monday–Friday**, plus manual `workflow_dispatch` with an optional `force` input.
- **Steps:** checkout → Python 3.12 → restore `data/cache` → install deps → unit tests → `python -m nse_momentum_radar` → commit `docs/data` and `data/tracker` only if something changed. The bot uses `GITHUB_TOKEN` with `contents: write`; no personal token is stored.
- **Holidays:** no new session → no file rewrite → no commit. Cache restore still happens.
- **Pages:** Settings → Pages → Deploy from a branch → `main` / `/docs`. `docs/.nojekyll` ensures assets are served as-is. The site URL is configured in `config/screens.json`.
- **Network note:** the workflow downloads from NSE's public archive on every run. If NSE blocks or throttles a runner IP, the step fails visibly (it never invents missing prices); re-run later or run locally. Failures on individual weekday downloads are logged and retried on the next run.

### Optional Discord notification

Set a repository secret named `DISCORD_WEBHOOK_URL` (Settings → Secrets and variables → Actions) to post the GFS/Momentum summary after each successful run. Leave it unset to disable. Notification failures are logged and never fail the data run. Webhook URLs are read only from the environment and are never printed, committed, or written to disk. Set `repo_url`/`site_url` in `config/screens.json` if you fork the project.

### Security notes

- `data/cache/`, `.env*`, Excel lock files (`~$*.xlsx`), virtualenvs and caches are gitignored.
- Do not commit StockEdge profiles, cookies, tokens, webhooks or any other credentials. This project does not use them and needs no NSE login: only public archive files.
- Backtest numbers, dashboard JSON and tracker downloads are generated artifacts; review diffs before merging manual edits.

---

## Project layout

```text
config/screens.json            Screens, universes, thresholds, backtest and tracker settings
nse_momentum_radar/
  nse.py                       NSE archive URLs, verified download/parsing (DATE1 / Index Date checks)
  store.py                     Local cache refresh; only real trading days are stored
  indicators.py                Wilder RSI, W-FRI / ME resampling, as-of period RSI, panels
  screener.py                  Snapshot evaluation, rule flags, near-miss logic, CSV flattening
  backtest.py                  Event-driven backtest and metrics
  tracker.py                   Cumulative tracker reconstruction, merge and Excel export
  report.py                    latest/tracker/backtest/history JSON + CSV + downloads
  notify.py                    Optional Discord webhook
  pipeline.py                  End-to-end run + holiday no-op guard
  __main__.py                  CLI entry point
tests/                         unittest suite (indicators, NSE parsing/cache, screener, backtest, tracker, report, pipeline)
docs/                          Static dashboard and generated `data/`
.github/workflows/daily.yml    Weekday 19:00 IST automation
```

---

## Disclaimer

NSE Momentum Radar is an open-source, educational research tool built exclusively on public end-of-day data. It is not SEBI-registered investment advice, a recommendation to buy or sell any security, or a promise of returns. Backtests use current index constituents over the whole window and therefore suffer from survivorship bias; they also ignore dividends, corporate-action adjustments, taxes, and slippage beyond the modelled cost. Verify every figure independently before making any financial decision. NSE data is used subject to NSE's own terms; this project is not affiliated with or endorsed by NSE or StockEdge.
