"""Generate byte-exact M4 exports with the unmodified v0.9 Ledger."""

import argparse
import hashlib
import json
import platform
import tempfile
from decimal import Decimal
from pathlib import Path

from generate_reference import HERE, ROOT, SOURCE, Ledger, Quote


def exports(folder):
    reference = json.loads((HERE / "reference.json").read_bytes())
    target = folder / "history.csv"
    now = reference["now"]
    ledger = Ledger(folder / "reference.sqlite3", clock=lambda: now)
    result = {}

    def save(name, account):
        ledger.export(account, target)
        result[name] = target.read_bytes().decode("utf-8")

    for case in reference["cases"]:
        if "error" in case:
            continue
        now = reference["now"]
        account = ledger.create(case["name"], case["capital"], case["fee"])
        for step in case["steps"]:
            now += 1
            if "error" in step:
                continue
            if step["action"] == "fee":
                ledger.set_fee(account, step["rate"])
            elif "fill" in step:
                pair = step["pair"]
                price, age, cached = step["quotes"][pair]
                ledger.trade(account, step["symbol"], pair, step["action"], step["quantity"],
                             {pair: Quote(Decimal(price), now - age, cached)})
        save(case["name"], account)

    now = reference["now"]
    first = ledger.create("First", "10000", "1.00")
    second = ledger.create("Second", "10000", "0.000001")
    save("empty", first)
    for account, quantity in [(first, "2"), (second, "1e-12"), (first, "1.00"),
                              (second, "2e-12"), (first, "0.1"), (first, "0.01")]:
        price = "100" if account == first else "1e-18"
        ledger.trade(account, "BTC", "XBTUSD", "BUY", quantity,
                     {"XBTUSD": Quote(Decimal(price), now, False)})
    save("first", first)
    save("second", second)
    # Exercise the CSV dialect on stored text beyond normal market ID syntax.
    with ledger.connection(True) as db:
        db.execute("UPDATE trades SET symbol=?, pair=? WHERE portfolio=?",
                   ('B,Ț"C', "A\rB\nC\r\nD", second))
    save("escaped", second)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    digest = hashlib.sha256((ROOT / "portfolio.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if digest != SOURCE or platform.python_version() != "3.14.10" or platform.python_implementation() != "CPython":
        raise SystemExit("Expected the pinned portfolio.py and CPython 3.14.10")
    with tempfile.TemporaryDirectory() as folder:
        cases = exports(Path(folder))
    output = HERE / "csv_reference.json"
    data = json.dumps(cases, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.check:
        if output.read_text(encoding="utf-8") != data:
            raise SystemExit("CSV reference differs. Review before regenerating.")
    else:
        output.write_text(data, encoding="utf-8", newline="\n")
    print(len(cases), "CSV exports")


if __name__ == "__main__":
    main()
