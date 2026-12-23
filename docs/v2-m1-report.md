# M1 verification report — offline Rust accounting

23 December 2026 · `v2-rust` · [Roadmap](v2-roadmap.md) · [Accounting contract](v2-architecture.md#accounting-parity-gate)

**Result.** The Rust library matched the unchanged v0.9 Python reference on every recorded field and rejection category in 23 deterministic scenarios. Both debug and release builds passed all 12 Rust tests on Windows x64. This result is limited to the tested accounting behavior.

## What was delivered

- [Standalone crate](../accounting/Cargo.toml) with [locked versions](../accounting/Cargo.lock). Its only direct runtime dependency is num-bigint 0.4.8. serde_json 1.0.157 is test-only. Both declare MIT OR Apache-2.0 in Cargo metadata.
- [Portfolio and valuation API](../accounting/src/lib.rs) for virtual USD capital, prospective fees, simulated buys and sells, weighted cost, proportional basis release, P&L, price validity and returns. Each portfolio owns its state. Fill results carry exact amounts, fee rate and remaining cash. Invalid operations return typed errors before state changes.
- [Decimal arithmetic](../accounting/src/decimal.rs) based on an arbitrary-precision signed integer and decimal scale. Monetary inputs are strings and outputs preserve fixed-point representation. Neither the Rust calculations nor the fixture comparisons use binary floating point.
- [Python reference generator](../accounting/tests/generate_reference.py), [versioned fixtures](../accounting/tests/reference.json), [field-by-field Rust replay](../accounting/tests/parity.rs) and [independent accounting tests](../accounting/tests/accounting.rs). The crate and normal Rust tests need no Python installation, database, network or desktop runtime.

## Arithmetic decisions

The decimal wrapper keeps control of the quotient, remainder and output scale. It rounds each ledger operation to 100 significant digits with ties to even. Division aligns integer magnitudes, compares twice the remainder to the divisor and preserves the preferred scale for exact quotients. Partial sales first multiply basis by quantity sold, divide by held units, then quantize to 40 fractional places. A full sale removes the position and releases the entire residual. Purchases include commission in basis. Sales deduct commission from proceeds before recognizing P&L. No amount is rounded to cents.

Python calculates position average and individual open P&L and return outside the ledger context. Those fields use 28 significant digits to reproduce the reference. Portfolio totals and basis use the 100-digit ledger context. The rounded average never feeds a sale. The Rust API accepts a supplied snapshot and UTC second. A target quote must be uncached and 0–90 seconds old inclusive. A stale or missing holding suppresses aggregate value, unrealized P&L and return, while valid individual marks remain available.

## Reference and results

The generator checks CPython 3.14.10 and the SHA-256 of [portfolio.py](../portfolio.py) after normalizing line endings. The reference commit is `ec4ac215e94be44a223126534adf641983cc3aaa`. Each scenario runs against an isolated temporary database used only by the unchanged Python ledger. The clock starts at 1800000000 UTC epoch seconds and advances one second per step. The mixed sequence uses seed 817. The generator captures trade columns directly, derives gross from recorded units and price, and obtains released basis from the position cost change. It checks recorded valuation totals against ledger summaries. Per-row returns follow the v0.9 display formula.

| Check | Observed result |
|---|---|
| Python ledger baseline | 11 passed, 0 failed |
| Reference generation and independent `--check` run | Same JSON after regeneration, 23 scenarios |
| Rust formatting and `fmt --check` | Both exited 0 |
| Clippy, all targets with warnings denied | Passed |
| Debug Rust tests | 3 arithmetic + 8 accounting + 1 fixture replay passed, 0 failed |
| Release Rust tests | Same 12 passed, 0 failed |
| Replay | 12 successful creations, 11 rejected creations, 120 subsequent steps, zero mismatches |

The 120 steps comprise 42 buys, 28 sells, nine accepted fee changes, six explicit marks and 35 rejections. Combined with rejected creations, 46 errors matched by category. The replay compares exact strings, including trailing zeros, and verifies that rejected operations leave the Rust portfolio unchanged. A quote may still expire as the clock advances. The harness therefore revalues both sides at the same time. It reports the first discrepant scenario, step and field.

### Examples checked automatically

| Case | Expected and observed |
|---|---|
| Weighted purchases at 1% | Buying 2 at 100 and 1 at 130 gives basis 333.3 and average 111.1. Selling 1 at 150 gives cash 9815.2, realized 37.4, unrealized 77.8, value 10115.2 and return 1.152%. Closing at 90 leaves 9993.4 cash. |
| Fractional sales at zero fee | After the first sale the basis is `0.0333333333333333333333333333333333333333`. Closing all units leaves 10000.01 cash and no residual position. |
| Exact halves at 40 places | Two Python sales release `0.0000000000000000000000000000010004882812` and `0.0000000000000000000000000000030014648438`. The first tie rounds down and the second up. |
| Boundaries | Includes a 12-place quantity, 18-place price and six-place rate, just-enough cash, one-step oversell, fees that cause overdraft, stale and future prices, signed zero, nonfinite strings and oversized exponents. A separate Rust test verifies commission of 10⁻³⁸. |

## Reproduce from the repository root

Verified with stable rustc and Cargo 1.100.1 on `x86_64-pc-windows-msvc`. The initial dependency fetch required network access. The following Cargo checks use the lockfile and cached crates. Use CPython 3.14.10 for the first two commands.

```text
python -B -m unittest -v test_portfolio
python -B accounting/tests/generate_reference.py --check
cargo fmt --manifest-path accounting/Cargo.toml --check
cargo clippy --manifest-path accounting/Cargo.toml --offline --locked --all-targets -- -D warnings
cargo test --manifest-path accounting/Cargo.toml --offline --locked
cargo test --manifest-path accounting/Cargo.toml --offline --locked --release
```

Omit `--check` from the generator only when deliberately refreshing the reference. Review fixture changes against the Python source separately from the Rust implementation. Do not loosen a numeric comparison to resolve a failing case.

## Limits and milestone boundary

- This is a bounded financial decimal implementation. It accepts decimal text with ASCII digits, optional sign and exponent, and limits raw input to 256 bytes. Python Decimal accepts additional spellings, including Unicode decimal digits and longer inputs. Rust side selection is an enum. Invalid prices fail during quote construction. The suite does not establish equivalence for every possible string or sequence.
- Validation covers market identifier syntax. Pair identity, market availability, quote provenance and the clock are supplied by the caller. No market data or order routing is connected.
- There is no durable account registry, trade history, CSV export, SQLite adapter, concurrency control, preview token, allocation view or UI in M1. Python storage behavior is exercised by its own baseline tests only. Observation recording, confirmation races and recovery remain later milestones.
- Tested on Windows x64. Linux execution and the broader Python GUI/market suite were outside this run. No performance claim is made. M2 has not started.
