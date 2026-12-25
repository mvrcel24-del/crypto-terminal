use super::*;
use serde_json::Value;
use std::io::{BufRead, BufReader};
use terminal_accounting::MAX_PAGE_SIZE;

fn check_export(store: &mut SqliteSimulation, id: AccountId, path: &std::path::Path, name: &str) {
    let reference: Value = serde_json::from_str(include_str!("../csv_reference.json")).unwrap();
    let expected = reference[name].as_str().unwrap();
    let count = store.export_csv(id, path).unwrap();
    assert_eq!(fs::read(path).unwrap(), expected.as_bytes(), "{name}");
    assert_eq!(count, store.trades(id).unwrap().len(), "{name}");
}

#[test]
fn python_exports_match_all_successful_fixture_fills() {
    let db = TestDb::new();
    let mut store = db.open();
    let reference: Value = serde_json::from_str(include_str!("../reference.json")).unwrap();
    let start = reference["now"].as_i64().unwrap();
    let mut fills = 0;
    for case in reference["cases"].as_array().unwrap() {
        if case.get("error").is_some() {
            continue;
        }
        let name = case["name"].as_str().unwrap();
        let id = store
            .create_account(
                name,
                case["capital"].as_str().unwrap(),
                case["fee"].as_str().unwrap(),
                || start,
            )
            .unwrap();
        for (i, step) in case["steps"].as_array().unwrap().iter().enumerate() {
            let now = start + i as i64 + 1;
            if step.get("error").is_some() {
                continue;
            }
            if step["action"] == "fee" {
                store.set_fee(id, step["rate"].as_str().unwrap()).unwrap();
            } else if step.get("fill").is_some() {
                let pair = step["pair"].as_str().unwrap();
                let quote = &step["quotes"][pair];
                let price = quote[0].as_str().unwrap();
                let received = now - quote[1].as_i64().unwrap();
                store
                    .accept_quotes(quotes(received, &[(pair, price)]), || now)
                    .unwrap();
                let side = if step["action"] == "BUY" {
                    Side::Buy
                } else {
                    Side::Sell
                };
                let preview = store
                    .preview(
                        id,
                        step["symbol"].as_str().unwrap(),
                        pair,
                        side,
                        step["quantity"].as_str().unwrap(),
                        || now,
                    )
                    .unwrap();
                store.confirm(id, preview.id, || now).unwrap();
                fills += 1;
            }
        }
        check_export(&mut store, id, &db.0.join("trades.csv"), name);
        let full = store.trades(id).unwrap();
        let mut cursor = None;
        for chunk in full.iter().rev().collect::<Vec<_>>().chunks(3) {
            let page = store.trade_page(id, cursor, 3).unwrap();
            assert_eq!(page.trades.len(), chunk.len());
            for (trade, record) in page.trades.iter().zip(chunk) {
                assert_eq!(trade.id, record.id);
                assert_eq!(trade.stamp, record.confirmation.observation.stamp);
                assert_eq!(trade.fill, record.confirmation.fill);
            }
            cursor = page.next_cursor;
        }
        assert!(cursor.is_none());
    }
    assert_eq!(fills, 70);
}

fn interleaved(db: &TestDb) -> (SqliteSimulation, AccountId, AccountId) {
    let mut store = db.open();
    let first = store
        .create_account("First", "10000", "1.00", || NOW)
        .unwrap();
    let second = store
        .create_account("Second", "10000", "0.000001", || NOW)
        .unwrap();
    for (account, quantity) in [
        (first, "2"),
        (second, "1e-12"),
        (first, "1.00"),
        (second, "2e-12"),
        (first, "0.1"),
        (first, "0.01"),
    ] {
        let price = if account == first { "100" } else { "1e-18" };
        store
            .accept_quotes(quotes(NOW, &[(BTC, price)]), || NOW)
            .unwrap();
        buy(&mut store, account, quantity, NOW);
    }
    (store, first, second)
}

#[test]
fn same_second_pages_and_exports_are_isolated_across_restart() {
    let db = TestDb::new();
    let (mut store, first, second) = interleaved(&db);
    let page = store.trade_page(first, None, 2).unwrap();
    assert_eq!(page.trades.iter().map(|t| t.id).collect::<Vec<_>>(), [6, 5]);
    assert!(matches!(
        store.trade_page(second, page.next_cursor, 2),
        Err(StorageError::InvalidCursor)
    ));
    drop(store);
    let mut store = db.open();
    let last = store.trade_page(first, page.next_cursor, 2).unwrap();
    assert_eq!(last.trades.iter().map(|t| t.id).collect::<Vec<_>>(), [3, 1]);
    assert!(last.next_cursor.is_none());
    let other = store.trade_page(second, None, 1).unwrap();
    assert_eq!(other.trades[0].id, 4);
    let older = store.trade_page(second, other.next_cursor, 1).unwrap();
    assert_eq!(older.trades[0].id, 2);
    assert!(older.next_cursor.is_none());
    let path = db.0.join("history.csv");
    check_export(&mut store, first, &path, "first");
    check_export(&mut store, second, &path, "second");
}

#[test]
fn empty_unknown_and_invalid_page_sizes_are_distinct() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    let path = db.0.join("empty.csv");
    let page = store.trade_page(id, None, MAX_PAGE_SIZE).unwrap();
    assert!(page.trades.is_empty() && page.next_cursor.is_none());
    check_export(&mut store, id, &path, "empty");
    let previous = fs::read(&path).unwrap();
    for limit in [0, MAX_PAGE_SIZE + 1, usize::MAX] {
        assert!(matches!(
            store.trade_page(id, None, limit),
            Err(StorageError::InvalidPageSize)
        ));
    }
    let unknown = AccountId::from_raw(999).unwrap();
    assert!(matches!(
        store.trade_page(unknown, None, 1),
        Err(StorageError::Simulation(SimulationError::UnknownAccount))
    ));
    assert!(matches!(
        store.export_csv(unknown, &path),
        Err(StorageError::Simulation(SimulationError::UnknownAccount))
    ));
    assert_eq!(fs::read(&path).unwrap(), previous);
}

#[test]
fn largest_execution_id_is_included_and_the_cursor_is_exclusive() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    buy(&mut store, id, "1", NOW);
    db.raw()
        .execute(
            "INSERT INTO trades SELECT ?1, portfolio_id, 2, 2, stamp, symbol, pair, side,
                units, price, fee, gross, commission, released, realized, cash_after
         FROM trades WHERE id = 1",
            [i64::MAX],
        )
        .unwrap();
    let first = store.trade_page(id, None, 1).unwrap();
    assert_eq!(first.trades[0].id, i64::MAX);
    let last = store.trade_page(id, first.next_cursor, 1).unwrap();
    assert_eq!(last.trades[0].id, 1);
    assert!(last.next_cursor.is_none());
}

#[test]
fn appending_between_pages_does_not_shift_the_remaining_ids() {
    let db = TestDb::new();
    let (mut store, first, _) = interleaved(&db);
    let first_page = store.trade_page(first, None, 1).unwrap();
    let mut writer = db.open();
    writer
        .accept_quotes(quotes(NOW, &[(BTC, "100")]), || NOW)
        .unwrap();
    buy(&mut writer, first, "1", NOW);
    let rest = store.trade_page(first, first_page.next_cursor, 4).unwrap();
    assert_eq!(
        rest.trades.iter().map(|t| t.id).collect::<Vec<_>>(),
        [5, 3, 1]
    );
    assert!(rest.next_cursor.is_none());
    assert_eq!(store.trade_page(first, None, 1).unwrap().trades[0].id, 7);
}

#[test]
fn csv_escapes_utf8_quotes_commas_and_both_newline_characters() {
    let db = TestDb::new();
    let (mut store, _, second) = interleaved(&db);
    db.raw()
        .execute(
            "UPDATE trades SET symbol=?1, pair=?2 WHERE portfolio_id=?3",
            rusqlite::params!["B,Ț\"C", "A\rB\nC\r\nD", second.get() as i64],
        )
        .unwrap();
    check_export(&mut store, second, &db.0.join("escaped.csv"), "escaped");
}

#[test]
fn id_order_survives_clock_reversal_and_utc_calendar_boundaries() {
    let db = TestDb::new();
    let mut store = db.open();
    let id = store.create_account("Clock", "100", "0", || -1).unwrap();
    for stamp in [951_782_400, -1, 0, 253_402_300_799] {
        store
            .accept_quotes(quotes(stamp, &[(BTC, "1")]), || stamp)
            .unwrap();
        buy(&mut store, id, "1", stamp);
    }
    let page = store.trade_page(id, None, 4).unwrap();
    assert_eq!(
        page.trades.iter().map(|t| t.stamp).collect::<Vec<_>>(),
        [253_402_300_799, 0, -1, 951_782_400]
    );
    let path = db.0.join("clock.csv");
    store.export_csv(id, &path).unwrap();
    let csv = fs::read_to_string(path).unwrap();
    assert_eq!(
        csv.lines()
            .skip(1)
            .map(|row| row.split_once(',').unwrap().0)
            .collect::<Vec<_>>(),
        [
            "2000-02-29T00:00:00+00:00",
            "1969-12-31T23:59:59+00:00",
            "1970-01-01T00:00:00+00:00",
            "9999-12-31T23:59:59+00:00",
        ]
    );
}

#[test]
fn failed_saves_preserve_existing_files_and_leave_no_temporary_output() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    buy(&mut store, id, "1", NOW);
    let path = db.0.join("history.csv");
    fs::write(&path, b"previous export").unwrap();
    let directory = db.0.join("directory");
    fs::create_dir(&directory).unwrap();
    for destination in [directory, db.0.join("missing/history.csv"), db.path()] {
        assert!(matches!(
            store.export_csv(id, destination),
            Err(StorageError::Export(_))
        ));
    }
    assert_eq!(store.trade_page(id, None, 1).unwrap().trades.len(), 1);
    assert_eq!(fs::read(&path).unwrap(), b"previous export");
    assert_eq!(fs::read_dir(&db.0).unwrap().count(), 3);
}

#[test]
fn malformed_late_rows_abort_export_without_replacing_the_destination() {
    let db = TestDb::new();
    let (mut store, first, second) = interleaved(&db);
    let path = db.0.join("history.csv");
    check_export(&mut store, second, &path, "second");
    let previous = fs::read(&path).unwrap();
    let raw = db.raw();
    raw.execute("UPDATE trades SET cash_after='1e-8' WHERE id=6", [])
        .unwrap();
    assert!(matches!(
        store.trade_page(first, None, 2),
        Err(StorageError::Corrupt(_))
    ));
    assert!(matches!(
        store.export_csv(first, &path),
        Err(StorageError::Corrupt(_))
    ));
    assert_eq!(fs::read(&path).unwrap(), previous);
    raw.execute(
        "UPDATE trades SET cash_after='1.0', stamp=253402300800 WHERE id=6",
        [],
    )
    .unwrap();
    assert!(matches!(
        store.export_csv(first, &path),
        Err(StorageError::Corrupt(_))
    ));
    assert_eq!(fs::read(&path).unwrap(), previous);
    assert_eq!(fs::read_dir(&db.0).unwrap().count(), 2);
    check_export(&mut store, second, &path, "second");
}

#[test]
fn large_history_paginates_and_streams_every_selected_row_once() {
    let db = TestDb::new();
    let (mut store, id) = setup(&db);
    store.create_account("Other", "10000", "0", || NOW).unwrap();
    // Synthetic projection for the read path, with alternating portfolios and sparse IDs.
    db.raw()
        .execute_batch(
            "WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<100000)
         INSERT INTO trades
         SELECT i, 1+i%2, i, i, 1800000000, 'BTC', 'XBTUSD', 'BUY',
                '1', '1', '0', '1', '0', '0', '0', CAST(i AS TEXT) FROM n;",
        )
        .unwrap();
    let mut cursor = None;
    let mut next = 100_000;
    loop {
        let page = store.trade_page(id, cursor, 997).unwrap();
        assert!(page.trades.len() <= 997);
        for trade in page.trades {
            assert_eq!(trade.id, next);
            next -= 2;
        }
        cursor = page.next_cursor;
        if cursor.is_none() {
            break;
        }
    }
    assert_eq!(next, 0);
    let path = db.0.join("large.csv");
    assert_eq!(store.export_csv(id, &path).unwrap(), 50_000);
    let mut lines = BufReader::new(fs::File::open(path).unwrap()).lines();
    assert!(lines.next().unwrap().unwrap().starts_with("time_utc,"));
    for id in (2..=100_000).step_by(2) {
        let row = lines.next().unwrap().unwrap();
        assert_eq!(row.rsplit_once(',').unwrap().1.parse::<i64>().unwrap(), id);
    }
    assert!(lines.next().is_none());
}
