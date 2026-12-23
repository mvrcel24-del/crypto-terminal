use terminal_accounting::{Error, Mark, Portfolio, Quote, Quotes, Side};

const PAIR: &str = "XBTUSD";

#[test]
fn existing_holding_cannot_be_relabelled_during_a_trade() {
    let mut p = Portfolio::new("100", "0").unwrap();
    let quotes = btc("10");
    p.trade("BTC", PAIR, Side::Buy, "2", &quotes, 0).unwrap();
    let before = p.clone();
    for side in [Side::Sell, Side::Buy] {
        assert_eq!(
            p.trade("ETH", PAIR, side, "1", &quotes, 0),
            Err(Error::InvalidMarket)
        );
        assert_eq!(p, before);
    }
}

fn btc(price: &str) -> Quotes {
    Quotes::from([(PAIR.into(), Quote::new(price, 0, false).unwrap())])
}

#[test]
fn fees_are_prospective_and_basis_includes_buy_commission() {
    let mut p = Portfolio::new("10000", "1").unwrap();
    let first = p
        .trade("BTC", PAIR, Side::Buy, "2", &btc("100"), 0)
        .unwrap();
    p.trade("BTC", PAIR, Side::Buy, "1", &btc("130"), 0)
        .unwrap();
    assert_eq!(p.positions()[PAIR].cost().to_string(), "333.3");
    assert_eq!(p.positions()[PAIR].average().to_string(), "111.1");
    p.set_fee("0.5").unwrap();
    let sold = p
        .trade("BTC", PAIR, Side::Sell, "3", &btc("100"), 0)
        .unwrap();
    assert_eq!(first.commission.to_string(), "2");
    assert_eq!(sold.commission.to_string(), "1.5");
    assert_eq!(sold.realized.to_string(), "-34.8");
    assert_eq!(p.cash().to_string(), "9965.2");
    assert!(p.positions().is_empty());
}

#[test]
fn minimum_quantity_price_and_fee_keep_all_38_places() {
    let mut p = Portfolio::new("1", "0.000001").unwrap();
    let f = p
        .trade("BTC", PAIR, Side::Buy, "1e-12", &btc("1e-18"), 0)
        .unwrap();
    assert_eq!(f.gross.to_string(), format!("0.{}1", "0".repeat(29)));
    assert_eq!(f.commission.to_string(), format!("0.{}1", "0".repeat(37)));
    let mark = p.valuation(&btc("1e-18"), 0).totals.unwrap();
    assert_eq!(mark.unrealized.to_string(), format!("-{}", f.commission));
}

#[test]
fn repeated_partial_sales_release_the_exact_residual() {
    let mut p = Portfolio::new("100", "0").unwrap();
    p.trade("BTC", PAIR, Side::Buy, "0.99", &btc("1"), 0)
        .unwrap();
    p.trade("BTC", PAIR, Side::Buy, "0.02", &btc("2"), 0)
        .unwrap();
    for _ in 0..100 {
        p.trade("BTC", PAIR, Side::Sell, "0.01", &btc("2"), 0)
            .unwrap();
    }
    let remaining = p.positions()[PAIR].cost().clone();
    let last = p
        .trade("BTC", PAIR, Side::Sell, "0.01", &btc("2"), 0)
        .unwrap();
    assert_eq!(last.released, remaining);
    assert_eq!(p.realized().to_string(), format!("0.99{}", "0".repeat(38)));
    assert_eq!(p.cash().to_string(), "100.99");
    assert!(p.positions().is_empty());
}

#[test]
fn including_the_fee_in_the_spending_limit_is_atomic() {
    let mut p = Portfolio::new("100", "1").unwrap();
    let before = p.clone();
    assert_eq!(
        p.trade("BTC", PAIR, Side::Buy, "1", &btc("100"), 0),
        Err(Error::InsufficientCash)
    );
    assert_eq!(p, before);
    p.set_fee("0").unwrap();
    p.trade("BTC", PAIR, Side::Buy, "1", &btc("100"), 0)
        .unwrap();
    assert_eq!(p.cash().to_string(), "0");
    let before = p.clone();
    assert_eq!(
        p.trade("BTC", PAIR, Side::Sell, "1.000000000001", &btc("100"), 0),
        Err(Error::InsufficientUnits)
    );
    assert_eq!(p, before);
}

#[test]
fn missing_and_stale_marks_preserve_individually_priced_holdings() {
    let mut p = Portfolio::new("100", "0").unwrap();
    p.trade("BTC", PAIR, Side::Buy, "2", &btc("10"), 0).unwrap();
    let mut quotes = Quotes::from([("ETHUSD".into(), Quote::new("5", 91, false).unwrap())]);
    p.trade("ETH", "ETHUSD", Side::Buy, "1", &quotes, 91)
        .unwrap();
    let v = p.valuation(&quotes, 91);
    assert_eq!(v.marks[PAIR], Mark::Missing);
    assert_eq!(v.cost.to_string(), "25");
    assert!(matches!(v.marks["ETHUSD"], Mark::Priced { .. }));
    assert!(v.totals.is_none());
    quotes.extend(btc("12"));
    let v = p.valuation(&quotes, 91);
    assert_eq!(v.marks[PAIR], Mark::Stale);
    assert!(v.totals.is_none());
    quotes.insert(PAIR.into(), Quote::new("12", 1, false).unwrap());
    let totals = p.valuation(&quotes, 91).totals.unwrap();
    assert_eq!(totals.value.to_string(), "104");
    assert_eq!(totals.unrealized.to_string(), "4");
    assert_eq!(totals.return_pct.to_string(), "4");
}

#[test]
fn timestamp_overflow_and_cached_prices_cannot_authorize_trades() {
    for (received, now, cached) in [
        (i64::MIN, i64::MAX, false),
        (i64::MAX, i64::MIN, false),
        (0, 0, true),
        (1, 0, false),
        (0, 91, false),
    ] {
        let q = Quotes::from([(PAIR.into(), Quote::new("1", received, cached).unwrap())]);
        let mut p = Portfolio::new("10", "0").unwrap();
        assert_eq!(
            p.trade("BTC", PAIR, Side::Buy, "1", &q, now),
            Err(Error::FreshQuoteRequired)
        );
    }
}

#[test]
fn malformed_and_extreme_exponents_fail_before_expansion() {
    for raw in [
        "",
        "+",
        ".",
        "1.2.3",
        "0x10",
        "1e",
        "1e+",
        "1e2147483647",
        "1e-2147483648",
        "1e2147483648",
        "-0",
        "Inf",
        "sNaN",
        "true",
        &"0".repeat(257),
    ] {
        assert_eq!(
            Portfolio::new(raw, "0"),
            Err(Error::InvalidCapital),
            "{raw}"
        );
        assert_eq!(
            Quote::new(raw, 0, false).unwrap_err(),
            Error::InvalidPrice,
            "{raw}"
        );
    }
    assert!(Portfolio::new("1e-12", "99.999999").is_ok());
    assert!(Portfolio::new("1e-12", "99.9999990").is_err());
    assert!(Portfolio::new("1.0000000000000", "0").is_err());
}

#[test]
fn portfolios_do_not_share_cash_rates_or_positions() {
    let mut a = Portfolio::new("100", "0").unwrap();
    let b = Portfolio::new("100", "0").unwrap();
    a.set_fee("1").unwrap();
    a.trade("BTC", PAIR, Side::Buy, "1", &btc("10"), 0).unwrap();
    assert_eq!(b, Portfolio::new("100", "0").unwrap());
    assert_eq!(
        b.valuation(&Quotes::new(), 0)
            .totals
            .unwrap()
            .value
            .to_string(),
        "100"
    );
}
