# M4 verification report — transaction history and CSV export

25 December 2026 · `v2-rust` · [Roadmap](v2-roadmap.md) · [Architecture](v2-architecture.md#simulator-and-history) · [M3 report](v2-m3-report.md)

**M4 passed on Windows x64.** All 16 CSV exports matched the Python v0.9 ledger byte for byte. Debug and release each passed 68 Rust tests, including the 57 tests from the clean baseline at `092c91c`. All 65 Python tests passed with the pinned requirements.

## History API

`SqliteSimulation::trade_page(account, cursor, limit)` returns a `TradePage` with newest-first `HistoryTrade` records. Each record contains the execution ID, UTC Unix seconds and exact historical `Fill`, including the original pair and fee. Pass `None` for the first page and the returned `next_cursor` for the next. An empty history returns an empty page with no cursor. An unknown portfolio returns `SimulationError::UnknownAccount` through `StorageError`.

The page size range is 1–1,000. The opaque cursor binds the portfolio to the last returned ID. Using it with a different portfolio returns `InvalidCursor`. The query seeks below that ID using the existing unique index on `(portfolio_id, id)`. One extra row determines whether another page exists. Each request reads at most the requested size plus one trade, even deep into a history. A newly appended trade appears on a fresh first page. Existing cursors continue toward older IDs.

The page and export queries check portfolio existence and read the selected portfolio's trades in a single transaction. They share the fixed-point decoder used for confirmation retries. The existing `trades` method still returns full, ascending confirmation and valuation records for reconciliation. SQLite query plan checks showed indexed searches for both the bounded ID range and the ascending portfolio scan.

## CSV contract

`SqliteSimulation::export_csv(account, path)` returns the number of exported fills. It streams one consistent snapshot in ascending execution ID through a buffered writer. Empty portfolios produce the header alone.

```text
time_utc,symbol,pair,side,units,price,fee_pct,commission,realized,cash_after
```

The file uses UTF-8 without a BOM and CRLF after every record. Fields containing commas, quotes, carriage returns or line feeds are quoted, with embedded quotes doubled. Fixed-point decimal formatting preserves scale and signed zero. SQLite formats Unix seconds in UTC with an explicit `+00:00` suffix. Out-of-range timestamps and malformed amounts terminate the export with a typed error.

The writer creates a unique temporary file beside the destination, flushes and syncs it, commits the read transaction and renames the file into place. A failed operation attempts to remove the temporary file. The adapter rejects the active database as an export destination. Filesystem failures return `StorageError::Export` with the underlying I/O error.

## Acceptance evidence

| Case | Result |
|---|---|
| Same-second executions | Six interleaved buys produced IDs 6, 5, 3, 1 for the first portfolio and 4, 2 for the second. Exports followed the reverse order within each portfolio. A cursor survived reopening the database. |
| Pagination boundaries | Checked single-row pages, exact multiples, short final pages, empty history, invalid sizes, cross-portfolio cursors and the maximum SQLite integer ID. An intervening append left the remaining IDs unchanged. |
| Precision | Twelve valid M1 scenarios replayed 70 successful fills, including negative realized P&L, 40-place partial sales, fee changes, trailing zeros, signed zero and a commission of 10⁻³⁸. Every paged fill matched the corresponding full record. |
| CSV bytes | The twelve scenario exports, two interleaved account exports, empty export and escaping case all matched `Ledger.export`. The escaping case uses synthetic stored text with Unicode, commas, quotes, CR, LF and CRLF. Normal market validation continues to require uppercase ASCII letters and digits. |
| UTC ordering | A backward clock jump preserved execution order. Checked leap day, the second before the Unix epoch, the epoch and the last second of year 9999. |
| Failed saves | Missing parent, directory destination, active database path, short write, malformed late decimal and invalid late timestamp returned errors. Existing exports survived failed replacement and late decoding errors. |
| Large dataset | A synthetic SQLite fixture interleaved 100,000 rows across two portfolios. Pages of 997 returned all 50,000 selected IDs once in descending order. The streamed CSV contained exactly those 50,000 rows in ascending order. |

## Validation

Windows x64 MSVC, Rust and Cargo 1.100.1, CPython 3.14.10. The 23 pinned Python packages were installed in the ignored `accounting/target/python-tests` directory for regression testing.

| Check | Result |
|---|---|
| Cargo formatting and format check | Passed |
| Clippy, all targets with warnings denied | Passed |
| Rust debug | 68 passed, 0 failed, 0 ignored |
| Rust release | 68 passed, 0 failed, 0 ignored |
| Python unittest discovery | 65 passed, 0 failed |
| M1 reference check | 23 cases, 120 steps, 70 fills, 46 rejections, identical fixture |
| M4 reference check | 16 identical exports |

Each Rust profile ran eight unit tests, nine accounting tests, one fixture replay, 25 simulation tests and 25 storage tests. M4 added one unit test and ten storage tests. Both profiles had zero doctests. Python discovery covered eight CLI tests, 13 chart tests, seven indicator tests, six market tests, 20 desktop tests and 11 ledger tests.

### Reproduce from the repository root

Use CPython 3.14.10 with `requirements.txt` installed in an isolated environment. The Rust suite uses the saved fixtures offline.

```text
python -B -m unittest discover -q
python -B accounting/tests/generate_reference.py --check
python -B accounting/tests/generate_csv_reference.py --check
cargo fmt --manifest-path accounting/Cargo.toml
cargo fmt --manifest-path accounting/Cargo.toml --check
cargo clippy --manifest-path accounting/Cargo.toml --offline --locked --all-targets -- -D warnings
cargo test --manifest-path accounting/Cargo.toml --offline --locked
cargo test --manifest-path accounting/Cargo.toml --offline --locked --release
```

## Modified files

| File | Change |
|---|---|
| [accounting/src/lib.rs](../accounting/src/lib.rs), [accounting/src/simulation.rs](../accounting/src/simulation.rs) | Public history types and page size limit. |
| [accounting/src/simulation/storage.rs](../accounting/src/simulation/storage.rs) | Shared fill decoder, typed errors and reconciliation API documentation. |
| [accounting/src/simulation/storage/history.rs](../accounting/src/simulation/storage/history.rs) | Indexed paging, CSV output, file publication and short-write test. |
| [accounting/tests/storage.rs](../accounting/tests/storage.rs), [accounting/tests/storage/history.rs](../accounting/tests/storage/history.rs) | Storage test registration and ten integration tests. |
| [accounting/tests/generate_csv_reference.py](../accounting/tests/generate_csv_reference.py), [accounting/tests/csv_reference.json](../accounting/tests/csv_reference.json) | Pinned Python oracle and byte-exact UTF-8 exports encoded as JSON strings. |
| [docs/v2-roadmap.md](v2-roadmap.md), [docs/v2-m4-report.md](v2-m4-report.md) | Milestone status and verification record. |

## Limits

The synchronous adapter uses the existing SQLite rollback journal. A long export can delay a competing writer's commit. Cursors are scoped to one database. The test dataset establishes correctness at 100,000 rows. Native Linux execution, performance budgets, desktop save dialogs and crash recovery remain unverified. A process interruption can leave a temporary file behind.

The Python application, existing accounting fixtures, SQLite schema and Rust dependency graph are unchanged. M4 covers virtual simulation only. M5 remains pending. No commit or push was performed.
