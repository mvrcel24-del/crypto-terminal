use terminal_accounting::{
    AccountId, AllocationKind, Error, Mark, ObservationIssue, Portfolio, Preview, Quote, Quotes,
    Side, Simulation, SimulationError,
};

const BTC: &str = "XBTUSD";
const ETH: &str = "ETHUSD";
const NOW: i64 = 1_800_000_000;

#[test]
fn allocation_ranks_current_marks_and_breaks_fifth_place_ties_by_symbol() {
    let mut sim = Simulation::new();
    let id = sim.create_account("Rank", "100", "0", NOW).unwrap();
    // Pair order is intentionally the reverse of symbol order for the tie.
    let pairs = [
        ("A", "AUSD"),
        ("B", "BUSD"),
        ("C", "CUSD"),
        ("D", "DUSD"),
        ("BTC", "XBTUSD"),
        ("ETH", "ETHUSD"),
    ];
    let initial = pairs.map(|(_, pair)| (pair, "1"));
    sim.accept_quotes(quotes(NOW, &initial), NOW).unwrap();
    for (symbol, pair) in pairs {
        let p = sim.preview(id, symbol, pair, Side::Buy, "1", NOW).unwrap();
        sim.confirm(id, p.id, NOW).unwrap();
    }
    let prices = [
        ("AUSD", "1.01"),
        ("BUSD", "1.02"),
        ("CUSD", "1.03"),
        ("DUSD", "1.04"),
        (BTC, "0.95"),
        (ETH, "0.9500"),
    ];
    sim.accept_quotes(quotes(NOW + 1, &prices), NOW + 1)
        .unwrap();
    let slices = sim.allocation(id, NOW + 1).unwrap().unwrap();
    assert_eq!(slices.len(), 7);
    assert_eq!(slices[0].value.to_string(), "94");
    assert_eq!(slices[1].value.to_string(), "1.04");
    assert_eq!(
        slices[5].kind,
        AllocationKind::Holding {
            pair: BTC.into(),
            symbol: "BTC".into()
        }
    );
    assert_eq!(slices[6].kind, AllocationKind::Other);
    assert_eq!(slices[6].value.to_string(), "0.9500");
    assert_eq!(slices[6].percent.to_string(), "0.95");
}

#[test]
fn preview_and_confirmation_match_python_for_fractional_multi_buy_and_sales() {
    // Exact v0.9 Ledger results at 100 digits, with Position.average at 28.
    let mut sim = Simulation::new();
    let id = sim
        .create_account("Precision", "34567.890123456789", "0.234567", NOW)
        .unwrap();
    for (side, units, price) in [
        (Side::Buy, "0.123456789012", "1234.123456789012345678"),
        (Side::Buy, "0.543210987654", "987.987654321098765432"),
        (Side::Sell, "0.222222222222", "1000.000000000000000001"),
        (Side::Sell, "0.444445554444", "1234.560000000000000001"),
    ] {
        sim.accept_quotes(quotes(NOW, &[(BTC, price)]), NOW)
            .unwrap();
        let review = sim.preview(id, "BTC", BTC, side, units, NOW).unwrap();
        let result = sim.confirm(id, review.id, NOW).unwrap();
        assert_eq!(review.fill, result.fill);
        if units == "0.222222222222" {
            let position = &sim.account(id).unwrap().portfolio().positions()[BTC];
            assert_eq!(
                position.average().to_string(),
                "1035.992692292230355511498716"
            );
            assert_eq!(
                position.cost().to_string(),
                "460.4423465257526056286752779274580658022814"
            );
            assert_eq!(
                result.fill.commission.to_string(),
                "0.52125999999947874000052125999999947874"
            );
            assert_eq!(
                result.fill.realized.to_string(),
                "-8.5196360649315593662686291197198054213386"
            );
            let totals = sim.valuation(id, NOW).unwrap().totals.unwrap();
            assert_eq!(
                totals.unrealized.to_string(),
                "-15.9967920817526056282308323730140658022814"
            );
            assert_eq!(
                totals.return_pct.to_string(),
                "-0.07092254707801218325727226919117689477939421351853199700131097548796059510136941451317400574329353202"
            );
        }
    }
    let portfolio = sim.account(id).unwrap().portfolio();
    assert!(portfolio.positions().is_empty());
    assert_eq!(
        portfolio.cash().to_string(),
        "34646.33578785487466778699069598466243611890"
    );
}

#[test]
fn confirmation_ids_cannot_cross_simulations() {
    let (mut first, first_id) = setup("0");
    let original = buy(&mut first, first_id, "1", NOW);
    first.confirm(first_id, original.id, NOW).unwrap();

    let (mut second, second_id) = setup("0");
    let pending = buy(&mut second, second_id, "8", NOW);
    let before = state(&second, second_id);
    assert_eq!(
        second.confirm(first_id, original.id, NOW),
        Err(SimulationError::UnknownAccount)
    );
    assert_eq!(
        second.confirm(second_id, original.id, NOW),
        Err(SimulationError::UnknownPreview)
    );
    assert_eq!(state(&second, second_id), before);
    assert_eq!(
        second.confirm(second_id, pending.id, NOW).unwrap().fill,
        pending.fill
    );
    assert_eq!(
        first.confirm(first_id, pending.id, NOW),
        Err(SimulationError::UnknownPreview)
    );
}

#[test]
fn invalid_receipt_cannot_become_tradable_through_clock_movement() {
    let (mut sim, id) = setup("0");
    let p = buy(&mut sim, id, "1", NOW);
    sim.confirm(id, p.id, NOW).unwrap();
    // Reject a receipt from the future and an already expired receipt even
    // when the next clock reading would put them inside the age window.
    for (received, accepted, later) in [(NOW + 5, NOW, NOW + 5), (NOW, NOW + 91, NOW + 90)] {
        sim.accept_quotes(quotes(received, &[(BTC, "12")]), accepted)
            .unwrap();
        assert!(sim.valuation(id, accepted).unwrap().totals.is_none());
        assert_eq!(
            sim.preview(id, "BTC", BTC, Side::Sell, "1", later),
            Err(SimulationError::Accounting(Error::FreshQuoteRequired))
        );
        assert!(sim.allocation(id, later).unwrap().is_none());
    }
    sim.accept_quotes(quotes(NOW + 92, &[(BTC, "13")]), NOW + 92)
        .unwrap();
    let sale = sim
        .preview(id, "BTC", BTC, Side::Sell, "1", NOW + 92)
        .unwrap();
    assert_eq!(
        sim.confirm(id, sale.id, NOW + 92)
            .unwrap()
            .fill
            .price
            .to_string(),
        "13"
    );
}

#[test]
fn replaying_a_confirmed_id_leaves_a_different_review_pending() {
    let (mut sim, id) = setup("1");
    let first = buy(&mut sim, id, "2", NOW);
    let confirmed = sim.confirm(id, first.id, NOW).unwrap();
    let sell = sim.preview(id, "BTC", BTC, Side::Sell, "0.5", NOW).unwrap();
    assert_eq!(sell.cash_delta.to_string(), "4.95");
    let before = state(&sim, id);
    assert_eq!(sim.confirm(id, first.id, NOW).unwrap(), confirmed);
    assert_eq!(state(&sim, id), before);
    let sale = sim.confirm(id, sell.id, NOW).unwrap();
    assert_eq!(sale.fill, sell.fill);
    assert_eq!(
        sale.fill.realized.to_string(),
        "-0.1000000000000000000000000000000000000000"
    );
}

fn quotes(now: i64, pairs: &[(&str, &str)]) -> Quotes {
    pairs
        .iter()
        .map(|(pair, price)| (pair.to_string(), Quote::new(price, now, false).unwrap()))
        .collect()
}

fn setup(fee: &str) -> (Simulation, AccountId) {
    let mut sim = Simulation::new();
    let id = sim.create_account("Practice", "100", fee, NOW).unwrap();
    sim.accept_quotes(quotes(NOW, &[(BTC, "10"), (ETH, "5")]), NOW)
        .unwrap();
    (sim, id)
}

fn buy(sim: &mut Simulation, id: AccountId, quantity: &str, now: i64) -> Preview {
    sim.preview(id, "BTC", BTC, Side::Buy, quantity, now)
        .unwrap()
}

fn state(sim: &Simulation, id: AccountId) -> (Portfolio, u64, usize) {
    let account = sim.account(id).unwrap();
    (
        account.portfolio().clone(),
        account.revision(),
        account.observations().len(),
    )
}

#[test]
fn preview_matches_precise_fill_without_mutating_balance_or_history() {
    let (mut sim, id) = setup("0.123456");
    let before = state(&sim, id);
    let review = buy(&mut sim, id, "0.123456789012", NOW);
    assert_eq!(state(&sim, id), before);
    assert_eq!(review.account, id);
    assert_eq!(review.account_revision, 0);
    assert_eq!(review.quote_revision, 1);
    assert_eq!(review.quote_received, NOW);
    assert_eq!(review.held_before.to_string(), "0");
    assert_eq!(review.cash_before.to_string(), "100");
    assert_eq!(review.cash_delta.to_string(), "-1.2360920382544265472");
    let confirmed = sim.confirm(id, review.id, NOW + 1).unwrap();
    assert_eq!(confirmed.fill, review.fill);
    assert_eq!(confirmed.account_revision, 1);
    assert_eq!(confirmed.observation.stamp, NOW + 1);
    assert_eq!(
        sim.account(id).unwrap().observations().last().unwrap(),
        &confirmed.observation
    );
}

#[test]
fn preview_partial_and_final_sale_reuse_m1_basis_math() {
    let (mut sim, id) = setup("0");
    let a = buy(&mut sim, id, "0.1", NOW);
    sim.confirm(id, a.id, NOW).unwrap();
    sim.accept_quotes(quotes(NOW + 1, &[(BTC, "20")]), NOW + 1)
        .unwrap();
    let a = buy(&mut sim, id, "0.2", NOW + 1);
    sim.confirm(id, a.id, NOW + 1).unwrap();
    let sell = sim
        .preview(id, "BTC", BTC, Side::Sell, "0.1", NOW + 1)
        .unwrap();
    assert_eq!(sell.held_before.to_string(), "0.3");
    assert_eq!(
        sell.fill.released.to_string(),
        "1.6666666666666666666666666666666666666667"
    );
    assert_eq!(sim.confirm(id, sell.id, NOW + 1).unwrap().fill, sell.fill);
    let last = sim
        .preview(id, "BTC", BTC, Side::Sell, "0.2", NOW + 1)
        .unwrap();
    assert_eq!(
        last.fill.released,
        *sim.account(id).unwrap().portfolio().positions()[BTC].cost()
    );
    sim.confirm(id, last.id, NOW + 1).unwrap();
    assert!(sim.account(id).unwrap().portfolio().positions().is_empty());
}

#[test]
fn changed_price_or_equal_price_at_new_receipt_requires_fresh_review() {
    for price in ["11", "10"] {
        let (mut sim, id) = setup("0.1");
        let preview = buy(&mut sim, id, "1", NOW);
        sim.accept_quotes(quotes(NOW + 1, &[(BTC, price)]), NOW + 1)
            .unwrap();
        let before = state(&sim, id);
        assert_eq!(
            sim.confirm(id, preview.id, NOW + 1),
            Err(SimulationError::PreviewChanged)
        );
        assert_eq!(state(&sim, id), before);
        assert_eq!(
            sim.confirm(id, preview.id, NOW + 1),
            Err(SimulationError::UnknownPreview)
        );
        let new = buy(&mut sim, id, "1", NOW + 1);
        assert_ne!(new.id, preview.id);
        assert_eq!(new.fill.price.to_string(), price);
        sim.confirm(id, new.id, NOW + 1).unwrap();
    }
}

#[test]
fn even_identical_quote_batch_gets_a_new_revision() {
    let (mut sim, id) = setup("0");
    let preview = buy(&mut sim, id, "1", NOW);
    sim.accept_quotes(quotes(NOW, &[(BTC, "10"), (ETH, "5")]), NOW)
        .unwrap();
    assert_eq!(sim.quote_revision(), 2);
    assert_eq!(
        sim.confirm(id, preview.id, NOW),
        Err(SimulationError::PreviewChanged)
    );
}

#[test]
fn quote_valid_at_90_seconds_and_expired_at_91() {
    for age in [90, 91] {
        let (mut sim, id) = setup("0");
        let review = buy(&mut sim, id, "1", NOW + 89);
        let before = state(&sim, id);
        let result = sim.confirm(id, review.id, NOW + age);
        if age == 90 {
            assert_eq!(result.unwrap().fill, review.fill);
        } else {
            assert_eq!(result, Err(SimulationError::PreviewExpired));
            assert_eq!(state(&sim, id), before);
            assert_eq!(
                sim.preview(id, "BTC", BTC, Side::Buy, "1", NOW + age),
                Err(SimulationError::Accounting(Error::FreshQuoteRequired))
            );
        }
    }
}

#[test]
fn fee_edits_invalidate_review_even_if_fee_is_restored() {
    let (mut sim, id) = setup("0.1");
    let preview = buy(&mut sim, id, "1", NOW);
    sim.set_fee(id, "1").unwrap();
    sim.set_fee(id, "0.1").unwrap();
    let before = state(&sim, id);
    assert_eq!(
        sim.confirm(id, preview.id, NOW),
        Err(SimulationError::PreviewChanged)
    );
    assert_eq!(state(&sim, id), before);
    let review = buy(&mut sim, id, "1", NOW);
    assert_eq!(
        sim.set_fee(id, "100"),
        Err(SimulationError::Accounting(Error::InvalidFee))
    );
    assert_eq!(sim.confirm(id, review.id, NOW).unwrap().fill, review.fill);
}

#[test]
fn duplicate_confirmation_returns_original_even_after_more_fills_and_refresh() {
    let (mut sim, id) = setup("0");
    let preview = buy(&mut sim, id, "1", NOW);
    let first = sim.confirm(id, preview.id, NOW).unwrap();
    assert_eq!(sim.confirm(id, preview.id, NOW).unwrap(), first);
    sim.set_fee(id, "0.5").unwrap();
    sim.accept_quotes(quotes(NOW + 100, &[(BTC, "12")]), NOW + 100)
        .unwrap();
    let second = buy(&mut sim, id, "1", NOW + 100);
    sim.confirm(id, second.id, NOW + 100).unwrap();
    let before = state(&sim, id);
    assert_eq!(sim.confirm(id, preview.id, NOW + 100).unwrap(), first);
    assert_eq!(state(&sim, id), before);
}

#[test]
fn cancelled_replaced_and_wrong_account_tokens_cannot_fill() {
    let (mut sim, id) = setup("0");
    let other = sim.create_account("Other", "200", "0", NOW).unwrap();
    let a = buy(&mut sim, id, "1", NOW);
    let b = buy(&mut sim, other, "1", NOW);
    assert_eq!(
        sim.confirm(other, a.id, NOW),
        Err(SimulationError::UnknownPreview)
    );
    assert_eq!(
        sim.cancel(other, a.id),
        Err(SimulationError::UnknownPreview)
    );
    let replacement = buy(&mut sim, id, "2", NOW);
    assert_eq!(
        sim.confirm(id, a.id, NOW),
        Err(SimulationError::UnknownPreview)
    );
    sim.cancel(id, replacement.id).unwrap();
    assert_eq!(
        sim.confirm(id, replacement.id, NOW),
        Err(SimulationError::UnknownPreview)
    );
    sim.confirm(other, b.id, NOW).unwrap();
    assert_eq!(
        sim.confirm(id, b.id, NOW),
        Err(SimulationError::UnknownPreview)
    );
    assert_eq!(
        sim.account(id).unwrap().portfolio().cash().to_string(),
        "100"
    );
    assert_eq!(
        sim.account(other).unwrap().portfolio().cash().to_string(),
        "190"
    );
}

#[test]
fn rejected_preview_does_not_spend_and_supersedes_previous_review() {
    let (mut sim, id) = setup("1");
    let earlier = buy(&mut sim, id, "1", NOW);
    let before = state(&sim, id);
    assert_eq!(
        sim.preview(id, "BTC", BTC, Side::Buy, "10", NOW),
        Err(SimulationError::Accounting(Error::InsufficientCash))
    );
    assert_eq!(state(&sim, id), before);
    assert_eq!(
        sim.confirm(id, earlier.id, NOW),
        Err(SimulationError::UnknownPreview)
    );
    assert_eq!(
        sim.preview(id, "BTC", BTC, Side::Sell, "1", NOW),
        Err(SimulationError::Accounting(Error::InsufficientUnits))
    );
    assert_eq!(state(&sim, id), before);
}

#[test]
fn a_modified_client_preview_cannot_change_stored_fill() {
    let (mut sim, id) = setup("0");
    let original = buy(&mut sim, id, "1", NOW);
    let mut edited = original.clone();
    edited.fill.symbol = "ETH".into();
    edited.fill.pair = ETH.into();
    edited.fill.side = Side::Sell;
    let result = sim.confirm(id, edited.id, NOW).unwrap();
    assert_eq!(result.fill, original.fill);
}

#[test]
fn refresh_failure_invalidates_held_quotes_and_records_gaps_for_all_accounts() {
    let (mut sim, id) = setup("0");
    let other = sim.create_account("Other", "100", "0", NOW).unwrap();
    for account in [id, other] {
        let p = buy(&mut sim, account, "1", NOW);
        sim.confirm(account, p.id, NOW).unwrap();
    }
    let pending = buy(&mut sim, id, "1", NOW);
    sim.accept_quotes(Quotes::new(), NOW + 1).unwrap();
    assert_eq!(
        sim.confirm(id, pending.id, NOW + 1),
        Err(SimulationError::PreviewChanged)
    );
    for account in [id, other] {
        let obs = sim.account(account).unwrap().observations().last().unwrap();
        assert_eq!(obs.total, None);
        assert_eq!(obs.issues[BTC], ObservationIssue::Stale);
        assert!(sim.allocation(account, NOW + 1).unwrap().is_none());
    }
    assert_eq!(
        sim.preview(id, "BTC", BTC, Side::Buy, "1", NOW + 1),
        Err(SimulationError::Accounting(Error::FreshQuoteRequired))
    );
    sim.accept_quotes(quotes(NOW + 2, &[(BTC, "12")]), NOW + 2)
        .unwrap();
    for account in [id, other] {
        let obs = sim.account(account).unwrap().observations().last().unwrap();
        assert_eq!(obs.total.as_ref().unwrap().to_string(), "102");
        assert!(obs.issues.is_empty());
    }
}

#[test]
fn other_stale_holding_does_not_prevent_fresh_target_trade() {
    let (mut sim, id) = setup("0");
    let p = buy(&mut sim, id, "1", NOW);
    sim.confirm(id, p.id, NOW).unwrap();
    sim.accept_quotes(quotes(NOW + 1, &[(ETH, "5")]), NOW + 1)
        .unwrap();
    let p = sim
        .preview(id, "ETH", ETH, Side::Buy, "2", NOW + 1)
        .unwrap();
    let fill = sim.confirm(id, p.id, NOW + 1).unwrap();
    assert_eq!(fill.observation.total, None);
    assert_eq!(fill.observation.issues[BTC], ObservationIssue::Stale);
    assert!(matches!(
        sim.valuation(id, NOW + 1).unwrap().marks[ETH],
        Mark::Priced { .. }
    ));
}

#[test]
fn observations_append_only_at_creation_fills_and_refreshes() {
    let mut sim = Simulation::new();
    let id = sim.create_account("Portfolio", "100", "0", NOW).unwrap();
    assert_eq!(
        sim.account(id).unwrap().observations()[0]
            .total
            .as_ref()
            .unwrap()
            .to_string(),
        "100"
    );
    sim.accept_quotes(quotes(NOW, &[(BTC, "10")]), NOW).unwrap();
    let p = buy(&mut sim, id, "1", NOW);
    sim.confirm(id, p.id, NOW).unwrap();
    sim.set_fee(id, "1").unwrap();
    sim.valuation(id, NOW + 91).unwrap();
    sim.allocation(id, NOW + 91).unwrap();
    let obs = sim.account(id).unwrap().observations();
    assert_eq!(obs.len(), 3);
    assert!(obs.iter().all(|o| o.stamp == NOW));
    sim.accept_quotes(Quotes::new(), NOW + 6000).unwrap();
    sim.accept_quotes(quotes(NOW + 6000, &[(BTC, "11")]), NOW + 6000)
        .unwrap();
    let obs = sim.account(id).unwrap().observations();
    assert_eq!(obs.len(), 5);
    assert!(obs[3].total.is_none());
    assert_eq!(obs[4].total.as_ref().unwrap().to_string(), "101");
}

#[test]
fn pre_creation_clock_reversal_is_atomic_across_accounts_and_quotes() {
    let (mut sim, id) = setup("0");
    let other = sim.create_account("Second", "100", "0", NOW + 10).unwrap();
    let pending = buy(&mut sim, id, "1", NOW);
    let a = state(&sim, id);
    let b = state(&sim, other);
    let rev = sim.quote_revision();
    assert_eq!(
        sim.accept_quotes(quotes(NOW, &[(BTC, "1")]), NOW),
        Err(SimulationError::ClockBeforeCreation)
    );
    assert_eq!(state(&sim, id), a);
    assert_eq!(state(&sim, other), b);
    assert_eq!(sim.quote_revision(), rev);
    assert_eq!(
        sim.valuation(other, NOW),
        Err(SimulationError::ClockBeforeCreation)
    );
    assert_eq!(
        sim.preview(other, "BTC", BTC, Side::Buy, "1", NOW),
        Err(SimulationError::ClockBeforeCreation)
    );
    assert_eq!(
        sim.confirm(id, pending.id, NOW - 1),
        Err(SimulationError::ClockBeforeCreation)
    );
    assert_eq!(state(&sim, id), a);
}

#[test]
fn backward_clock_after_creation_requires_new_preview() {
    let (mut sim, id) = setup("0");
    let p = buy(&mut sim, id, "1", NOW + 5);
    assert_eq!(
        sim.confirm(id, p.id, NOW + 4),
        Err(SimulationError::PreviewExpired)
    );
    // Legacy ledger permits observations earlier than the previous one if
    // they are still at or after account creation.
    sim.accept_quotes(quotes(NOW + 5, &[(BTC, "10")]), NOW + 5)
        .unwrap();
    sim.accept_quotes(quotes(NOW + 4, &[(BTC, "10")]), NOW + 4)
        .unwrap();
    assert_eq!(
        sim.account(id)
            .unwrap()
            .observations()
            .last()
            .unwrap()
            .stamp,
        NOW + 4
    );
}

#[test]
fn account_creation_validates_name_and_isolates_first_observation() {
    let (mut sim, id) = setup("0");
    assert_eq!(sim.account(id).unwrap().name(), "Practice");
    assert_eq!(
        sim.create_account(" Practice ", "10", "0", NOW),
        Err(SimulationError::DuplicateName)
    );
    assert_eq!(
        sim.create_account(" ", "10", "0", NOW),
        Err(SimulationError::InvalidName)
    );
    assert_eq!(
        sim.create_account(&"a".repeat(49), "10", "0", NOW),
        Err(SimulationError::InvalidName)
    );
    assert_eq!(
        sim.create_account("Invalid", "0", "0", NOW),
        Err(SimulationError::Accounting(Error::InvalidCapital))
    );
    let late = sim.create_account("New", "12.34", "0", NOW + 600).unwrap();
    let a = sim.account(late).unwrap();
    assert_eq!(a.created(), NOW + 600);
    assert_eq!(a.observations().len(), 1);
    assert_eq!(
        a.observations()[0].total.as_ref().unwrap().to_string(),
        "12.34"
    );
    let another = Simulation::new();
    assert!(matches!(
        another.account(id),
        Err(SimulationError::UnknownAccount)
    ));
}

#[test]
fn allocations_sort_numerically_and_group_other_without_dropping_positions() {
    let mut sim = Simulation::new();
    let id = sim.create_account("Allocation", "100", "0", NOW).unwrap();
    let pairs = [
        ("AUSD", "1"),
        ("BUSD", "10"),
        ("CUSD", "9"),
        ("DUSD", "2.0"),
        ("EUSD", "2.00"),
        ("FUSD", "2"),
        ("GUSD", "0.5"),
    ];
    sim.accept_quotes(quotes(NOW, &pairs), NOW).unwrap();
    for (pair, _) in pairs {
        let p = sim
            .preview(
                id,
                pair.strip_suffix("USD").unwrap(),
                pair,
                Side::Buy,
                "1",
                NOW,
            )
            .unwrap();
        sim.confirm(id, p.id, NOW).unwrap();
    }
    let slices = sim.allocation(id, NOW).unwrap().unwrap();
    assert_eq!(slices.len(), 7);
    assert_eq!(slices[0].kind, AllocationKind::Cash);
    assert_eq!(slices[0].value.to_string(), "73.50");
    let symbols: Vec<_> = slices[1..6]
        .iter()
        .map(|s| match &s.kind {
            AllocationKind::Holding { symbol, .. } => symbol.as_str(),
            _ => panic!("expected holding"),
        })
        .collect();
    assert_eq!(symbols, ["B", "C", "D", "E", "F"]);
    assert_eq!(slices[6].kind, AllocationKind::Other);
    assert_eq!(slices[6].value.to_string(), "1.5");
    assert_eq!(slices[6].percent.to_string(), "1.5");
    assert_eq!(sim.account(id).unwrap().portfolio().positions().len(), 7);
    assert!(sim.allocation(id, NOW + 91).unwrap().is_none());
}

#[test]
fn cash_only_and_fully_invested_allocations_have_no_empty_buckets() {
    let (mut sim, id) = setup("0");
    let slices = sim.allocation(id, NOW).unwrap().unwrap();
    assert_eq!(slices.len(), 1);
    assert_eq!(slices[0].kind, AllocationKind::Cash);
    assert_eq!(slices[0].percent.to_string(), "100");
    let p = buy(&mut sim, id, "10", NOW);
    sim.confirm(id, p.id, NOW).unwrap();
    let slices = sim.allocation(id, NOW).unwrap().unwrap();
    assert_eq!(slices.len(), 1);
    assert!(matches!(slices[0].kind, AllocationKind::Holding { .. }));
    assert_eq!(slices[0].percent.to_string(), "100");
}

#[test]
fn cached_and_future_quotes_cannot_be_reviewed() {
    let (mut sim, id) = setup("0");
    for (received, cached) in [(NOW, true), (NOW + 1, false)] {
        let fresh_batch = Quotes::from([(BTC.into(), Quote::new("10", received, cached).unwrap())]);
        sim.accept_quotes(fresh_batch, NOW).unwrap();
        let before = state(&sim, id);
        assert_eq!(
            sim.preview(id, "BTC", BTC, Side::Buy, "1", NOW),
            Err(SimulationError::Accounting(Error::FreshQuoteRequired))
        );
        assert_eq!(state(&sim, id), before);
    }
}

#[test]
fn preview_and_confirmation_preserve_tiny_commission_and_cash_delta() {
    let mut sim = Simulation::new();
    let id = sim.create_account("Tiny", "1", "0.000001", NOW).unwrap();
    sim.accept_quotes(quotes(NOW, &[(BTC, "1e-18")]), NOW)
        .unwrap();
    let p = buy(&mut sim, id, "1e-12", NOW);
    assert_eq!(
        p.fill.commission.to_string(),
        format!("0.{}1", "0".repeat(37))
    );
    assert_eq!(
        p.cash_delta.to_string(),
        format!("-0.{}100000001", "0".repeat(29))
    );
    let result = sim.confirm(id, p.id, NOW).unwrap();
    assert_eq!(result.fill, p.fill);
}
