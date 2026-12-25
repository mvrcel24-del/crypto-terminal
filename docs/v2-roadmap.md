# Crypto Terminal 2.0 migration roadmap

M4 complete · 25 December 2026 · [Audit, parity rules and design](v2-architecture.md) · [M1 verification report](v2-m1-report.md) · [M2 verification report](v2-m2-report.md) · [M3 verification report](v2-m3-report.md) · [M4 verification report](v2-m4-report.md)

**M1 passed on Windows x64.** The [standalone Rust crate](../accounting/Cargo.toml) matched the v0.9 reference for 23 scenarios, including 120 post-creation operations. Both debug and release passed 12 Rust tests. The comparison covers intermediate values, decimal scale and rejection categories. See the [report](v2-m1-report.md) for reproduction and limits.

**M2 passed on Windows x64.** The in-memory simulation service adds preview confirmation, allocation and observation lifecycle. Its report records 34 passing tests. The committed M1/M2 baseline expanded to 41 tests before M3. Python fixture regeneration still matches all 23 scenarios.

**M3 passed on Windows x64.** The SQLite simulation adapter persists exact ledger amounts, account and confirmation identifiers, trades and valuation observations. Both debug and release pass 57 Rust tests, including all 41 prior tests. Reopening two accounts reconciles every ledger row, competing buys commit once, injected final valuation errors roll back the fill, and repeated confirmation IDs return the original result across restart. Native Arch Linux execution remains pending.

**M4 passed on Windows x64.** Portfolio history uses execution IDs for newest-first paging and oldest-first CSV export. All 16 Python reference exports matched byte for byte. Debug and release each passed 68 Rust tests, including 11 new M4 tests. All 65 Python tests passed with the pinned environment. M5 is pending.

Keep v0.9 runnable throughout, use isolated v2 files and temporary test databases, and protect the original Python code, user database and `main`.

## Milestones and acceptance

Each row delivers one reviewable outcome. Dependencies identify what must exist first. Tests use synthetic public data and injected clocks unless explicitly marked as a platform check. Do not require exchange access in normal tests.

| ID | Depends on | Deliverable | Independent acceptance test |
|---|---|---|---|
| M1 ✓ | — | Python reference fixtures and pure Rust accounting, including fees, position basis, partial and full sales, valuation, returns and quote validity | Passed the worked sequences, mixed markets and boundary cases below. Zero fixture differences. |
| M2 ✓ | M1 | Simulation preview, confirmation, allocation and observation lifecycle | Passed revision changes, quote expiry, duplicate confirmation, allocation, gaps, pre-creation clock reversal and 240 fixed-seed mixed operations with final liquidation. |
| M3 ✓ | M2 | SQLite schema, transactions and restart | Passed row-for-row restart reconciliation, competing 6000 buys against 10000 with one commit, complete rollback on final valuation failure, and duplicate confirmations during concurrent calls and after restart. |
| M4 ✓ | M3 | CSV and transaction paging | Passed same-second ordering in both directions, isolated accounts, empty history, exact tiny amounts, paging across 100,000 interleaved rows and failed saves. All 16 Python CSV exports matched. |
| M5 | M4 | Optional legacy import into a separate file | Migrate a synthetic v0.9 DB, reconcile IDs, positions, balances, gaps and CSV, and verify source bytes unchanged. Refuse duplicates, damaged rows and unsupported schemas. Test interrupted import and rollback. |
| M6 | Platform checks | Minimal Tauri 2 shell with React, TypeScript, Tailwind and fixture-backed IPC | Launch on native Windows and Linux. Verify typed success/error replies, reconnect to a fresh snapshot after reload, close during work, and deny unrelated file and network access. |
| M7 | M6 | Chart feasibility test with local fixtures | On both webviews demonstrate linked panes, UTC labels, rectangle zoom, vertical and horizontal range restore, Back/Forward, high-DPI PNG and visible attribution. Resolve library gaps before expanding controls. |
| M8 | M3 | Public REST adapter and scheduler | Replay AssetPairs, Ticker and OHLC. Reject malformed, private, ambiguous and non-USD inputs. Assert alias mapping, decimal text, timeout, 429/Retry-After, pacing, single in-flight work and superseded selections. |
| M9 | M8 | Market cache, watch service and rolling baselines | Warm refresh uses one Ticker and no OHLC with current catalog and history. For 100 missing baselines fetch at most six and rotate next cycle. Preserve original quote age, invalidate missing pairs, keep removed holdings and reject corrupt caches. |
| M10 | M6, M9 | Discovery and persistent watchlist | Add by keyboard and click, exclude duplicates, keep one asset, sort both ways with missing last, restore manual order and preferences. Check 24-hour catalog expiry, sparkline, pending, stale, offline restart, retry and disabled auto. |
| M11 | M7, M10 | Line and candle workspace | Cover all nine range/interval combinations. Reject unfinished data in analytics, short history, gaps and invalid warm-up. Verify hover, zoom persistence, latest close, statistics and stale PNG. |
| M12 | M11 | Six indicators and statistics | Match Python seeds, first valid index, flat RSI, sample deviation and overflow. Toggle all panes without network calls. Verify full-period stats exclude the baseline candle. |
| M13 | M12 | Comparison | Test two through four series, duplicates, zero closes, misaligned grids, indexed hover, stable baseline through zoom, primary USD stats and return to previous single view. Export the comparison. |
| M14 | M3, M10 | Portfolio creation, fee editing and simulated fills | Verify isolated accounts, watchlist plus holdings, confirmation review, expiry at 91 s, refresh while open, changed fee, double-click and cancel. No client-supplied execution price. |
| M15 | M4, M14 | Positions, transactions, performance and allocation | Reconcile all six metrics and CSV to Python. Verify top five plus Other and cash, account switching, missing marks, coincident times, NULL breaks, empty state and restart. |
| M16 | M9, M10, M15 | Public WebSocket v2 ticker enhancements | Replay subscribe, rejection, snapshot, burst, silent connection, disconnect, late old packets, reconnect and REST fallback. Verify no per-tick valuations, no stream-only fills, and no active feed while auto is off. |
| M17 | M5, M13, M15, M16 | Cross-platform release candidate | Pass platform, parity, performance, data recovery and license checks below. Exercise a clean install and a prior-data upgrade on each chosen target before release approval. |

### M1 regression gate

1. Run `test_portfolio.py` against unchanged `portfolio.py` with CPython 3.14.10. The [fixture generator](../accounting/tests/generate_reference.py) uses a fixed clock, temporary database and exact quote strings. Run with `--check` to verify the saved reference without changing it.
2. Run the [Rust replay](../accounting/tests/parity.rs) against the saved inputs and expected results. Keep 100 significant digits, operation order, half-even ties, 40-place partial release, final residual release and plain-scale formatting. Python remains a test oracle only.
3. Exercise the weighted purchase and fractional-sale examples in the [accounting gate](v2-architecture.md#accounting-parity-gate). Include a 12-place quantity with an 18-place price and a six-place rate, just-enough cash, one unit beyond each precision limit, an insufficient-fee case, oversell and rejected zero. Test the rounding function at midpoint with both odd and even retained digits.
4. Require **zero unexplained differences** in successful intermediate values, rejection categories or serialized amounts. Report the first failing step and field. Review fixture changes against the reference separately from implementation changes. If a candidate decimal library fails, resolve that choice before proceeding. No tolerance or rounding to a display value.

### Broader verification and rollback

- **Behavior.** M4 established a 65-test Python offline baseline with the pinned environment, including offscreen Qt. Map `test_main` and `test_charts` to M8/M11 and Python CLI regression, `test_markets` to M8–M10/M13, `test_indicators` to M12, `test_portfolio` to M1–M5, and `test_desktop` to M6–M7 and M10–M15. Add coverage for preview replacement, channel loss, import and shutdown. Test visible behavior across renderers, not Matplotlib internals.
- **Performance.** Repeat identical cold/warm datasets, delayed responses, four-series comparison, 100 markets and large history loads on each OS. Capture time to first usable quote/chart, p50/p95 input latency, peak memory, request counts and DB growth. Record the baseline before setting release budgets. Fail deterministic regressions such as redundant fetches, unbounded queues, obsolete results or duplicate observations. Investigate p95 changes with a trace.
- **Desktop.** Verify keyboard-only workflows, screen-reader labels, reduced motion, narrow windows, 1920 × 1080 and 2560 × 1440, scaling from 100–200%, monitor removal, sleep/wake, system time jumps, stale states, native save dialogs and cancellation. Verify file contents after export on both systems.
- **Recovery.** Test locked and read-only files, interrupted writes, corrupt cache, newer schema and insufficient disk space. Keep the prior app and DB available. A failed upgrade restores the prior v2 backup. A return to Python opens its untouched original state. Export v2-only trades separately before a user switches back. No dual writes.
- **Scope.** Check the release bundle for public-only endpoint allowlists, local UI assets, restricted capabilities, third-party notices and absence of secrets. Any optional live smoke test uses only public market data, with no dependency on a fixed price or a particular market being active.

## Development prerequisites

Checked against [Tauri 2 prerequisites](https://v2.tauri.app/start/prerequisites/). These are environment findings and future checks. No application was built or linked.

| Target | Observed on 23 December 2026 | Remaining acceptance |
|---|---|---|
| Shared | Rustup active stable `x86_64-pc-windows-msvc`, rustc and Cargo 1.100.1, Node 22.24.0 and npm 10.9.9 reported versions. Rustup warned about canonicalizing the home path but reported the toolchain. | Choose one supported Node LTS compatible with selected frontend tools, pin tool versions and lockfiles in implementation. Verify Rust stable minimums, writable caches and a clean build on both platforms. Prefer project-local tooling. |
| Windows x64 | OS build 26300. Visual Studio Build Tools 18 with VC x86/x64 component reported by vswhere. MSVC 14.52.37025 x64 compiler and linker files, Windows SDK 10.0.26100.0 headers directory and kernel32.lib, and WebView2 executables including 159.0.4402.78 found. | Verify Desktop development with C++ through a native link and launch test. Check WebView2 on clean targets. If choosing MSI, verify VBScript support per Tauri. Installer and signing readiness remain untested. |
| Linux x64 | WSL reports it is not installed. No native Linux build host was verified. Prerequisites reviewed from upstream documentation only. | Proposed first target is a Debian/Ubuntu desktop with WebKitGTK 4.1. Verify native stable Rust, Cargo, Node/npm, C/C++ toolchain, pkg-config, GTK 3 and WebKitGTK. Run build, launch, file-dialog, rendering and package tests on the oldest supported distribution and a current one. |

For a Debian-family development image, verify `libwebkit2gtk-4.1-dev`, `build-essential`, `curl`, `wget`, `file`, `libxdo-dev`, `libssl-dev`, `libayatana-appindicator3-dev` and `librsvg2-dev` against the [distribution checklist](https://v2.tauri.app/start/prerequisites/#linux). Confirm `pkg-config --modversion webkit2gtk-4.1 gtk+-3.0`, system fonts, a graphical session and local file permissions. Check the SQLite linking choice on both platforms. Bundled SQLite simplifies version consistency and moves patch responsibility into releases. System linking requires compatible development headers and runtime versions.

## Dependency and licensing review

The [M3 lockfile](../accounting/Cargo.lock) resolves the standalone accounting crate, including rusqlite 0.44.0 and bundled SQLite 3.55.0. The direct dependency licenses were checked against Cargo metadata. The remaining entries are upstream screening for the future desktop application. Validate exact releases, feature flags, generated assets, build tools, transitive libraries and redistributed native runtimes before shipping.

| Candidate and purpose | Upstream license evidence and action |
|---|---|
| [Tauri core](https://raw.githubusercontent.com/tauri-apps/tauri/dev/Cargo.toml), [JS API](https://raw.githubusercontent.com/tauri-apps/tauri/dev/packages/api/package.json) and optional [official dialog plugin](https://raw.githubusercontent.com/tauri-apps/plugins-workspace/v2/Cargo.toml) | Apache-2.0 OR MIT. Select and record the applicable option per package. Limit plugin scope to native file selection. |
| [Tokio](https://docs.rs/crate/tokio/latest), [tokio-tungstenite](https://raw.githubusercontent.com/snapview/tokio-tungstenite/master/Cargo.toml), [rusqlite](https://docs.rs/crate/rusqlite/latest) | MIT. Enable only needed async, WebSocket and SQLite features. Review the selected TLS backend and native linkage separately. |
| [Serde](https://raw.githubusercontent.com/serde-rs/serde/master/serde/Cargo.toml), [serde_json](https://raw.githubusercontent.com/serde-rs/json/master/Cargo.toml), [Reqwest](https://raw.githubusercontent.com/seanmonstar/reqwest/master/Cargo.toml), [num-bigint](https://docs.rs/crate/num-bigint/0.4.8) | MIT OR Apache-2.0. M1 uses num-bigint for decimal coefficients and serde_json only in tests. Future market-data parsing must preserve decimal text. |
| [SQLite engine](https://www.sqlite.org/copyright.html) | Public domain dedication for the deliverable engine. Record provenance separately from the Rust wrapper. |
| [React](https://github.com/facebook/react), [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss), proposed [Vite](https://github.com/vitejs/vite), [TypeScript](https://github.com/microsoft/TypeScript) | MIT for React, Tailwind and Vite. TypeScript uses Apache-2.0. Distinguish build-only tools from bundled code. Use system fonts. |
| [Lightweight Charts](https://github.com/tradingview/lightweight-charts#license) | Apache-2.0. Treat upstream's creator attribution instructions as a release requirement. Copy the pinned release [NOTICE](https://raw.githubusercontent.com/tradingview/lightweight-charts/master/NOTICE) into accessible chart credits, keep a [TradingView link](https://www.tradingview.com/) visible, include notices in distribution and credit PNGs. Verify in M7 and M17. |
| Optional [csv](https://docs.rs/crate/csv/latest) and [time](https://docs.rs/crate/time/latest) | CSV offers MIT or Unlicense. Time offers MIT or Apache-2.0. Introduce only for proven CSV and UTC formatting needs. |

**Release checklist.** Inventory the locked Rust and npm graphs per platform and compare them with actual packaged files. Preserve copyright and permission text for [MIT](https://opensource.org/license/mit). For [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0), include license and applicable notices, retain attribution and mark modified upstream files. Inspect platform-specific redistribution terms for WebView2, GTK/WebKit, installer components and TLS dependencies. Resolve missing or conflicting licenses before distribution. The Python dependencies remain outside the v2 runtime. A future bundled Python distribution would need its own review.

No project LICENSE is tracked. Confirm ownership and distribution terms for application code and artwork before release. Separately review Kraken market-data terms for the intended distribution, caching and exports. Public API availability alone does not establish redistribution terms. This review does not certify release compliance.

## Open decisions

| Decision | Working recommendation | Resolve by |
|---|---|---|
| Must v2 ship a native CLI and headless charts? | Preserve the Python CLI throughout and focus the initial release on desktop parity. | Before defining release scope |
| Which v0.9 state should transfer? | Offer one-time verified import of watchlist and durable ledger data. Rebuild cache and reset Qt-only layout. Avoid live sharing or merge. | M5 |
| Which OS versions, installer formats and signing arrangements are supported? | Start Windows x64 and a named Debian/Ubuntu x64 baseline. Choose one package format per OS and test a clean machine. | M6 for OS baseline, M17 for packaging |
| Can streaming prices authorize simulations? | Keep REST as the explicit simulator reference and WS as a labeled display enhancement. A policy change needs new freshness and confirmation tests. | M14 |
| Which license and market-data usage terms govern release? | Confirm with the project owner and review pinned dependencies and distribution rights. | Before external distribution |

The decisions above remain open after M4. M5 has not started.
