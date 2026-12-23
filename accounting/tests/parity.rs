//! Exact comparison against the committed v0.9 reference. No Python at test time.
use serde_json::{Value, json};
use terminal_accounting::{Error, Fill, Mark, Portfolio, Quote, Quotes, Side};

fn quote_snapshot(step: &Value, now: i64) -> Result<Quotes, Error> {
    step["quotes"]
        .as_object()
        .unwrap()
        .iter()
        .map(|(pair, data)| {
            let q = Quote::new(
                data[0].as_str().unwrap(),
                now - data[1].as_i64().unwrap(),
                data[2].as_bool().unwrap(),
            )?;
            Ok((pair.clone(), q))
        })
        .collect()
}

fn fill_fields(f: Fill) -> Value {
    json!({
        "symbol": f.symbol, "pair": f.pair,
        "side": match f.side {Side::Buy => "BUY", Side::Sell => "SELL"},
        "units": f.units.to_string(), "price": f.price.to_string(),
        "fee_pct": f.fee_pct.to_string(), "commission": f.commission.to_string(),
        "gross": f.gross.to_string(), "released": f.released.to_string(),
        "realized": f.realized.to_string(), "cash_after": f.cash_after.to_string(),
    })
}

fn snapshot(p: &Portfolio, quotes: &Quotes, now: i64) -> Value {
    let v = p.valuation(quotes, now);
    let mut positions = json!({});
    assert_eq!(v.marks.len(), p.positions().len());
    for (pair, pos) in p.positions() {
        let mut row = json!({
            "symbol": pos.symbol(), "units": pos.units().to_string(),
            "cost": pos.cost().to_string(), "average": pos.average().to_string(),
        });
        match &v.marks[pair] {
            Mark::Stale => row["issue"] = json!("Stale"),
            Mark::Missing => row["issue"] = json!("Missing"),
            Mark::Priced {
                value,
                unrealized,
                return_pct,
            } => {
                row["value"] = json!(value.to_string());
                row["unrealized"] = json!(unrealized.to_string());
                row["return_pct"] = json!(return_pct.to_string());
            }
        }
        positions[pair] = row;
    }
    let totals = v.totals.as_ref();
    json!({
        "initial": p.initial().to_string(), "cash": p.cash().to_string(),
        "fee": p.fee_pct().to_string(), "realized": p.realized().to_string(),
        "cost": v.cost.to_string(), "positions": positions,
        "total": totals.map(|t| t.value.to_string()),
        "unrealized": totals.map(|t| t.unrealized.to_string()),
        "performance": totals.map(|t| t.return_pct.to_string()),
    })
}

fn compare(actual: &Value, expected: &Value, path: &str) {
    if let (Some(a), Some(e)) = (actual.as_object(), expected.as_object()) {
        assert!(
            a.keys().eq(e.keys()),
            "{path}: field mismatch {a:?} vs {e:?}"
        );
        for (field, value) in e {
            compare(&a[field], value, &format!("{path}.{field}"));
        }
    } else {
        assert_eq!(actual, expected, "{path}");
    }
}

fn apply(p: &mut Portfolio, prices: &mut Quotes, now: i64, step: &Value) -> Result<Value, Error> {
    let action = step["action"].as_str().unwrap();
    if action == "fee" {
        p.set_fee(step["rate"].as_str().unwrap())?;
        return Ok(Value::Null);
    }
    let quotes = quote_snapshot(step, now)?;
    let fill = match action {
        "mark" => Value::Null,
        "BUY" | "SELL" => fill_fields(p.trade(
            step["symbol"].as_str().unwrap(),
            step["pair"].as_str().unwrap(),
            if action == "BUY" {
                Side::Buy
            } else {
                Side::Sell
            },
            step["quantity"].as_str().unwrap(),
            &quotes,
            now,
        )?),
        _ => panic!("Unknown fixture action {action}"),
    };
    *prices = quotes;
    Ok(fill)
}

#[test]
fn replay_every_python_step() {
    let fixture: Value = serde_json::from_str(include_str!("reference.json")).unwrap();
    assert_eq!(fixture["version"], 1);
    assert_eq!(fixture["ledger_precision"], 100);
    assert_eq!(fixture["display_precision"], 28);
    assert_eq!(fixture["rounding"], "ROUND_HALF_EVEN");
    let cases = fixture["cases"].as_array().unwrap();
    let (mut steps, mut fills, mut rejected) = (0, 0, 0);
    for case in cases {
        let name = case["name"].as_str().unwrap();
        let mut now = fixture["now"].as_i64().unwrap();
        let mut prices = Quotes::new();
        let created = Portfolio::new(
            case["capital"].as_str().unwrap(),
            case["fee"].as_str().unwrap(),
        );
        if let Some(expected) = case["error"].as_str() {
            assert_eq!(format!("{:?}", created.unwrap_err()), expected, "{name}");
            rejected += 1;
            continue;
        }
        let mut p = created.unwrap_or_else(|e| panic!("{name} creation: {e:?}"));
        compare(&snapshot(&p, &prices, now), &case["initial"], name);
        for (i, step) in case["steps"].as_array().unwrap().iter().enumerate() {
            now += 1;
            steps += 1;
            let path = format!("{name} step {} {}", i + 1, step["action"]);
            let before = p.clone();
            let result = apply(&mut p, &mut prices, now, step);
            if let Some(expected) = step["error"].as_str() {
                let err = result.expect_err(&path);
                assert_eq!(format!("{err:?}"), expected, "{path}");
                assert_eq!(p, before, "{path} mutated rejected state");
                rejected += 1;
            } else {
                let actual = result.unwrap_or_else(|e| panic!("{path}: {e:?}"));
                compare(&actual, &step["fill"], &format!("{path}.fill"));
                fills += usize::from(!actual.is_null());
            }
            compare(
                &snapshot(&p, &prices, now),
                &step["state"],
                &format!("{path}.state"),
            );
        }
    }
    assert_eq!((cases.len(), steps, fills, rejected), (23, 120, 70, 46));
}
