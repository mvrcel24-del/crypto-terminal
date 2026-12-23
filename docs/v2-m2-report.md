# M2 verification report — simulation lifecycle

23 December 2026 · `v2-rust` · [Roadmap](v2-roadmap.md) · [M1 report](v2-m1-report.md)

**Result.** M2 passes the documented acceptance tests. The in-memory service previews and confirms simulated fills through the verified M1 arithmetic, handles stale and changed quotes, computes allocation and records actual valuation observations. All 34 Rust tests pass in debug and release on Windows x64.

## M1 verification before implementation

Read the architecture, roadmap and M1 report. Verified the current branch and confirmed that `main` and `HEAD` point to `ec4ac215e94be44a223126534adf641983cc3aaa`. Git reported no changes to tracked v0.9 files. The existing M1 crate and documents were untracked work on `v2-rust`.

| Baseline check | Passed | Failed |
|---|---:|---:|
| Rust decimal unit tests | 3 | 0 |
| Rust accounting tests | 8 | 0 |
| Python fixture replay test | 1 | 0 |
| Existing Python ledger tests (CPython 3.14.10) | 11 | 0 |

The fixture generator's `--check` run matched the saved 23 scenarios, 120 post-creation steps, 70 simulated fills and 46 expected rejections. M1 verification passed before M2 edits began.

## Delivered behavior

| Component | Behavior |
|---|---|
| Account lifecycle | Independent named portfolios with trimmed unique names, checked creation time, account revisions and read-only state access. |
| Quote acceptance | One revision per accepted quote batch. Previously seen omitted prices become stale with their original receipt time. An empty failure batch invalidates prior prices. All accounts receive one observation per accepted refresh. |
| Preview | Calculates on a copy using `Portfolio::trade`. The review includes held units, available cash, quantity, fee, exact fill price, receipt time, gross, commission, cash delta and projected cash and realized P&L. |
| Confirmation | Uses the stored account and preview IDs. Validates creation time, account and quote revisions, quote freshness and preview clock. Recalculates with the original input and then commits portfolio state, new revision, observation and confirmation result together in memory. |
| Cancellation and retry | A successful confirmation ID returns the original result on retry without another fill or observation. A matching rejected confirmation consumes the pending token. Cancellation and a replacement review revoke the earlier pending token. |
| Allocation | Nonzero cash, five largest marked holdings by numeric value, and an Other bucket when necessary. Equal values are ordered by symbol then pair. Missing marks suppress allocation while valid individual marks remain available. |
| Observations | Append one point at creation, successful fill and accepted refresh. Keep identical stamps in append order, with a nullable total and typed per-pair reasons for gaps. Fee edits, previews, retries and reads leave observation counts alone. Pre-creation clocks reject the operation before financial changes. |

The service is implemented in [simulation.rs](../accounting/src/simulation.rs), allocation in [allocation.rs](../accounting/src/allocation.rs), and a scale-independent numeric comparison in [decimal.rs](../accounting/src/decimal.rs). The existing accounting calculations and M1 fixture files remain intact. Cargo dependencies and lockfile are unchanged.

### Design choices

An exclusive mutable reference to `Simulation` gives the caller a serialized in-memory command boundary. Account state cannot be mutated through returned account references. Preview details are copies, so editing returned fields cannot change the confirmed fill. The original quantity string is retained to preserve Python's scale and exponent behavior.

Each accepted batch advances a revision, including a batch containing identical prices and receipt times. This conservatively requires a new review after any accepted refresh. The service keeps one pending preview per account and revokes it on each new preview request, including an invalid request. A fee revision invalidates a review even if the original rate is restored. The caller requests another preview after a change or expiry.

Freshness follows the M1 inclusive 90-second limit. A clock earlier than the review also invalidates confirmation. Observations follow the legacy creation-time rule, so a clock reversal at or after creation can append a point with an earlier timestamp. On pre-creation reversal, a refresh first checks every account, avoiding partial quote and observation changes.

Allocation ranks actual decimal values without comparing formatted strings. The Other amount is summed at 100-digit ledger precision. Display percentages use 28 significant digits, consistent with the Python display context. The more precise Other sum is intentional. Allocation amounts remain decimal values throughout.

## Final verification

Verified on stable Rust 1.100.1, Windows x64 MSVC. Cargo ran offline using the M1 lockfile.

| Check | Result |
|---|---|
| `cargo fmt` and `cargo fmt --check` | Passed |
| `cargo clippy --offline --locked --all-targets -- -D warnings` | Passed |
| Debug `cargo test --offline --locked` | 34 passed, 0 failed |
| Release `cargo test --offline --locked --release` | 34 passed, 0 failed |
| Original M1 tests within each run | 12 passed, 0 failed |
| New M2 tests within each run | 22 passed, 0 failed |
| Python reference regeneration | Identical saved fixtures, zero replay differences |

The 22 new tests comprise 20 integration tests and two internal invariant/observation tests. They cover price revisions and receipt time, expiration at 91 seconds, cached and future quotes, fee changes, account isolation, cancelled/replaced reviews, idempotency, malformed client review copies, fractional and final basis release, a commission of 10⁻³⁸, overspending and overselling, numeric allocation ties, cash-only and invested cases, missing/stale marks, and recovery after refresh failures. The fixed-seed test runs 240 mixed multi-asset iterations with seed 817, verifies nonnegative balances, positive held units and basis, exact P&L identity and allocation totals, and liquidates all remaining holdings to check residual basis. The [integration tests](../accounting/tests/simulation.rs) and [invariant tests](../accounting/src/simulation/invariants.rs) contain the assertions.

During development one new preview test failed because its hand-entered expected cash delta was incorrect. Python Decimal independently confirmed the actual value of −1.23609203825442654720. The fixed-point Rust representation ends in 72 at its preferred scale. Corrected the expected test value and reran all checks.

## Reproduction

From the repository root, with the locked Rust dependencies available and CPython 3.14.10 for the Python oracle:

```text
python -B -m unittest -v test_portfolio
python -B accounting/tests/generate_reference.py --check
cargo fmt --manifest-path accounting/Cargo.toml --check
cargo clippy --manifest-path accounting/Cargo.toml --offline --locked --all-targets -- -D warnings
cargo test --manifest-path accounting/Cargo.toml --offline --locked
cargo test --manifest-path accounting/Cargo.toml --offline --locked --release
```

## Remaining boundaries

The service owns account IDs, quote revisions, pending previews, committed confirmation results and observation lists for the lifetime of one in-memory session. The caller supplies authoritative batch acceptance, quote provenance, market identities and the clock. Confirmation results are retained for session retries, so memory use grows with confirmed fills and observations. Persistent IDs, transactional restart recovery and database write locking are M3 work. Plotting and export remain their planned milestones. Linux execution remains unverified. M2 validation establishes the tested accounting and lifecycle behavior on Windows, with the same M1 input and precision limitations.

Repository integrity was checked on `v2-rust`. The v0.9 application and `main` were preserved. M3 is pending.
