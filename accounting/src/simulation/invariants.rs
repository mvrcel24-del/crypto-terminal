use super::*;
use std::cmp::Ordering;

#[test]
fn refresh_keeps_omitted_quotes_only_for_open_holdings() {
    let mut sim = Simulation::new();
    let id = sim.create_account("Held", "100", "0", 0).unwrap();
    let batch = Quotes::from([
        ("XBTUSD".into(), crate::Quote::new("10", 0, false).unwrap()),
        ("ETHUSD".into(), crate::Quote::new("5", 0, false).unwrap()),
    ]);
    sim.accept_quotes(batch, 0).unwrap();
    let review = sim.preview(id, "BTC", "XBTUSD", Side::Buy, "1", 0).unwrap();
    sim.confirm(id, review.id, 0).unwrap();
    for now in 1..=2 {
        sim.accept_quotes(Quotes::new(), now).unwrap();
        assert_eq!(sim.quotes.len(), 1);
        assert!(sim.quotes["XBTUSD"].cached);
        assert_eq!(sim.quotes["XBTUSD"].received, 0);
        assert_eq!(sim.valuation(id, now).unwrap().marks["XBTUSD"], Mark::Stale);
    }
}

fn next_random(state: &mut u64) -> u64 {
    *state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
    *state >> 32
}

#[test]
fn observation_preserves_missing_and_stale_reasons() {
    let mut portfolio = Portfolio::new("100", "0").unwrap();
    let original = Quotes::from([
        ("XBTUSD".into(), crate::Quote::new("10", 0, false).unwrap()),
        ("ETHUSD".into(), crate::Quote::new("5", 0, false).unwrap()),
    ]);
    portfolio
        .trade("BTC", "XBTUSD", Side::Buy, "1", &original, 0)
        .unwrap();
    portfolio
        .trade("ETH", "ETHUSD", Side::Buy, "1", &original, 0)
        .unwrap();
    let partial = Quotes::from([("XBTUSD".into(), crate::Quote::new("10", 0, false).unwrap())]);
    let observation = Observation::capture(&portfolio, &partial, 91);
    assert_eq!(observation.total, None);
    assert_eq!(
        observation.issues,
        BTreeMap::from([
            ("XBTUSD".into(), ObservationIssue::Stale),
            ("ETHUSD".into(), ObservationIssue::Missing),
        ])
    );
}

#[test]
fn fixed_seed_multi_asset_lifecycle_preserves_accounting_invariants() {
    let mut sim = Simulation::new();
    let id = sim
        .create_account("Mixed sequence", "1000", "0.1", 0)
        .unwrap();
    let mut seed = 817;
    let zero = Decimal::default();
    let pairs = [("BTC", "XBTUSD"), ("ETH", "ETHUSD"), ("SOL", "SOLUSD")];
    let (mut accepted, mut rejected) = (0, 0);
    for now in 1..=240 {
        if now % 17 == 0 {
            let fees = ["0", "0.000001", "0.1", "1.012345"];
            sim.set_fee(id, fees[(next_random(&mut seed) % 4) as usize])
                .unwrap();
        }
        let quotes = pairs
            .iter()
            .map(|(_, pair)| {
                let price = format!(
                    "{}.{:03}",
                    1 + next_random(&mut seed) % 99,
                    next_random(&mut seed) % 1000
                );
                (
                    pair.to_string(),
                    crate::Quote::new(&price, now, false).unwrap(),
                )
            })
            .collect();
        sim.accept_quotes(quotes, now).unwrap();
        let (symbol, pair) = pairs[(next_random(&mut seed) % 3) as usize];
        let side = if next_random(&mut seed).is_multiple_of(2) {
            Side::Buy
        } else {
            Side::Sell
        };
        let units = format!("0.{:03}", 1 + next_random(&mut seed) % 999);
        let before = sim.account(id).unwrap().portfolio().clone();
        let observations = sim.account(id).unwrap().observations().len();
        let revision = sim.account(id).unwrap().revision();
        match sim.preview(id, symbol, pair, side, &units, now) {
            Ok(p) => {
                let fill = sim.confirm(id, p.id, now).unwrap();
                assert_eq!(fill.fill, p.fill);
                assert_eq!(sim.confirm(id, p.id, now).unwrap(), fill);
                assert_eq!(sim.account(id).unwrap().revision(), revision + 1);
                assert_eq!(
                    sim.account(id).unwrap().observations().len(),
                    observations + 1
                );
                accepted += 1;
            }
            Err(SimulationError::Accounting(
                Error::InsufficientCash | Error::InsufficientUnits,
            )) => {
                assert_eq!(sim.account(id).unwrap().portfolio(), &before);
                assert_eq!(sim.account(id).unwrap().revision(), revision);
                assert_eq!(sim.account(id).unwrap().observations().len(), observations);
                rejected += 1;
            }
            Err(error) => panic!("unexpected error at {now}: {error:?}"),
        }
        let portfolio = sim.account(id).unwrap().portfolio();
        assert_ne!(portfolio.cash().numeric_cmp(&zero), Ordering::Less);
        for pos in portfolio.positions().values() {
            assert_eq!(pos.units().numeric_cmp(&zero), Ordering::Greater);
            assert_eq!(pos.cost().numeric_cmp(&zero), Ordering::Greater);
        }
        let valuation = sim.valuation(id, now).unwrap();
        let totals = valuation.totals.unwrap();
        assert_eq!(
            totals
                .value
                .sub(portfolio.initial(), LEDGER)
                .numeric_cmp(&portfolio.realized().add(&totals.unrealized)),
            Ordering::Equal,
            "P&L identity at {now}"
        );
        let slices = sim.allocation(id, now).unwrap().unwrap();
        let sum = slices
            .iter()
            .fold(Decimal::default(), |total, s| total.add(&s.value));
        assert_eq!(sum.numeric_cmp(&totals.value), Ordering::Equal);
    }
    assert!(accepted > 0 && rejected > 0);
    // Close all positions at their final fresh quotes. No basis can survive.
    let positions = sim.account(id).unwrap().portfolio().positions().clone();
    for (pair, pos) in positions {
        // Aggregate units remain within the supported quantity scale.
        let review = sim
            .preview(
                id,
                pos.symbol(),
                &pair,
                Side::Sell,
                &pos.units().to_string(),
                240,
            )
            .unwrap();
        sim.confirm(id, review.id, 240).unwrap();
    }
    let final_account = sim.account(id).unwrap().portfolio();
    let value = sim.valuation(id, 240).unwrap();
    assert!(final_account.positions().is_empty());
    assert!(value.cost.is_zero());
    assert_eq!(
        final_account
            .cash()
            .sub(final_account.initial(), LEDGER)
            .numeric_cmp(final_account.realized()),
        Ordering::Equal
    );
}
