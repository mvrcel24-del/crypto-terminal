# Crypto Terminal 2.0 architecture and v0.9 audit

Phase 1 · 23 December 2026 · [Migration roadmap and platform checks](v2-roadmap.md)

**Recommendation.** Keep the Python application usable as the reference. Prove the simulation arithmetic in a small offline Rust library before building the desktop shell. Then deliver one Tauri 2 application with Rust owning prices, time, persistence and accounting. React owns presentation and interaction. Public Kraken spot USD data and virtual USD are the entire financial scope. Exclude credentials, private endpoints, real orders, deposits, borrowing, leverage and short positions.

## Evidence and scope

Reviewed all 22 tracked files at `ec4ac215e94be44a223126534adf641983cc3aaa` on `v2-rust`. The initial tree was clean. There are 11 application modules, six test modules and five other files. The audit describes v0.9. The design sections describe proposals. No live Kraken calls, UI runs or performance profiling were used.

| Evidence | What it establishes |
|---|---|
| `README.md`, `.gitignore`, `requirements.txt` | Python 3.14 setup, user workflows and math. Ignore rules cover the virtual environment, bytecode and environment files. The 23 pins include development/transitive packages such as pandas, which application code does not import directly. Referenced preview PNGs, analysis and historical reports are absent. No tracked license, CI configuration, Rust or JS manifests. |
| `main.py`, `kraken.py` | argparse entry, Rich snapshot and lazy GUI launch. Public OHLC requests, alias lookup, UTC validation, numeric and OHLCV checks. |
| `charts.py`, `indicators.py` | Shared Matplotlib renderer, adaptive USD formatting, CLI interactive and headless PNG paths, aligned indicator arrays and warm-up rules. |
| `markets.py`, `market_worker.py` | SQLite watch order and JSON snapshots, AssetPairs filtering, Ticker parsing, normalized comparisons, timed cache, request pacing and one interruptible QThread per refresh. |
| `desktop.py`, `watchlist.py`, `workspace_ui.py` | Qt window, settings, page routing, worker acceptance, chart, stats, PNG, search, watch edits, comparison and shortcuts. Custom row, sparkline, range and crosshair painting. |
| `terminal.qss`, `terminal.svg` | Dark widget theme and vector mark loaded beside the desktop module. Inter and JetBrains Mono have system fallbacks. |
| `portfolio.py`, `portfolio_ui.py` | Standard-library Decimal and SQLite ledger, CSV, portfolio selection and forms, expiring marks, positions, trades, value history and allocation. |

### Verification performed

Counted 65 test methods, excluding subtests. Ran separate offline unittest discovery for `test_portfolio.py` and `test_indicators.py` with bytecode disabled. **18 passed** on both CPython 3.14.10 (README reference) and 3.12.11. The other **47 were reviewed only**. Requests, Rich, Matplotlib and PySide6 were unavailable in the checked interpreters and there was no project virtual environment. Nothing was installed. Test durations do not measure app responsiveness.

| Suite | Methods | Reference coverage |
|---|---:|---|
| `test_main.py` | 8 | Aliases, malformed envelopes, candles and numbers, overflow, tiny prices, independent row and transport failures |
| `test_charts.py` | 13 | Time grids, incomplete bar exclusion, warm-up, OHLCV bounds, CLI errors, interactive rendering, PNG dimensions, palette and panels |
| `test_indicators.py` | 7 | Seeds, first defined values, Wilder edge cases, sample deviation and overflow |
| `test_markets.py` | 6 | Atomic watch replacement, catalog, comparison rejection, offline fallback, cooldown and 100-symbol request bounds |
| `test_desktop.py` | 20 | Offscreen Qt events, worker races and close, shortcuts, layout, refresh, viewport, restore, comparisons, PNG, portfolio forms, held markets and exact cached quotes |
| `test_portfolio.py` | 11 | Weighted basis, fees, fractions, rejected inputs, gaps, restart, isolation, late rollback, competing buys and CSV |

## Behavior to preserve

### Entry points, discovery and quotes

- Keep the read-only Python CLI independent of the desktop DB. Default BTC / ETH / SOL / TRX snapshot makes four sequential hourly OHLC requests. It compares the unfinished close with the close 24 entries back on a validated 25-row grid. A failure logs to stderr and leaves a row unavailable. Table exit is 0, chart failure 1 and invalid arguments 2. Preserve help, version, exclusive `--gui`, case-insensitive `--chart`, period, type, six indicator flags and `--save` to PNG. Default headless output is 1650 × 825 plus panel height. A Rust CLI is a separate scope decision.
- First desktop launch selects BTC, line, 24h / 5m, indicators off, statistics and 60 s automatic refresh on. Start with the same four markets. Search the local directory case-insensitively by symbol, USD pair, key or known name. Omit watched symbols. Rank prefixes first, then shorter symbols, then alphabetically. Add by click or Enter and select the new row.
- `markets.catalog` checks online status, alphanumeric uppercase keys and BASE/USD names, and excludes EUR, GBP, JPY, AUD, CAD, CHF, NZD and USD bases. Preserve BTC for XBT and DOGE for XDG. Keep stable pair keys for saved data, including XBTUSD and ETHUSD with XXBTZUSD and XETHZUSD response aliases. The existing filter is a heuristic. Reject ambiguous identities and unsupported asset classes in v2.
- Persist add, remove and reorder immediately. Enforce unique pairs and symbols and at least one row. Removal selects the first remaining manual entry and retains history and holdings. Moving switches to manual order. Name with symbol fallback, numeric price and approximate change sort both ways, missing last, without overwriting manual order.
- Desktop last price uses one all-pair Ticker response, field `c[0]`, for the union of watchlist and holdings across portfolios. Daily change is approximate, using the earliest of 24 completed hourly closes plus current ticker for a 25-point trace. It spans roughly 23–24 hours. Keep pending/error distinct from missing price. USD price display uses 2 decimals at ≥1, 4 at ≥0.01, 8 at ≥10⁻⁸ and scientific below.
- Manual refresh forces active chart history. Skip overlapping timer ticks and ignore obsolete selections. Keep per-resource loading, stale, unavailable and recovery feedback, local refresh times and UTC analytics. Preserve the selected symbol, account, sort, period, interval, single-chart type, indicator flags, auto, stats, window geometry and splitter layout. Zoom and comparison stay session-only.

### Chart and comparison contract

| Range | Intervals in minutes | Default | Visible closes at default | With desktop warm-up |
|---|---|---:|---:|---:|
| 24h | 5, 15, 30, 60 | 5 | 289 | 489 |
| 7d | 30, 60, 240 | 60 | 169 | 369 |
| 30d | 240, 1440 | 240 | 181 | 381 |

Require duration / interval + 1 completed bars for both endpoints and 200 preceding bars on desktop. Validate consecutive integer UTC opens ending at the current interval, including the unfinished row for alignment. Drop that row before analysis and label bars by close time. Check positive finite OHLC, low ≤ open and close ≤ high and finite nonnegative base volume throughout the required completed window. A short listing may still have a quote. Never synthesize missing bars. [Kraken OHLC](https://docs.kraken.com/api-reference/market-data/get-ohlc-data) documents up to 720 committed entries plus the open one. The largest desktop request needs 537 completed bars at 7d / 30m.

| Indicator | Reference calculation | Preceding closes for CLI |
|---|---|---:|
| SMA 20 / 50 | Trailing arithmetic mean, overlaid | 19 / 49 |
| EMA 20 | First 20 mean, then previous + (close − previous) × 2/21, overlaid | 200 |
| RSI 14 | Initial mean gains and losses over 14 changes, then Wilder smoothing with weight 1/14. 100 × gain / (gain + loss), flat 50. Lower pane 0–100 | 200 |
| Volume | Base units by candle, direction-colored bars | 0 |
| Volatility 20 | 100 × sample standard deviation of 20 simple returns, variance divisor 19, per bar | 20 |

Use the maximum required warm-up, compute before slicing and represent undefined values as null at IPC. Preserve independent switches. Full-period statistics use the first visible close as change baseline. Exclude its candle from high, low, count and summed volume. Place last close within that range, midpoint if flat. Show latest indicator values even if hidden. Zoom never changes statistics.

Preserve close line and candle bodies/wicks (close ≥ open counts as up), dashed last closed price, synchronized panes, UTC nearest-bar OHLCV inspection and lower-pane close label. Support rectangle zoom, pan, Home, Back, Forward and manual x/y ranges through refresh. PNG captures visible range, overlays, panes, legend, period, interval, UTC and any STALE warning.

Comparison takes the primary and 1–3 distinct watchlist peers. Require identical nonempty validated close grids and finite positive prices. Compute 100 × close / first period close separately per asset. Reject mismatches, never interpolate. Use lines, a 100 reference, indexed hover and legend, and primary USD statistics. Disable indicator and type controls. Restore previous type and flags on single selection.

### Simulator and history

Create and switch independent portfolios. Trim names to a validated length of 1–48 characters and enforce uniqueness. Offer editable 10000 USD and 0.10% defaults. Fees change prospectively. Show held units, available cash, exact public price, commission and signed cash change before explicit confirmation. Include held markets removed from the watchlist. Retain form values on errors and require a second review on changed quote.

Display value, cash, open basis, realized and unrealized P&L and return. Position rows show symbol, units, average, basis, price, value, open P&L and return. Allocation includes nonzero cash, five largest holdings by value and Other for the remainder. Show all positions in the table. Transactions display newest first with UTC time, market, side, units, price, commission, realized P&L and cash after. Export all rows for the selected portfolio in ascending execution ID, including original rate and pair. Preserve UTF-8 CSV, CRLF, minimal quoting, fixed-point strings and ISO 8601 UTC with `+00:00`.

```text
time_utc,symbol,pair,side,units,price,fee_pct,commission,realized,cash_after
```

Record value at creation, after each fill and on accepted refresh batches for all accounts, including failed-price gaps. Reject observations before creation. When any holding lacks a usable quote, show Missing or Stale, keep cash, basis, realized results and individually priced rows, suppress aggregate value, unrealized, return and allocation. Store NULL with reasons and break the line. Never backfill downtime. Model last-price fills only, excluding spread, slippage, liquidity, tax, exchange rules and hypothetical exit fees.

## Limitations and performance evidence

These are source observations and derived bounds. The impact column contains hypotheses to measure. There are no measured claims of speedup.

| Observed mechanism | Possible impact and verification |
|---|---|
| `Fetch.run` serializes chart → catalog → ticker → at most six missing baselines. 1.05 s minimum between request starts, 15 s Requests timeout setting. Default cold path with empty caches and successful calls needs 1 + 1 + 1 + 4 = 7 requests. Earliest last start is 6.30 s after first. Warm same-interval test expects one Ticker. | Slow first prices and switching behind an in-flight call. Record per-stage queue wait, time to first quote and chart, cancellations and shutdown under fixed delays. The bound is arithmetic, not measured network latency. |
| Hourly baselines rotate by last attempt. 100 missing rows need at least 17 cycles at six per cycle without other fills. Per-symbol cache reads open short-lived connections. | Pending changes and disk overhead on large lists. Compare 4 and 100 rows, batch reads, count calls and SQL statements. |
| `Terminal.render` rebuilds changed figures and repeats indicator work in stats. SMA and volatility rescan windows. Unchanged series avoid redraw and crosshair is already a separate overlay. | Profile frame time on all panes, four-market switches and resize before optimizing math. |
| `receive_prices` calls `mark_all` on the GUI thread. Portfolio rendering reloads full trade and valuation lists and redraws charts. At one observation per minute, 1,440 observations per account per uninterrupted day are possible before trades. | UI stalls and growing reads are plausible. Measure input latency, DB size and rows read at 1k and 100k observations with and without lock contention. |
| `load_quotes` can restamp a watch row when a baseline arrives. `check_age` skips busy workers. The ledger uses the original ticker time. Preview arithmetic can run at ambient precision 28 while fills run at 100. | Row and simulator freshness or precision can diverge. Test delayed baseline, quote expiry during confirmation and extreme quantities. Use one timestamp and one arithmetic path. |
| Qt mixin, widgets and window jointly manage state. Snapshot keys overload minutes −1 and 0. JSON cache and ledger share a DB with no schema version. QSettings is separate. | Migration ambiguity, fragile partial failure handling and costly integration tests. Separate disposable cache from durable records logically, version the schema and test imports against copies. |

Record OS, hardware, runtime, dataset, cold/warm state, repetitions, p50/p95, peak memory and failure counts for both clients on equivalent offline replays. Separate exchange delay from local work. No benchmark thresholds are established yet.

## Proposed application boundaries

One desktop app, one local database per OS user and a small Rust library usable by tests without Tauri. Keep the remaining backend components as modules in the application. No server, second runtime, message broker, ORM or separate service per feature.

```text
React workspace ── typed commands ──► Tauri adapters ──► application state
      ▲                                      │               │
      └── snapshots + revisioned changes ─────┘               ├─ pure analytics and ledger
      │                                                      ├─ SQLite worker → local file
      └─ chart adapter → Lightweight Charts                   └─ Tokio → public Kraken REST + WS v2
```

| Boundary | Ownership and contracts |
|---|---|
| Rust domain | Typed market ID, UTC seconds, price, quantity, fee, cash, basis and trade side. Deterministic validation, indicators, comparison grids, preview, fill, valuation and allocation. Accept explicit clock values and snapshots. No I/O. |
| Kraken adapters | One reused Reqwest client, one public WebSocket connection via tokio-tungstenite. Serde wire types stay here. Validate payloads, limits, symbols and timestamps before constructing domain values. Only the adapter knows exchange aliases. |
| Application | Tokio tasks on Tauri's runtime coordinate refresh, subscriptions, rate budget and expiry. State includes active selection generation, watch revision, immutable quote batch and per-account revision. Orchestrate domain and storage, publish accepted changes after successful writes. |
| Storage and export | rusqlite on a dedicated blocking thread behind a bounded queue and reply channels. Own connections, transactions, migrations and paging. Stream a consistent CSV read off the UI thread. A cache failure may degrade to memory. A ledger failure must abort the mutation. |
| Desktop boundary | Narrow [Tauri commands and channels](https://v2.tauri.app/develop/calling-rust/) for bootstrap, edit watch, select chart, refresh, set preferences, create portfolio, set fee, preview, confirm, read history and export. Validate inputs in Rust. Separate Serde DTOs from DB rows. |
| React + TypeScript | Shell and feature components for discovery/watchlist, chart/inspector, portfolio, history and dialogs. A typed IPC client and small feature reducers hold latest snapshots, pending requests and UI state. Keep form inputs as strings. Use Tailwind tokens and native controls. Avoid global state packages unless profiling or shared state complexity justifies one. |
| Chart adapter | Own one imperative chart instance per mounted chart, series and pane handles, resize observer and viewport history. Reuse series on changes, remove listeners and dispose on unmount. Keep pointer motion local. Use SVG for sparklines and allocation. |

### Data flow and failure policy

1. **Open.** Migrate the v2 file, restore validated preferences, watch order and selected portfolio, then show dated cache before networking. Establish a channel with an initial revisioned snapshot. Apply subsequent changes in order. Discard old revisions, resnapshot on gaps or reload. Encode opaque IDs and exact amounts as strings, dates as UTC epoch seconds, analytical series as finite numbers or null.
2. **Resolve markets.** Keep internal ID, v0.9 pair, display symbol, REST key and alias, and WS v2 symbol separately. Join [AssetPairs](https://docs.kraken.com/api-reference/market-data/get-tradable-asset-pairs) to the [v2 instrument directory](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/instrument) with explicit mappings, including BTC/USD. Keep unmatched valid REST markets REST-only. Never strip X/Z mechanically. Refresh the directory after 24 hours, mark dated fallback stale, filter locally.
3. **Schedule REST.** Prioritize one [Ticker](https://docs.kraken.com/api-reference/market-data/get-ticker-information) for all watched and held pairs, then selected OHLC, directory if due, then at most six missing hourly histories, oldest attempt first. Preserve 1.05 s minimum between starts as a conservative app policy, one in flight and 15 s request deadline. Use monotonic time and asynchronous waits. Coalesce identical requests, skip busy ticks, replace superseded chart work and guard results by selection generation. Quote acceptance is independent of chart selection. Never hold a lock across network waits.
4. **Validate and cache.** Keep one timestamp per ticker receipt. Preserve decimal text. An accepted missing/failed quote invalidates that market for fills immediately, retaining an older display price as stale. Check both HTTP status and Kraken error arrays. Reuse validated history per pair and interval through its current UTC bucket. Manual refresh bypasses reuse. Store at most 721 rows per key, revalidate against receipt time on fallback, expire at the next close boundary. Retry an interval rollover once within budget. Keep a bounded memory cache, initially 24 chart selections as in Python. Never update quote age on baseline completion. Sort, indicator and style changes require no network.
5. **Stream after REST parity.** Use only `wss://ws.kraken.com/v2` and public [ticker](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/ticker) and instrument subscriptions. Diff watched and held sets, validate acknowledgements, process snapshot before deltas, reject old connection generations and ignore unsubscribed symbols. Decode numeric tokens losslessly before conversion. Batch latest display values per symbol at most every 100 ms. Heartbeats indicate connection health only. Bound buffers and request a new snapshot on loss. Follow [Kraken reconnection guidance](https://docs.kraken.com/exchange/guides/websockets/introduction) with jittered backoff, at least 5 s during extended outages, capped at 60 s. Reconcile over REST and resubscribe on reconnect.
6. **Keep simulation reproducible.** Proposed default uses the REST quote batch for preview, fills and marks. WS ticks enhance the Markets display only. Label the simulator's separate reference price and time and provide Refresh. No per-tick observations. Preserve 60 s auto and manual refresh. Auto off pauses polling and streaming while expiry continues. A disconnected stream falls back to REST. Restored cache never authorizes a fill.
7. **Recover.** Return stable codes with affected resource, safe message and retry time or action. Differentiate invalid input, changed preview, expired quote, unsupported pair, incomplete history, offline, throttle, storage busy/corrupt and export failure. For 429 honor Retry-After with a 15 s floor and 60 s fallback. Cool down on exchange throttling. Retry transient reads with a bounded delay, never automatically resubmit a fill. On close stop new work, cancel network tasks, unsubscribe and finish or roll back pending writes. On wake recheck expiry before enabling actions.

**Trust boundary.** Bundle local UI assets, restrict Tauri capabilities and production content policy, allow only fixed public Kraken destinations from Rust and reject off-host redirects. No generic URL, shell, SQL or filesystem bridge. Select output via native dialog, validate extension and size, confirm overwrite and use a temporary sibling file before replacing. Do not log portfolio contents. Use a fixed external attribution link without allowing remote pages into the app webview.

### SQLite and transition

Use a distinct v2 application data directory. Enable foreign keys per connection, a bounded busy timeout and transactional schema changes tracked by `user_version`. Reject unknown newer schemas. Start with one serialized writer. Add WAL and a separate reader only if long exports or measured contention require it.

| Data | Proposed organization |
|---|---|
| Durable workspace | `watch(position, symbol, pair)` with unique nonempty order enforced by the edit transaction. Validated versioned preferences for stable IDs, layout ratios and window bounds. Clamp restored geometry to available displays. |
| Durable simulator | `portfolios` with unique name, created, initial, cash, realized, fee and revision. `positions` keyed by portfolio and pair. Append-only `trades` with per-fill fee, realized delta, cash after and unique confirmation ID. `valuations` with nullable total and issue. Preserve ID ordering, UTC seconds, foreign keys and indexes on (portfolio, id). |
| Disposable cache | Separate directory, quotes and candle snapshots with explicit key, format version and received time. Discard corrupt entries independently. Bound inactive history by least-recent use. Never evict trades or observations with cache data. |

All ledger amounts are plain decimal TEXT. Do arithmetic and numeric ordering in Rust. Page transactions by ID. Query valuation windows by time with ID as tie-breaker. Keep all observations, including identical timestamps. For plotting, segment at gaps and collapse coincident values within each segment to the last ID, with details available on inspection. Never bridge a missing observation.

**Proposed opt-in import.** Qt uses `QStandardPaths.AppLocalDataLocation/markets.sqlite3` and separate `QSettings("CryptoTerminal", "Desktop")`. Let the user select the legacy file with v0.9 closed. Open read-only, take a consistent SQLite backup, verify schema, integrity, IDs, foreign keys, decimals and pair identities. Import watch order and all four ledger tables into an empty staging DB in one transaction. Preserve exact strings, IDs, timestamps, NULL gaps and original pair labels. Reconcile counts, replay fills with stored prices and fee rates, compare balances and per-account CSV. Past marks cannot be reconstructed from current prices. Compare them row for row. Abort on discrepancies and report the affected rows. Publish only verified data, refuse duplicate imports or silent merges, and leave the source untouched. Rebuild disposable caches and use defaults for Qt-specific layout. Back up v2 before upgrades. Rollback reopens the prior file with its matching app. Independent simulations do not sync.

## Accounting parity gate

`portfolio.Ledger.connection` sets **100 significant digits**. The tested Python environment uses ROUND_HALF_EVEN. Partial sales additionally quantize released cost to **40 fractional places**. A [rust_decimal Decimal](https://docs.rs/rust_decimal/latest/rust_decimal/struct.Decimal.html) permits scale up to 28. Even a single legal quantity × price may require 30 places before fees. Use an arbitrary-precision decimal candidate such as [BigDecimal](https://docs.rs/crate/bigdecimal/latest) behind a small domain wrapper. Prove rounding with fixtures before accepting it. Set precision and rounding explicitly at each Python operation, including division before quantization. Use integer quotient/remainder for exact half-even decisions if the library cannot guarantee them. Preserve scale for CSV and fixed-point storage. Never pass money through f64, SQLite REAL or JS Number.

| Rule | Required behavior |
|---|---|
| Input | Match `amount` after decimal parsing, including exponent and trailing zeros. Reject booleans, floats, nonfinite values, adjusted exponent above 15 and excess scale. Capital and quantity positive with ≤12 fractional places, price positive with ≤18, fee 0 ≤ rate < 100 with ≤6. Test scientific notation and signed zero. Side BUY or SELL, uppercase ASCII alphanumeric symbol and pair, validated against available markets. |
| Freshness | Use integer seconds since retrieval. Require noncached current-session price and 0 ≤ now − received ≤ 90. Missing, invalidated, future or expired target blocks the fill. Another stale holding creates a valuation gap but does not block a properly priced target. |
| Gross and fee | G = quantity × price. F = G × fee_pct / 100. No rounding to cents. Persist the fee rate used. |
| Buy | Cash becomes (cash − G) − F. Reject negative result. Add quantity and (in order) G then F to open basis. Realized delta is zero. Average cost = remaining basis / remaining units. |
| Sell | Reject excess quantity. For a partial sale release round-half-even at 10⁻⁴⁰ of (basis × sold / held). For a final sale release all remaining basis and delete the position. Cash becomes (cash + G) − F. Add (G − F) − released to realized. |
| Mark | Value = cash + sum(units × price). Unrealized = sum(marked positions) − sum(basis). Return = (value − initial) × 100 / initial. Position return uses its own remaining basis. Match Python symbol iteration order. Separate UI formatting and derived averages from stored amounts. |

**Confirmation protocol.** Compute preview in Rust using the fill calculation. Bind a one-use preview ID to account revision, pair, side, quantity, fee and quote revision including receipt time. Serialize quote replacement and confirmation. Acquire `BEGIN IMMEDIATE` before rereading balances, checking revision and sampling the clock. Reject expired or superseded previews with a refreshed review, even for an equal price with a new receipt time. Commit cash, realized, position mutation, trade and observation together. Return the committed result for a duplicate confirmation ID. Roll back the entire operation on late error. Record all-account refresh observations in one transaction. Never accept a client-supplied fill price or clock.

**Differential testing.** Use unchanged Python 3.14.10 `Ledger`, an injected clock, temporary SQLite and exact quote strings. Generate versioned input sequences and expected results after every step, including rejected actions, trade rows, positions, issues, marks and exact CSV bytes. Run identical sequences in Rust offline. Compare decimal values exactly, serialized fields byte-for-byte, and errors by category. Separate presentation assertions for Python's ambient 28-digit display calculations. Never apply an epsilon to the ledger. For analytical floats only, start with absolute/relative tolerance 10⁻¹⁰, exact grids and identical undefined indices.

- Reference case from `test_weighted_average_and_partial_sale` with 10000 and 1% fee. Buy 2 at 100 and 1 at 130. Basis 333.30, average 111.10. Sell 1 at 150. Cash 9815.20, basis 222.20, realized 37.40, unrealized 77.80, total 10115.20 and return 1.152%. Sell remaining 2 at 90. Realized −6.60, cash 9993.40 and no position.
- Additional observed Python replay at zero fee with 10000. Buy 0.1 at 0.1 and 0.2 at 0.2, sell 0.1 at 0.2. Remaining cost `0.0333333333333333333333333333333333333333`, realized `0.0033333333333333333333333333333333333333`, cash 9999.97. Assert intermediate values as well as final liquidation.
- Extend all 11 ledger tests with precision boundaries, rounding ties, fee changes, 90/91 s, future/cached prices, missing other holdings, repeat confirmations, concurrent overspend, late failure, clock reversal and restart. Add fixed-seed mixed sequences. Check nonnegative cash and holdings, no residual basis after close, unchanged state on rejection, and value − initial = realized + unrealized for fully marked exact cases.

## Original desktop design

Use a quiet graphite workspace with an aligned price column and a narrow, persistent freshness strip. Distinguish the moving last trade from the completed close. Keep the simulator visually separate. Develop the layout from these workflows using original typography, spacing and controls.

```text
Crypto Terminal 2.0    Markets   Portfolio           Auto 60 s   Refresh
────────────────────────────────────────────────────────────────────────
Find USD market       BTC / USD    Last trade     Closed price · UTC
Watchlist   Sort      24h   5m   Line   Indicators   Compare   Save PNG
                      ┌────────────────────────────────┬───────────────┐
BTC   price   ±%      │ OHLCV at cursor                │ Period range  │
      sparkline       │ Price and overlays             │ Low → High    │
ETH   price   ±%      │                                │ Volume · Bars │
      sparkline       │ Aligned lower panes            │ Indicators    │
                      └────────────────────────────────┴───────────────┘
Kraken spot USD      Quotes · age      Chart · as of      Chart credits
```

- **Frame.** At 1440 × 900 use a 52 px header, 28 px status strip, 288 px watch rail, flexible center and 240 px inspector with draggable dividers. Below 1200 px move stats to a drawer. Below 960 px collapse watchlist to a searchable overlay. Keep keyboard access and scroll tables locally. Preserve manual viewport history in the chart adapter. Prototype rectangle selection, vertical scale restore and multi-pane navigation early.
- **Typography and color.** 4 px grid, 12–16 px gutters, system sans at 14 px, tabular figures, 22 px primary numbers. Canvas #0D1218, surface #151D26, rules #304050, text #E6EDF5, secondary #A5B6C7, focus #80CFFF, up #50D6AD, down #FF8790, stale #F1C06A. Pair color with signs, distinct line styles, text and icons. Test contrast, zoom, reduced motion and visible focus on both webviews.
- **Portfolio.** Persistent “Simulation only · Virtual USD” label, account switcher and New, Fee, Export CSV and Simulate actions. Six metrics wrap into two rows. Value history occupies two thirds beside labeled allocation bars. Below, Positions and Transactions share a keyboard-navigable table. Show exact amounts on focus. A review dialog shows quote source and age, changes, cash impact and held units. Disable confirmation while pending. Explain stale data beside the affected action. Offer Refresh or Cancel and retain typed values.
- **States.** Empty portfolio offers creation. Initial loading reserves panel size. Stale data stays dated with a warning. Missing totals use an em dash with reason. A chart without history offers retry and disables export. Use a screen-reader summary and keyboard candle inspection. Announce connection changes without announcing every tick.
- **Shortcuts in Markets.** Ctrl+K and Enter search/add, Ctrl+Delete removes, Alt+Up/Down reorder, Ctrl+M compares, F5 refreshes, Ctrl+S saves PNG, Ctrl+I opens indicators, Ctrl+B toggles stats and Ctrl+0 resets view. Scope keys away from text editing and modal dialogs.
- **PNG.** Composite the [Lightweight Charts screenshot](https://tradingview.github.io/lightweight-charts/docs/api/interfaces/IChartApi) with title, visible legends, UTC interval, attribution and stale status on an export canvas. Verify all panes and viewport at multiple DPI settings. Do not assume HTML overlays are included.
