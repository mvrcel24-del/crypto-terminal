"""Regenerate M1 fixtures with CPython 3.14.10 and the untouched v0.9 ledger."""

import argparse
import hashlib
import json
import platform
import random
import sys
import tempfile
from decimal import Decimal, getcontext, localcontext
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUTPUT = HERE / "reference.json"
sys.path.insert(0, str(ROOT))

from portfolio import Ledger, Quote, plain

BTC = "XBTUSD"
ETH = "ETHUSD"
NOW = 1_800_000_000
SEED = 817
SOURCE = "3b9f659185fd72bf4b078bfd94cff8a41b2fdddbf987a0a0276ee1cd6a10591f"


def trade(side, units, price, pair=BTC, symbol="BTC", *, age=0, cached=False, other=None):
    quotes = dict(other or {})
    if price is not None:
        quotes[pair] = [price, age, cached]
    return dict(action=side, symbol=symbol, pair=pair, quantity=units, quotes=quotes)


def mark(**prices):
    return dict(action="mark", quotes={p: [v, 0, False] for p, v in prices.items()})


def fee(rate):
    return dict(action="fee", rate=rate)


def scenarios():
    yield "weighted", "10000", "1", [
        trade("BUY", "2", "100"), trade("BUY", "1", "130"),
        trade("SELL", "1", "150"), trade("SELL", "2", "90"),
    ]
    yield "thirds", "10000", "0", [
        trade("BUY", "0.1", "0.1"), trade("BUY", "0.2", "0.2"),
        *[trade("SELL", "0.1", "0.2") for _ in range(3)],
    ]
    # (2049 / 2048) * 1e-30 per minimum unit gives exact ties at scale 40.
    for count in (1, 3):
        yield f"tie-{count}", "1", "0", [
            trade("BUY", "0.000000002047", "1e-18"),
            trade("BUY", "1e-12", "2e-18"),
            trade("SELL", f"{count}e-12", "1e-18"),
            trade("SELL", f"{2048-count}e-12", "1e-18"),
        ]
    yield "full-precision", "9999999999999999.999999999999", "0.123456", [
        trade("BUY", "1.123456789012", "0.123456789012345678"),
        trade("BUY", "0.000000000001", "9999999999999999.999999999999999999"),
        trade("SELL", "0.000000000001", "1e-18"),
        fee("99.999999"), trade("SELL", "1.123456789012", "2.000000000000000001"),
    ]
    yield "bounds", "9999999999999999.999999999999", "0", [
        trade("BUY", "9999999999999999.999999999999", "1"),
        mark(XBTUSD="9999999999999999.999999999999999999"),
        trade("SELL", "9999999999999999.999999999999", "1e-18"),
    ]
    yield "fee-and-balance", "101.00", "1.00", [
        trade("SELL", "1", "100"), trade("BUY", "1.000000000001", "100"),
        trade("BUY", "1", "100"), trade("BUY", "1e-12", "1e-18"),
        fee("0.5"), trade("SELL", "1.000000000001", "100"),
        trade("SELL", "1", "100"), trade("SELL", "1", "100"),
    ]
    yield "changing-fees", "1e4", "-0.00", [
        trade("BUY", "+2e0", "1e2"), fee("0.000001"), trade("BUY", "1.00", "01.20"),
        fee("0.10"), trade("SELL", ".001", "1.00"), fee("0"), trade("SELL", "2.999", "1"),
    ]
    yield "quote-age", "17", "0", [
        trade("BUY", "1", "1", age=90),
        trade("SELL", "1", "2", age=91), trade("SELL", "1", None),
        trade("SELL", "1", "2", cached=True), trade("SELL", "1", "2", age=-1),
        dict(action="mark", quotes={BTC: ["3", 91, False]}),
        dict(action="mark", quotes={BTC: ["3", 0, True]}),
        mark(), trade("SELL", "1", "2", age=90),
    ]
    yield "multiple-markets", "10000", "0.1", [
        trade("BUY", "1", "100"),
        trade("BUY", "2", "20", ETH, "ETH"),
        mark(XBTUSD="110"), mark(XBTUSD="110", ETHUSD="30"),
        trade("SELL", "1", "25", ETH, "ETH", other={BTC: ["111", 91, False]}),
        trade("SELL", "1", "90", other={ETH: ["25", 0, False]}),
        trade("SELL", "1", "22", ETH, "ETH"),
    ]
    yield "invalid-inputs", "100", "1", [
        *[trade("BUY", "1", v) for v in ("0", "-1", "NaN", "Infinity", "1e16", "1e-19", "1.0000000000000000000")],
        trade("BUY", "1", "10"),
        *[trade("BUY", v, "1") for v in ("", "NaN", "-Infinity", "-1", "-0", "0", "1e-13", "1e16",
                                           "1.0000000000000", "1e999999999", "1e-999999999", "1.2.3")],
        *[fee(v) for v in ("-1", "100", "Infinity", "0.0000001", "99.9999990")],
        trade("BUY", "1", "1", symbol="btc"), trade("BUY", "1", "1", pair="BTC/USD"),
        trade("SELL", "1", "9"),
    ]
    for i, capital in enumerate(("0", "NaN", "-1", "1e16", "1e-13", "Infinity", "1.0000000000000")):
        yield f"invalid-capital-{i}", capital, "0", []
    for i, rate in enumerate(("NaN", "-0.001", "100.00", "1e-7")):
        yield f"invalid-rate-{i}", "100", rate, []
    rng = random.Random(SEED)
    steps = []
    for index in range(32):
        if index % 8 == 0:
            steps.append(fee(rng.choice(["0", "0.1", "0.000001", "1.012345"])))
        pair, symbol, other = rng.choice([(BTC, "BTC", ETH), (ETH, "ETH", BTC)])
        steps.append(trade(rng.choice(["BUY", "BUY", "SELL"]), f"{rng.randint(1, 999)}e-3",
                           f"{rng.randint(1, 100000)}e-3", pair, symbol,
                           other={other: [str(rng.randint(1, 100)), 0, False]}))
    yield "seeded-mix", "10000.1234", "0", steps


def category(exc):
    for text, code in (
        ("starting capital", "InvalidCapital"), ("Fee must", "InvalidFee"),
        ("fee percentage", "InvalidFee"), ("quantity", "InvalidQuantity"),
        ("Invalid price", "InvalidPrice"), ("Invalid market", "InvalidMarket"),
        ("fresh quote", "FreshQuoteRequired"), ("Insufficient", "InsufficientCash"),
        ("exceeds units", "InsufficientUnits"),
    ):
        if text in str(exc):
            return code
    raise exc


def snapshot(state):
    result = {}
    for key in ("initial", "cash", "realized", "fee", "cost", "total", "unrealized", "performance"):
        value = getattr(state, key)
        result[key] = plain(value) if value is not None else None
    positions = {}
    for pair, pos in state.positions.items():
        row = dict(symbol=pos.symbol, units=plain(pos.units), cost=plain(pos.cost), average=plain(pos.average))
        if pair in state.issues:
            row["issue"] = state.issues[pair]
        else:
            value = state.values[pair]
            pnl = value - pos.cost
            row.update(value=plain(value), unrealized=plain(pnl), return_pct=plain(pnl * 100 / pos.cost))
        positions[pair] = row
    return dict(result, positions=positions)


def replay(path, name, capital, rate, steps):
    now = NOW
    ledger = Ledger(path, clock=lambda: now)
    case = dict(name=name, capital=capital, fee=rate, steps=[])
    try:
        account = ledger.create(name, capital, rate)
    except ValueError as exc:
        return dict(case, error=category(exc))
    prices = {}
    state = ledger.summary(account, prices)
    case["initial"] = snapshot(state)
    for step in steps:
        now += 1
        action = step["action"]
        quotes = {p: Quote(Decimal(v), now - age, cached) for p, (v, age, cached) in step.get("quotes", {}).items()}
# Revalue at the new clock even if the operation will be rejected.
        before = ledger.summary(account, prices)
        try:
            if action == "fee":
                ledger.set_fee(account, step["rate"])
            elif action == "mark":
                ledger.mark_all(quotes)
                prices = quotes
            else:
                pair = step["pair"]
                state = ledger.trade(account, step["symbol"], pair, action, step["quantity"], quotes)
                prices = quotes
                row = dict(ledger.history(account)[-1])
                fill = {k: v for k, v in row.items() if k not in ("id", "portfolio", "stamp")}
                # Gross and released basis are not separate columns in v0.9.
                with localcontext() as ctx:
                    ctx.prec = 100
                    fill["gross"] = plain(Decimal(row["units"]) * Decimal(row["price"]))
                    remaining = state.positions[pair].cost if pair in state.positions else Decimal(0)
                    fill["released"] = plain(before.positions[pair].cost - remaining) if action == "SELL" else "0"
                step["fill"] = fill
        except ValueError as exc:
            step["error"] = category(exc)
        # Rejections retain the last accepted snapshot for state comparison.
        state = ledger.summary(account, prices)
        step["state"] = snapshot(state)
        if "error" in step:
            assert state == before
        elif action != "fee":
            observed = ledger.valuations(account)[-1]
            assert observed["stamp"] == now and observed["total"] == step["state"]["total"]
        case["steps"].append(step)
    return case


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    digest = hashlib.sha256((ROOT / "portfolio.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if digest != SOURCE or platform.python_version() != "3.14.10" or platform.python_implementation() != "CPython":
        raise SystemExit("Expected the pinned portfolio.py and CPython 3.14.10")
    assert getcontext().prec == 28 and getcontext().rounding == "ROUND_HALF_EVEN"
    with tempfile.TemporaryDirectory() as folder:
        cases = [replay(Path(folder) / f"{i}.sqlite3", *case) for i, case in enumerate(scenarios())]
    data = dict(version=1, commit="ec4ac215e94be44a223126534adf641983cc3aaa", portfolio_sha256=digest,
                python=platform.python_version(), ledger_precision=100, display_precision=28,
                rounding=getcontext().rounding, now=NOW, seed=SEED, cases=cases)
    content = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != content:
            raise SystemExit("Reference differs. Review before regenerating.")
    else:
        OUTPUT.write_text(content, encoding="utf-8", newline="\n")
    steps = [s for c in cases for s in c["steps"]]
    print(len(cases), "cases,", len(steps), "steps,", sum("fill" in s for s in steps), "fills,",
          sum("error" in s for s in cases + steps), "rejections")


if __name__ == "__main__":
    main()
