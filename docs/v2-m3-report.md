# M3 verification report — SQLite persistence and transactions

23 December 2026 · `v2-rust` · [Roadmap](v2-roadmap.md) · [Architecture](v2-architecture.md#sqlite-and-transition) · [M2 report](v2-m2-report.md)

**Result.** M3 passes all four documented acceptance tests. The SQLite adapter persists account state, positions, simulated fills and actual valuation observations with exact decimal text. Both debug and release pass 57 Rust tests on Windows x64, including all 41 committed M1/M2 tests and 16 new M3 tests.

## Baseline and scope

Read the architecture, roadmap and M1/M2 verification reports before implementation. The starting tree was clean at `1e62a5a` on `v2-rust`. The reports record 34 completed M1/M2 tests, while the committed baseline contains 41. The seven additional regression tests were included in every final run. All 41 passed before the storage implementation.

The Python application remains the reference. CPython 3.14.10 verified the unchanged saved fixtures against all 23 cases, 120 post-creation steps, 70 simulated fills and 46 rejections. The 11 Python ledger and seven indicator tests passed. M3 uses local SQLite databases and synthetic quotes with injected clocks.

## Implementation

| Component | Delivered behavior |
|---|---|
| [Schema](../accounting/src/simulation/schema.sql) | Transactional initialization of version 1 with an application ID, strict tables, per-connection foreign keys, unique account names and confirmation IDs, and indexed account-local trade and valuation order. The tables store portfolios, positions, trades, valuations, individual gap reasons and persistent quote and preview sequences. Unknown schemas and foreign databases are refused. |
| [SQLite adapter](../accounting/src/simulation/storage.rs) | `SqliteSimulation` owns the connection, rehydrates typed portfolio state under transactions and invokes the M2 service for creation, fee changes, previews, confirmation, valuation, allocation and accepted refreshes. The synchronous boundary can be owned by the application's future dedicated storage worker. |
| Exact amounts | Every ledger amount is stored as canonical plain decimal TEXT. The [decimal decoder](../accounting/src/decimal.rs) supports signed amounts, negative zero and derived scales beyond input limits. Scientific notation is resolved to the fixed-point representation for preview and committed history. Monetary arithmetic remains in the M1 domain. |
| Transactional confirmation | Acquire `BEGIN IMMEDIATE`, reread portfolio and global quote revisions and check for a committed confirmation ID. Sample the authoritative clock while holding the write lock, verify the review and freshness, then write balances, position, fill and observation in one transaction. Duplicate confirmation IDs return the stored fill and its original valuation. |
| Quote acceptance | Record all portfolios' valuation observations and increment the durable quote revision atomically. Publish the accepted batch to session memory only after commit. A newer revision from another connection invalidates its previous batch. |
| Restart | Accounts, holdings, revisions, trade rows, per-pair gap reasons and observation IDs survive reopening. Committed confirmation IDs remain retryable and new review IDs advance a durable sequence. Pending reviews and live quotes are session-local. A reopened service requires fresh quotes before another fill. |
| Failure handling | Typed simulation, busy, unsupported schema, foreign database, corrupt data and database errors. A matching domain rejection consumes its review. A failed SQL transaction leaves the matching pending review retryable with the original revision and age checks. |

The connection uses a five-second busy timeout and SQLite's default rollback journal. All writes are serialized through immediate transactions, including competing connections to the same file. Amounts and observation details are returned in typed records, and transaction and observation order uses persisted IDs. The only new direct runtime dependency is rusqlite 0.44.0 (MIT), with default features disabled and `bundled` enabled. Its locked libsqlite3-sys 0.41.0 wrapper (MIT) builds SQLite 3.55.0 from its packaged source. This removes the need to install or match a system SQLite library on either target OS.

## Acceptance evidence

| Required test | Observed result |
|---|---|
| Reopen two portfolios and compare every row | Exact equality for all account metadata, balances, fees, positions, trade and confirmation records, observation IDs, timestamps, totals, and NULL gaps with per-pair reasons. Verified the 40-place partial-sale basis, negative realized P&L and 10⁻³⁸ commission. |
| Race two 6000 buys against 10000 | Two file-backed connections with reviewed buys race confirmation. Exactly one commits, leaving 4000 cash, 6000 held units and one trade. An internal regression also gives both reviews the same account and quote revision to isolate the persisted account revision guard. |
| Inject a final valuation failure | A SQLite trigger rejects the observation after cash, position and trade writes. All durable records remain identical before and after the rejection, including after reopening. Removing the trigger permits one valid retry. |
| Repeated confirmation IDs create one trade | A retry racing the initial commit returns its exact result. Repeated calls and retries after reopening leave the trade and observation counts unchanged. Previously cancelled and abandoned IDs cannot fill after restart. |

Additional regressions cover creation rollback, all-account refresh rollback, external fee edits, malformed persisted decimals, foreign and future schemas, typed busy timeout and clock sampling after a competing lock releases. Tests preserve expiry at 90/91 seconds, cache rejection, missing and stale marks, allocation recovery and rejected-account invariants. A fixed-seed lifecycle runs 120 mixed operations over two markets, reopens the database every ten iterations and compares every fill, account and valuation to the in-memory service. Final liquidation releases all remaining basis. It reconciles 122 fills and the entire observation history.

## Validation results

Verified on Windows x64 MSVC with stable Rust and Cargo 1.100.1. All final Cargo checks use the locked dependency graph offline.

| Check | Result |
|---|---:|
| `cargo fmt` and `cargo fmt --check` | Passed |
| `cargo clippy --offline --locked --all-targets -- -D warnings` | Passed |
| Debug Rust tests | 57 passed, 0 failed |
| Release Rust tests | 57 passed, 0 failed |
| M1/M2 regression tests within each Rust run | 41 passed, 0 failed |
| New M3 tests within each Rust run | 16 passed, 0 failed |
| CPython 3.14.10 ledger tests | 11 passed, 0 failed |
| CPython 3.14.10 indicator tests | 7 passed, 0 failed |
| Python fixture regeneration | Identical reference, 23 cases |

Rust suite breakdown per profile is seven unit tests, nine accounting integration tests, one fixture replay, 25 M2 integration tests and 15 storage integration tests. The seven unit tests comprise three decimal, three M2 invariant and one M3 concurrency test. There are zero doctests.

## Reproduce from the repository root

Use the locked Rust dependencies, a native C compiler for bundled SQLite and CPython 3.14.10 for the Python oracle. Windows builds use MSVC. On Arch Linux, the native Rust toolchain and C compiler supplied by the distribution are sufficient for this crate.

```text
python -B -m unittest -v test_portfolio test_indicators
python -B accounting/tests/generate_reference.py --check
cargo fmt --manifest-path accounting/Cargo.toml --check
cargo clippy --manifest-path accounting/Cargo.toml --offline --locked --all-targets -- -D warnings
cargo test --manifest-path accounting/Cargo.toml --offline --locked
cargo test --manifest-path accounting/Cargo.toml --offline --locked --release
```

## Modified files

| File | Change |
|---|---|
| [accounting/Cargo.toml](../accounting/Cargo.toml), [accounting/Cargo.lock](../accounting/Cargo.lock) | Bundled SQLite dependency and locked versions. |
| [accounting/src/decimal.rs](../accounting/src/decimal.rs) | Canonical fixed-point decoding for persisted amounts. |
| [accounting/src/lib.rs](../accounting/src/lib.rs), [accounting/src/simulation.rs](../accounting/src/simulation.rs) | Storage exports, typed ID restoration and shared simulation access. |
| [accounting/src/simulation/schema.sql](../accounting/src/simulation/schema.sql) | Version 1 durable simulator schema. |
| [accounting/src/simulation/storage.rs](../accounting/src/simulation/storage.rs) | Transactional persistence adapter and same-revision contention test. |
| [accounting/tests/storage.rs](../accounting/tests/storage.rs) | Fifteen file-backed regression and acceptance tests. |
| [docs/v2-roadmap.md](v2-roadmap.md), [docs/v2-m3-report.md](v2-m3-report.md) | Milestone status and verification report. |

## Limits and milestone boundary

- The native Arch Linux build and execution remain unverified. Only the Windows Rust target was installed and WSL was unavailable. The adapter uses platform-neutral Rust and bundled SQLite. The broader Python suite requires the pinned Requests, Rich, Matplotlib and PySide6 environment, which was unavailable.
- The storage API is synchronous and owns one connection. Identifiers are scoped to one database, and pending previews and quote snapshots expire with the process. A storage worker, application data directory resolution and the desktop boundary will be integrated in the later application milestones. The caller supplies authoritative quotes and the server-side clock.
- Schema version 1 initializes a new isolated simulator database. Future migrations, legacy import, workspace preferences, watchlist and disposable market caches remain in their corresponding milestones. Full history reads support reconciliation; transaction paging and CSV export remain M4. Full reconciliation of arbitrary damaged historical records and operating-system-level failure recovery remain future work.
- The M1 decimal input and arithmetic limits still apply. The adapter performs no exchange calls and permits virtual USD simulation exclusively. No performance or release-readiness claim is made.

The branch remains `v2-rust`. The original Python application and reference fixtures are preserved. M4 is pending. No commit or push was performed.
