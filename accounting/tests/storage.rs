use rusqlite::Connection;
#[path = "storage/history.rs"]
mod history;
use std::{
    fs,
    path::PathBuf,
    sync::{
        Arc, Barrier,
        atomic::{AtomicU64, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use terminal_accounting::{
    AccountId, Confirmation, Error, Mark, ObservationIssue, PreviewId, Quote, Quotes, Side,
    Simulation, SimulationError, SqliteSimulation, StorageError,
};

const NOW: i64 = 1_800_000_000;
const BTC: &str = "XBTUSD";
const ETH: &str = "ETHUSD";

struct TestDb(PathBuf);

impl TestDb {
    fn new() -> Self {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let directory = std::env::temp_dir().join(format!(
            "terminal-m3-{}-{nonce}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&directory).unwrap();
        Self(directory)
    }

    fn path(&self) -> PathBuf {
        self.0.join("v2.sqlite3")
    }

    fn open(&self) -> SqliteSimulation {
        SqliteSimulation::open(self.path()).unwrap()
    }

    fn raw(&self) -> Connection {
        Connection::open(self.path()).unwrap()
    }
}

impl Drop for TestDb {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn quotes(now: i64, pairs: &[(&str, &str)]) -> Quotes {
    pairs
        .iter()
        .map(|(pair, price)| (pair.to_string(), Quote::new(price, now, false).unwrap()))
        .collect()
}

fn buy(store: &mut SqliteSimulation, id: AccountId, quantity: &str, now: i64) -> Confirmation {
    let preview = store
        .preview(id, "BTC", BTC, Side::Buy, quantity, || now)
        .unwrap();
    store.confirm(id, preview.id, || now).unwrap()
}

fn setup(db: &TestDb) -> (SqliteSimulation, AccountId) {
    let mut store = db.open();
    let id = store
        .create_account(" Paper ", "10000", "0", || NOW)
        .unwrap();
    store
        .accept_quotes(quotes(NOW, &[(BTC, "1")]), || NOW)
        .unwrap();
    (store, id)
}

#[test]
fn two_accounts_restart_with_every_durable_row_and_exact_amounts() {
    let db = TestDb::new();
    let mut store = db.open();
    let a = store
        .create_account(" First ", "34567.890123456789", "0.234567", || NOW)
        .unwrap();
    let b = store
        .create_account("Second", "10000", "0.000001", || NOW)
        .unwrap();
    store
        .accept_quotes(
            quotes(
                NOW,
                &[
                    (BTC, "1234.123456789012345678"),
                    (ETH, "0.000000000000000001"),
                ],
            ),
            || NOW,
        )
        .unwrap();
    buy(&mut store, a, "0.123456789012", NOW);
    let review = store
        .preview(b, "ETH", ETH, Side::Buy, "0.000000000001", || NOW)
        .unwrap();
    let tiny = store.confirm(b, review.id, || NOW).unwrap();
    assert_eq!(
        tiny.fill.commission.to_string(),
        "0.00000000000000000000000000000000000001"
    );
    store
        .accept_quotes(quotes(NOW, &[(BTC, "987.987654321098765432")]), || NOW)
        .unwrap();
    buy(&mut store, a, "0.543210987654", NOW);
    store
        .accept_quotes(quotes(NOW, &[(BTC, "1000.000000000000000001")]), || NOW)
        .unwrap();
    let review = store
        .preview(a, "BTC", BTC, Side::Sell, "0.222222222222", || NOW)
        .unwrap();
    let sale = store.confirm(a, review.id, || NOW).unwrap();
    assert_eq!(
        sale.fill.realized.to_string(),
        "-8.5196360649315593662686291197198054213386"
    );
    assert_eq!(
        store.account(a).unwrap().portfolio.positions()[BTC]
            .cost()
            .to_string(),
        "460.4423465257526056286752779274580658022814"
    );
    store.set_fee(a, "1.000000").unwrap();
    store.accept_quotes(Quotes::new(), || NOW).unwrap();
    let accounts = store.accounts().unwrap();
    let trades = [store.trades(a).unwrap(), store.trades(b).unwrap()];
    let observations = [
        store.observations(a).unwrap(),
        store.observations(b).unwrap(),
    ];
    assert_eq!(accounts[0].name, "First");
    assert_eq!(accounts[0].revision, 4);
    assert_eq!(
        observations[1].last().unwrap().observation.issues[ETH],
        ObservationIssue::Stale
    );
    assert!(observations[1].last().unwrap().observation.total.is_none());
    drop(store);

    let mut store = db.open();
    assert_eq!(store.accounts().unwrap(), accounts);
    assert_eq!([store.trades(a).unwrap(), store.trades(b).unwrap()], trades);
    assert_eq!(
        [
            store.observations(a).unwrap(),
            store.observations(b).unwrap()
        ],
        observations
    );
    assert_eq!(
        store
            .confirm(b, tiny.id, || panic!("retry uses committed clock"))
            .unwrap(),
        tiny
    );
    assert_eq!(store.confirm(a, sale.id, || NOW + 1000).unwrap(), sale);
    assert!(matches!(
        store.valuation(a, NOW).unwrap().marks[BTC],
        Mark::Missing
    ));
    assert!(store.allocation(a, NOW).unwrap().is_none());
    assert!(matches!(
        store.preview(a, "BTC", BTC, Side::Buy, "1", || NOW),
        Err(StorageError::Simulation(SimulationError::Accounting(
            Error::FreshQuoteRequired
        )))
    ));
    let raw = db.raw();
    for (table, column) in [
        ("portfolios", "cash"),
        ("positions", "cost"),
        ("trades", "commission"),
        ("valuations", "total"),
    ] {
        let invalid: i64 = raw.query_row(&format!("SELECT count(*) FROM {table} WHERE {column} IS NOT NULL AND typeof({column}) <> 'text'"), [], |r| r.get(0)).unwrap();
        assert_eq!(invalid, 0);
    }
}

#[test]
fn competing_six_thousand_buys_commit_exactly_once() {
    let db = TestDb::new();
    let (mut first, id) = setup(&db);
    let a = first
        .preview(id, "BTC", BTC, Side::Buy, "6000", || NOW)
        .unwrap();
    let mut second = db.open();
    second
        .accept_quotes(quotes(NOW, &[(BTC, "1")]), || NOW)
        .unwrap();
    let b = second
        .preview(id, "BTC", BTC, Side::Buy, "6000", || NOW)
        .unwrap();
    assert_eq!(a.account_revision, b.account_revision);
    let barrier = Arc::new(Barrier::new(2));
    let handles = [(first, a), (second, b)].map(|(mut store, preview)| {
        let barrier = barrier.clone();
        thread::spawn(move || {
            barrier.wait();
            store.confirm(id, preview.id, || NOW)
        })
    });
    let results = handles.map(|worker| worker.join().unwrap());
    assert_eq!(results.iter().filter(|r| r.is_ok()).count(), 1);
    assert_eq!(
        results
            .iter()
            .filter(|r| matches!(
                r,
                Err(StorageError::Simulation(SimulationError::PreviewChanged))
            ))
            .count(),
        1
    );
    let mut store = db.open();
    let account = store.account(id).unwrap();
    assert_eq!(account.portfolio.cash().to_string(), "4000");
    assert_eq!(
        account.portfolio.positions()[BTC].units().to_string(),
        "6000"
    );
    assert_eq!(store.trades(id).unwrap().len(), 1);
    assert_eq!(store.observations(id).unwrap().len(), 4);
    store
        .accept_quotes(quotes(NOW, &[(BTC, "1")]), || NOW)
        .unwrap();
    assert!(matches!(
        store.preview(id, "BTC", BTC, Side::Buy, "6000", || NOW),
        Err(StorageError::Simulation(SimulationError::Accounting(
            Error::InsufficientCash
        )))
    ));
}

#[test]
fn final_valuation_insert_failure_rolls_back_fill_and_allows_safe_retry() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    buy(&mut store, id, "2", NOW);
    store
        .accept_quotes(quotes(NOW, &[(BTC, "3")]), || NOW)
        .unwrap();
    let preview = store
        .preview(id, "BTC", BTC, Side::Sell, "1", || NOW)
        .unwrap();
    let before = store.account(id).unwrap();
    let trades = store.trades(id).unwrap();
    let observations = store.observations(id).unwrap();
    let raw = db.raw();
    raw.execute_batch("CREATE TRIGGER fail_valuation BEFORE INSERT ON valuations WHEN NEW.trade_id IS NOT NULL BEGIN SELECT RAISE(ABORT, 'injected valuation failure'); END;").unwrap();
    assert!(matches!(
        store.confirm(id, preview.id, || NOW),
        Err(StorageError::Database(_))
    ));
    assert_eq!(store.account(id).unwrap(), before);
    assert_eq!(store.trades(id).unwrap(), trades);
    assert_eq!(store.observations(id).unwrap(), observations);
    let mut reopened = db.open();
    assert_eq!(reopened.account(id).unwrap(), before);
    assert_eq!(reopened.trades(id).unwrap(), trades);
    assert_eq!(reopened.observations(id).unwrap(), observations);
    raw.execute_batch("DROP TRIGGER fail_valuation").unwrap();
    let confirmation = store.confirm(id, preview.id, || NOW).unwrap();
    assert_eq!(
        confirmation.fill.realized.to_string(),
        "2.0000000000000000000000000000000000000000"
    );
    assert_eq!(store.trades(id).unwrap().len(), trades.len() + 1);
    assert_eq!(
        store.observations(id).unwrap().len(),
        observations.len() + 1
    );
    assert_eq!(
        reopened.confirm(id, preview.id, || NOW + 1000).unwrap(),
        confirmation
    );
}

#[test]
fn repeated_confirmation_ids_survive_restart_and_do_not_consume_new_reviews() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    let first = buy(&mut store, id, "1e2", NOW);
    let first_id = first.id.get();
    let account_id = id.get();
    let cancelled = store
        .preview(id, "BTC", BTC, Side::Buy, "1", || NOW)
        .unwrap();
    store.cancel(id, cancelled.id).unwrap();
    let pending = store
        .preview(id, "BTC", BTC, Side::Buy, "1", || NOW)
        .unwrap();
    drop(store);
    let mut store = db.open();
    let id = AccountId::from_raw(account_id).unwrap();
    let first_id = PreviewId::from_raw(first_id).unwrap();
    assert!(matches!(
        store.confirm(id, pending.id, || NOW),
        Err(StorageError::Simulation(SimulationError::UnknownPreview))
    ));
    store
        .accept_quotes(quotes(NOW, &[(BTC, "1")]), || NOW)
        .unwrap();
    let next = store
        .preview(id, "BTC", BTC, Side::Buy, "1", || NOW)
        .unwrap();
    assert!(next.id > pending.id && pending.id > cancelled.id && cancelled.id > first.id);
    for _ in 0..5 {
        assert_eq!(store.confirm(id, first_id, || NOW + 1000).unwrap(), first);
    }
    assert_eq!(store.trades(id).unwrap().len(), 1);
    store.confirm(id, next.id, || NOW).unwrap();
    assert_eq!(store.trades(id).unwrap().len(), 2);
    assert_eq!(
        store.account(id).unwrap().portfolio.cash().to_string(),
        "9899"
    );
}

#[test]
fn simultaneous_duplicate_confirmations_return_same_committed_result() {
    let db = TestDb::new();
    let (mut first, id) = setup(&db);
    let review = first
        .preview(id, "BTC", BTC, Side::Buy, "2", || NOW)
        .unwrap();
    let mut second = db.open();
    let (locked_tx, locked_rx) = mpsc::channel();
    let (release_tx, release_rx) = mpsc::channel();
    let (retry_tx, retry_rx) = mpsc::channel();
    let preview_id = review.id;
    let writer = thread::spawn(move || {
        first
            .confirm(id, preview_id, || {
                locked_tx.send(()).unwrap();
                release_rx.recv().unwrap();
                NOW
            })
            .unwrap()
    });
    locked_rx.recv().unwrap();
    let retry = thread::spawn(move || {
        retry_tx.send(()).unwrap();
        second
            .confirm(id, preview_id, || panic!("duplicate sampled clock"))
            .unwrap()
    });
    retry_rx.recv().unwrap();
    release_tx.send(()).unwrap();
    assert_eq!(writer.join().unwrap(), retry.join().unwrap());
    let mut store = db.open();
    assert_eq!(store.trades(id).unwrap().len(), 1);
    assert_eq!(store.observations(id).unwrap().len(), 3);
}

#[test]
fn refresh_failure_rolls_back_every_account_and_preserves_quote_revision() {
    let db = TestDb::new();
    let (mut store, a) = setup(&db);
    let b = store.create_account("Second", "100", "0", || NOW).unwrap();
    buy(&mut store, a, "2", NOW);
    let review = store
        .preview(a, "BTC", BTC, Side::Buy, "1", || NOW)
        .unwrap();
    let before_a = store.observations(a).unwrap();
    let before_b = store.observations(b).unwrap();
    let raw = db.raw();
    raw.execute_batch("CREATE TRIGGER fail_second BEFORE INSERT ON valuations WHEN NEW.portfolio_id = (SELECT id FROM portfolios WHERE name = 'Second') BEGIN SELECT RAISE(ABORT, 'injected refresh failure'); END;").unwrap();
    assert!(matches!(
        store.accept_quotes(Quotes::new(), || NOW),
        Err(StorageError::Database(_))
    ));
    assert_eq!(store.observations(a).unwrap(), before_a);
    assert_eq!(store.observations(b).unwrap(), before_b);
    assert!(store.valuation(a, NOW).unwrap().totals.is_some());
    raw.execute_batch("DROP TRIGGER fail_second").unwrap();
    store.confirm(a, review.id, || NOW).unwrap();
    store.accept_quotes(Quotes::new(), || NOW).unwrap();
    assert_eq!(
        store
            .observations(a)
            .unwrap()
            .last()
            .unwrap()
            .observation
            .issues[BTC],
        ObservationIssue::Stale
    );
    assert!(
        store
            .observations(b)
            .unwrap()
            .last()
            .unwrap()
            .observation
            .total
            .is_some()
    );
}

#[test]
fn account_revision_is_reread_and_preview_cannot_spend_after_fee_edit() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    let review = store
        .preview(id, "BTC", BTC, Side::Buy, "10000", || NOW)
        .unwrap();
    let mut second = db.open();
    second.set_fee(id, "1").unwrap();
    assert!(matches!(
        store.confirm(id, review.id, || NOW),
        Err(StorageError::Simulation(SimulationError::PreviewChanged))
    ));
    assert!(matches!(
        store.confirm(id, review.id, || NOW),
        Err(StorageError::Simulation(SimulationError::UnknownPreview))
    ));
    assert!(matches!(
        store.preview(id, "BTC", BTC, Side::Buy, "10000", || NOW),
        Err(StorageError::Simulation(SimulationError::Accounting(
            Error::InsufficientCash
        )))
    ));
    assert_eq!(
        store.account(id).unwrap().portfolio.fee_pct().to_string(),
        "1"
    );
    assert!(store.trades(id).unwrap().is_empty());
}

#[test]
fn confirmation_clock_is_sampled_after_write_lock_and_expiry_is_atomic() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    let preview = store
        .preview(id, "BTC", BTC, Side::Buy, "1", || NOW)
        .unwrap();
    let raw = db.raw();
    raw.execute_batch("BEGIN IMMEDIATE").unwrap();
    let (started_tx, started_rx) = mpsc::channel();
    let (clock_tx, clock_rx) = mpsc::channel();
    let worker = thread::spawn(move || {
        started_tx.send(()).unwrap();
        store.confirm(id, preview.id, || {
            clock_tx.send(()).unwrap();
            NOW + 91
        })
    });
    started_rx.recv().unwrap();
    assert!(clock_rx.recv_timeout(Duration::from_millis(100)).is_err());
    raw.execute_batch("COMMIT").unwrap();
    clock_rx.recv_timeout(Duration::from_secs(5)).unwrap();
    assert!(matches!(
        worker.join().unwrap(),
        Err(StorageError::Simulation(SimulationError::PreviewExpired))
    ));
    let mut store = db.open();
    assert!(store.trades(id).unwrap().is_empty());
    assert_eq!(store.observations(id).unwrap().len(), 2);
    assert_eq!(
        store.account(id).unwrap().portfolio.cash().to_string(),
        "10000"
    );
}

#[test]
fn invalid_creation_clocks_quotes_and_cancel_leave_no_durable_mutations() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    assert!(matches!(
        store.create_account("Paper", "100", "0", || NOW),
        Err(StorageError::Simulation(SimulationError::DuplicateName))
    ));
    assert!(matches!(
        store.create_account(" ", "100", "0", || NOW),
        Err(StorageError::Simulation(SimulationError::InvalidName))
    ));
    assert!(matches!(
        store.create_account("Invalid", "0", "0", || NOW),
        Err(StorageError::Simulation(SimulationError::Accounting(
            Error::InvalidCapital
        )))
    ));
    let before = store.observations(id).unwrap();
    let account = store.account(id).unwrap();
    assert!(matches!(
        store.accept_quotes(Quotes::new(), || NOW - 1),
        Err(StorageError::Simulation(
            SimulationError::ClockBeforeCreation
        ))
    ));
    let review = store
        .preview(id, "BTC", BTC, Side::Buy, "1", || NOW)
        .unwrap();
    store.cancel(id, review.id).unwrap();
    assert!(matches!(
        store.confirm(id, review.id, || NOW),
        Err(StorageError::Simulation(SimulationError::UnknownPreview))
    ));
    assert_eq!(store.accounts().unwrap(), vec![account]);
    assert_eq!(store.observations(id).unwrap(), before);
    assert!(store.trades(id).unwrap().is_empty());
}

#[test]
fn schema_refuses_foreign_and_future_databases_without_mutating_them() {
    for (sql, foreign) in [
        (
            "CREATE TABLE legacy(id INTEGER PRIMARY KEY); INSERT INTO legacy VALUES (1)",
            true,
        ),
        ("PRAGMA user_version=99", false),
    ] {
        let db = TestDb::new();
        let raw = db.raw();
        raw.execute_batch(sql).unwrap();
        drop(raw);
        let bytes = fs::read(db.path()).unwrap();
        let result = SqliteSimulation::open(db.path());
        if foreign {
            assert!(matches!(result, Err(StorageError::ForeignDatabase)));
        } else {
            assert!(matches!(result, Err(StorageError::UnsupportedSchema(99))));
        }
        assert_eq!(fs::read(db.path()).unwrap(), bytes);
    }
}

#[test]
fn malformed_persisted_amount_fails_before_a_trade() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    let raw = db.raw();
    raw.execute("UPDATE portfolios SET cash = '1e1000'", [])
        .unwrap();
    assert!(matches!(store.account(id), Err(StorageError::Corrupt(_))));
    assert!(
        store
            .preview(id, "BTC", BTC, Side::Buy, "1", || NOW)
            .is_err()
    );
    let count: i64 = raw
        .query_row("SELECT count(*) FROM trades", [], |r| r.get(0))
        .unwrap();
    assert_eq!(count, 0);
}

#[test]
fn accepted_quotes_preserve_expiry_boundaries_and_partial_valuation_gaps() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    let review = store
        .preview(id, "BTC", BTC, Side::Buy, "1e2", || NOW)
        .unwrap();
    let result = store.confirm(id, review.id, || NOW + 90).unwrap();
    assert_eq!(review.fill, result.fill);
    assert!(matches!(
        store.preview(id, "BTC", BTC, Side::Buy, "1", || NOW + 91),
        Err(StorageError::Simulation(SimulationError::Accounting(
            Error::FreshQuoteRequired
        )))
    ));
    store
        .accept_quotes(quotes(NOW + 91, &[(ETH, "2")]), || NOW + 91)
        .unwrap();
    let review = store
        .preview(id, "ETH", ETH, Side::Buy, "1", || NOW + 91)
        .unwrap();
    let result = store.confirm(id, review.id, || NOW + 91).unwrap();
    assert_eq!(result.observation.issues[BTC], ObservationIssue::Stale);
    assert!(result.observation.total.is_none());
    assert!(store.allocation(id, NOW + 91).unwrap().is_none());
    drop(store);
    let mut store = db.open();
    store
        .accept_quotes(quotes(NOW + 92, &[(ETH, "2")]), || NOW + 92)
        .unwrap();
    assert_eq!(
        store
            .observations(id)
            .unwrap()
            .last()
            .unwrap()
            .observation
            .issues[BTC],
        ObservationIssue::Missing
    );
    store
        .accept_quotes(quotes(NOW + 93, &[(BTC, "1"), (ETH, "2")]), || NOW + 93)
        .unwrap();
    assert!(store.allocation(id, NOW + 93).unwrap().is_some());
    let cached = Quotes::from([(BTC.into(), Quote::new("1", NOW + 94, true).unwrap())]);
    store.accept_quotes(cached, || NOW + 94).unwrap();
    assert!(matches!(
        store.preview(id, "BTC", BTC, Side::Buy, "1", || NOW + 94),
        Err(StorageError::Simulation(SimulationError::Accounting(
            Error::FreshQuoteRequired
        )))
    ));
}

#[test]
fn failed_initial_observation_leaves_no_account_and_same_name_can_be_retried() {
    let db = TestDb::new();
    let mut store = db.open();
    let raw = db.raw();
    raw.execute_batch("CREATE TRIGGER fail_create BEFORE INSERT ON valuations BEGIN SELECT RAISE(ABORT, 'creation failed'); END;").unwrap();
    assert!(matches!(
        store.create_account("New", "100", "0", || NOW),
        Err(StorageError::Database(_))
    ));
    assert!(store.accounts().unwrap().is_empty());
    raw.execute_batch("DROP TRIGGER fail_create").unwrap();
    let id = store.create_account("New", "100", "0", || NOW).unwrap();
    assert_eq!(store.accounts().unwrap().len(), 1);
    assert_eq!(store.observations(id).unwrap().len(), 1);
}

#[test]
fn busy_database_returns_typed_error_without_sampling_clock_or_spending() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    let review = store
        .preview(id, "BTC", BTC, Side::Buy, "1", || NOW)
        .unwrap();
    let raw = db.raw();
    raw.execute_batch("BEGIN IMMEDIATE").unwrap();
    assert!(matches!(
        store.confirm(id, review.id, || panic!("clock sampled without lock")),
        Err(StorageError::Busy)
    ));
    raw.execute_batch("ROLLBACK").unwrap();
    assert!(store.trades(id).unwrap().is_empty());
    assert_eq!(
        store.account(id).unwrap().portfolio.cash().to_string(),
        "10000"
    );
    store.confirm(id, review.id, || NOW).unwrap();
    assert_eq!(store.trades(id).unwrap().len(), 1);
}

#[test]
fn persisted_lifecycle_matches_memory_through_restarts_and_final_liquidation() {
    let db = TestDb::new();
    let mut store = db.open();
    let id = store
        .create_account("Parity", "10000", "0.123456", || NOW)
        .unwrap();
    let mut oracle = Simulation::new();
    let reference = oracle
        .create_account("Parity", "10000", "0.123456", NOW)
        .unwrap();
    let mut seed = 817u64;
    for i in 0..120 {
        seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
        let now = NOW + i;
        let (symbol, pair) = if seed.is_multiple_of(2) {
            ("BTC", BTC)
        } else {
            ("ETH", ETH)
        };
        let price = format!("{}.123456789012345678", seed % 100 + 1);
        let prices = quotes(now, &[(BTC, &price), (ETH, &price)]);
        store.accept_quotes(prices.clone(), || now).unwrap();
        oracle.accept_quotes(prices, now).unwrap();
        let held = oracle
            .account(reference)
            .unwrap()
            .portfolio()
            .positions()
            .contains_key(pair);
        let side = if held && seed.is_multiple_of(3) {
            Side::Sell
        } else {
            Side::Buy
        };
        let q = "0.123456789012";
        let expected = oracle
            .preview(reference, symbol, pair, side, q, now)
            .unwrap();
        let actual = store.preview(id, symbol, pair, side, q, || now).unwrap();
        assert_eq!(actual.fill, expected.fill);
        let expected = oracle.confirm(reference, expected.id, now).unwrap();
        let actual = store.confirm(id, actual.id, || now).unwrap();
        assert_eq!(actual.fill, expected.fill);
        assert_eq!(actual.observation, expected.observation);
        assert_eq!(
            &store.account(id).unwrap().portfolio,
            oracle.account(reference).unwrap().portfolio()
        );
        assert_eq!(
            store.valuation(id, now).unwrap(),
            oracle.valuation(reference, now).unwrap()
        );
        if i % 10 == 0 {
            drop(store);
            store = db.open();
        }
    }
    let now = NOW + 121;
    let prices = quotes(now, &[(BTC, "50"), (ETH, "50")]);
    store.accept_quotes(prices.clone(), || now).unwrap();
    oracle.accept_quotes(prices, now).unwrap();
    for (symbol, pair) in [("BTC", BTC), ("ETH", ETH)] {
        let quantity = oracle.account(reference).unwrap().portfolio().positions()[pair]
            .units()
            .to_string();
        let expected = oracle
            .preview(reference, symbol, pair, Side::Sell, &quantity, now)
            .unwrap();
        let actual = store
            .preview(id, symbol, pair, Side::Sell, &quantity, || now)
            .unwrap();
        assert_eq!(
            store.confirm(id, actual.id, || now).unwrap().fill,
            oracle.confirm(reference, expected.id, now).unwrap().fill
        );
    }
    let account = store.account(id).unwrap();
    assert!(account.portfolio.positions().is_empty());
    assert_eq!(
        &account.portfolio,
        oracle.account(reference).unwrap().portfolio()
    );
    let observations: Vec<_> = store
        .observations(id)
        .unwrap()
        .into_iter()
        .map(|r| r.observation)
        .collect();
    assert_eq!(
        observations,
        oracle.account(reference).unwrap().observations()
    );
    assert_eq!(store.trades(id).unwrap().len(), 122);
}
