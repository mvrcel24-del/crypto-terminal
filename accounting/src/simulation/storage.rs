//! SQLite command boundary for the M2 simulation. Each write reloads the
//! relevant ledger state under an immediate transaction. Quotes and pending
//! reviews are session-local and are published only after a successful commit.
use super::*;
use crate::{Position, valid_id};
use rusqlite::{Connection, OptionalExtension, Row, TransactionBehavior, params};
use std::{fmt, path::Path, time::Duration};

mod history;
pub use history::{HistoryTrade, MAX_PAGE_SIZE, TradeCursor, TradePage};

const SCHEMA_VERSION: i64 = 1;
const APPLICATION_ID: i64 = 0x4354_5632;

#[derive(Debug)]
pub enum StorageError {
    Simulation(SimulationError),
    Busy,
    UnsupportedSchema(i64),
    ForeignDatabase,
    Corrupt(&'static str),
    InvalidPageSize,
    InvalidCursor,
    Export(std::io::Error),
    Database(rusqlite::Error),
}

impl From<SimulationError> for StorageError {
    fn from(error: SimulationError) -> Self {
        Self::Simulation(error)
    }
}

impl From<rusqlite::Error> for StorageError {
    fn from(error: rusqlite::Error) -> Self {
        if matches!(
            error,
            rusqlite::Error::FromSqlConversionFailure(..)
                | rusqlite::Error::InvalidColumnType(..)
                | rusqlite::Error::IntegralValueOutOfRange(..)
        ) {
            return Self::Corrupt("invalid persisted column");
        }
        match error.sqlite_error_code() {
            Some(rusqlite::ErrorCode::DatabaseBusy | rusqlite::ErrorCode::DatabaseLocked) => {
                Self::Busy
            }
            Some(rusqlite::ErrorCode::DatabaseCorrupt | rusqlite::ErrorCode::NotADatabase) => {
                Self::Corrupt("invalid SQLite database")
            }
            _ => Self::Database(error),
        }
    }
}

impl fmt::Display for StorageError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Simulation(error) => write!(f, "simulation rejected: {error:?}"),
            Self::Busy => f.write_str("database is busy"),
            Self::UnsupportedSchema(version) => write!(f, "unsupported schema version {version}"),
            Self::ForeignDatabase => f.write_str("database is not a Crypto Terminal v2 store"),
            Self::Corrupt(reason) => write!(f, "invalid database: {reason}"),
            Self::InvalidPageSize => write!(f, "page size must be between 1 and {MAX_PAGE_SIZE}"),
            Self::InvalidCursor => f.write_str("cursor belongs to a different portfolio"),
            Self::Export(error) => write!(f, "CSV export failed: {error}"),
            Self::Database(error) => write!(f, "database operation failed: {error}"),
        }
    }
}

impl std::error::Error for StorageError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Database(error) => Some(error),
            Self::Export(error) => Some(error),
            _ => None,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AccountRecord {
    pub id: AccountId,
    pub name: String,
    pub created: i64,
    pub revision: u64,
    pub portfolio: Portfolio,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TradeRecord {
    pub id: i64,
    pub confirmation: Confirmation,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ValuationRecord {
    pub id: i64,
    pub trade_id: Option<i64>,
    pub observation: Observation,
}

/// Own this connection on the serialized storage worker. Independent
/// connections are safe: immediate writes and persisted revisions arbitrate
/// competing mutations. Use a distinct v2 file, separate from the Python DB.
pub struct SqliteSimulation {
    connection: Connection,
    quotes: Quotes,
    quote_revision: Option<u64>,
    pending: BTreeMap<AccountId, Pending>,
}

impl SqliteSimulation {
    pub fn open(path: impl AsRef<Path>) -> Result<Self, StorageError> {
        let mut connection = Connection::open(path)?;
        connection.busy_timeout(Duration::from_secs(5))?;
        connection.pragma_update(None, "foreign_keys", true)?;
        let tx = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let version: i64 = tx.pragma_query_value(None, "user_version", |r| r.get(0))?;
        if version != 0 && version != SCHEMA_VERSION {
            return Err(StorageError::UnsupportedSchema(version));
        }
        let app_id: i64 = tx.pragma_query_value(None, "application_id", |r| r.get(0))?;
        if version == 0 {
            let objects: i64 = tx.query_row(
                "SELECT count(*) FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'",
                [],
                |r| r.get(0),
            )?;
            if app_id != 0 || objects != 0 {
                return Err(StorageError::ForeignDatabase);
            }
            tx.execute_batch(include_str!("schema.sql"))?;
            tx.pragma_update(None, "application_id", APPLICATION_ID)?;
            tx.pragma_update(None, "user_version", SCHEMA_VERSION)?;
        } else if app_id != APPLICATION_ID {
            return Err(StorageError::ForeignDatabase);
        }
        if tx.prepare("PRAGMA foreign_key_check")?.exists([])? {
            return Err(StorageError::Corrupt("foreign key violation"));
        }
        tx.commit()?;
        Ok(Self {
            connection,
            quotes: Quotes::new(),
            quote_revision: None,
            pending: BTreeMap::new(),
        })
    }

    pub fn create_account(
        &mut self,
        name: &str,
        capital: &str,
        fee_pct: &str,
        clock: impl FnOnce() -> i64,
    ) -> Result<AccountId, StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let mut simulation = Simulation::new();
        let temporary_id = simulation.create_account(name, capital, fee_pct, clock())?;
        let account = simulation.account(temporary_id)?;
        if tx
            .prepare("SELECT 1 FROM portfolios WHERE name = ?1")?
            .exists([&account.name])?
        {
            return Err(SimulationError::DuplicateName.into());
        }
        let p = &account.portfolio;
        let id = AccountId(tx.query_row(
            "INSERT INTO portfolios(name, created, initial, cash, realized, fee, revision)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, 0) RETURNING id",
            params![
                account.name,
                account.created,
                p.initial().to_string(),
                p.cash().to_string(),
                p.realized().to_string(),
                p.fee_pct().to_string()
            ],
            |r| unsigned(r, 0),
        )?);
        insert_observation(&tx, id, &account.observations[0], None)?;
        tx.commit()?;
        Ok(id)
    }

    pub fn accounts(&mut self) -> Result<Vec<AccountRecord>, StorageError> {
        let tx = self.connection.transaction()?;
        let records = account_ids(&tx)?
            .into_iter()
            .map(|id| load_account(&tx, id).map(|a| record(id, a)))
            .collect::<Result<_, _>>()?;
        tx.commit()?;
        Ok(records)
    }

    pub fn account(&mut self, id: AccountId) -> Result<AccountRecord, StorageError> {
        let tx = self.connection.transaction()?;
        let result = record(id, load_account(&tx, id)?);
        tx.commit()?;
        Ok(result)
    }

    pub fn set_fee(&mut self, id: AccountId, rate: &str) -> Result<(), StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let mut simulation = Simulation::new();
        simulation.accounts.insert(id, load_account(&tx, id)?);
        simulation.set_fee(id, rate)?;
        update_account(&tx, id, simulation.account(id)?)?;
        tx.commit()?;
        Ok(())
    }

    pub fn accept_quotes(
        &mut self,
        quotes: Quotes,
        clock: impl FnOnce() -> i64,
    ) -> Result<(), StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let revision = quote_revision(&tx)?;
        let mut simulation = session(&self.quotes, self.quote_revision, revision);
        for id in account_ids(&tx)? {
            simulation.accounts.insert(id, load_account(&tx, id)?);
        }
        simulation.accept_quotes(quotes, clock())?;
        for (id, account) in &simulation.accounts {
            insert_observation(&tx, *id, &account.observations[0], None)?;
        }
        tx.execute(
            "UPDATE simulation_state SET quote_revision = ?1 WHERE id = 1",
            [sql_integer(simulation.quote_revision)?],
        )?;
        tx.commit()?;
        self.quotes = simulation.quotes;
        self.quote_revision = Some(simulation.quote_revision);
        Ok(())
    }

    pub fn valuation(&mut self, id: AccountId, now: i64) -> Result<Valuation, StorageError> {
        let tx = self.connection.transaction()?;
        let mut simulation = session(&self.quotes, self.quote_revision, quote_revision(&tx)?);
        simulation.accounts.insert(id, load_account(&tx, id)?);
        let result = simulation.valuation(id, now)?;
        tx.commit()?;
        Ok(result)
    }

    pub fn allocation(
        &mut self,
        id: AccountId,
        now: i64,
    ) -> Result<Option<Vec<AllocationSlice>>, StorageError> {
        let tx = self.connection.transaction()?;
        let mut simulation = session(&self.quotes, self.quote_revision, quote_revision(&tx)?);
        simulation.accounts.insert(id, load_account(&tx, id)?);
        let result = simulation.allocation(id, now)?;
        tx.commit()?;
        Ok(result)
    }

    pub fn preview(
        &mut self,
        id: AccountId,
        symbol: &str,
        pair: &str,
        side: Side,
        quantity: &str,
        clock: impl FnOnce() -> i64,
    ) -> Result<Preview, StorageError> {
        self.pending.remove(&id);
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let mut simulation = session(&self.quotes, self.quote_revision, quote_revision(&tx)?);
        simulation.accounts.insert(id, load_account(&tx, id)?);
        let mut preview = simulation.preview(id, symbol, pair, side, quantity, clock())?;
        let sequence: u64 = tx.query_row(
            "SELECT preview_sequence FROM simulation_state WHERE id = 1",
            [],
            |r| unsigned(r, 0),
        )?;
        let sequence = next(sequence)?;
        if sequence > i64::MAX as u64 {
            return Err(SimulationError::IdentifierExhausted.into());
        }
        tx.execute(
            "UPDATE simulation_state SET preview_sequence = ?1 WHERE id = 1",
            [sql_integer(sequence)?],
        )?;
        preview.id = PreviewId(sequence);
        // A scientific-notation input can have a negative internal scale.
        // Match the exact fixed-point representation returned by confirmation.
        let fill = &mut preview.fill;
        for value in [
            &mut fill.units,
            &mut fill.price,
            &mut fill.fee_pct,
            &mut fill.gross,
            &mut fill.commission,
            &mut fill.released,
            &mut fill.realized,
            &mut fill.cash_after,
        ] {
            *value = std::mem::take(value).stored();
        }
        tx.commit()?;
        self.pending.insert(
            id,
            Pending {
                preview: preview.clone(),
                quantity: quantity.into(),
            },
        );
        Ok(preview)
    }

    pub fn cancel(&mut self, id: AccountId, preview: PreviewId) -> Result<(), StorageError> {
        self.account(id)?;
        if !self
            .pending
            .get(&id)
            .is_some_and(|p| p.preview.id == preview)
        {
            return Err(SimulationError::UnknownPreview.into());
        }
        self.pending.remove(&id);
        Ok(())
    }

    /// Sample the authoritative clock after acquiring the write lock and
    /// reloading state. On a SQL failure the transaction rolls back and the
    /// review remains retryable, subject to the same revision and age checks.
    pub fn confirm(
        &mut self,
        id: AccountId,
        preview: PreviewId,
        clock: impl FnOnce() -> i64,
    ) -> Result<Confirmation, StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let mut account = load_account(&tx, id)?;
        let previous = tx
            .query_row(
                "SELECT id FROM trades WHERE portfolio_id = ?1 AND confirmation_id = ?2",
                params![sql_integer(id.0)?, sql_integer(preview.0)?],
                |r| r.get(0),
            )
            .optional()?;
        if let Some(trade_id) = previous {
            let result = read_trade(&tx, trade_id)?.confirmation;
            tx.commit()?;
            return Ok(result);
        }
        account.pending = self.pending.get(&id).cloned();
        let mut simulation = session(&self.quotes, self.quote_revision, quote_revision(&tx)?);
        simulation.accounts.insert(id, account);
        let result = match simulation.confirm(id, preview, clock()) {
            Ok(result) => result,
            Err(error) => {
                if self
                    .pending
                    .get(&id)
                    .is_some_and(|p| p.preview.id == preview)
                {
                    self.pending.remove(&id);
                }
                return Err(error.into());
            }
        };
        let account = simulation.account(id)?;
        update_account(&tx, id, account)?;
        write_position(
            &tx,
            id,
            &result.fill.pair,
            account.portfolio.positions().get(&result.fill.pair),
        )?;
        let trade_id = insert_trade(&tx, &result)?;
        insert_observation(&tx, id, &result.observation, Some(trade_id))?;
        // Return the fixed-point representation that will also be read on retry.
        let result = read_trade(&tx, trade_id)?.confirmation;
        tx.commit()?;
        self.pending.remove(&id);
        Ok(result)
    }

    /// Full ordered history for reconciliation, including each valuation.
    /// Use trade_page for bounded reads of execution details.
    pub fn trades(&mut self, id: AccountId) -> Result<Vec<TradeRecord>, StorageError> {
        let tx = self.connection.transaction()?;
        load_account(&tx, id)?;
        let trade_ids = {
            let mut query =
                tx.prepare("SELECT id FROM trades WHERE portfolio_id = ?1 ORDER BY id")?;
            query
                .query_map([sql_integer(id.0)?], |r| r.get(0))?
                .collect::<Result<Vec<i64>, _>>()?
        };
        let results = trade_ids
            .into_iter()
            .map(|id| read_trade(&tx, id))
            .collect::<Result<_, _>>()?;
        tx.commit()?;
        Ok(results)
    }

    pub fn observations(&mut self, id: AccountId) -> Result<Vec<ValuationRecord>, StorageError> {
        let tx = self.connection.transaction()?;
        load_account(&tx, id)?;
        let ids = {
            let mut query =
                tx.prepare("SELECT id FROM valuations WHERE portfolio_id = ?1 ORDER BY id")?;
            query
                .query_map([sql_integer(id.0)?], |r| r.get(0))?
                .collect::<Result<Vec<i64>, _>>()?
        };
        let results = ids
            .into_iter()
            .map(|id| read_observation(&tx, id))
            .collect::<Result<_, _>>()?;
        tx.commit()?;
        Ok(results)
    }
}

fn quote_revision(db: &Connection) -> Result<u64, StorageError> {
    Ok(db.query_row(
        "SELECT quote_revision FROM simulation_state WHERE id = 1",
        [],
        |r| unsigned(r, 0),
    )?)
}

fn session(quotes: &Quotes, local_revision: Option<u64>, revision: u64) -> Simulation {
    let mut quotes = quotes.clone();
    if local_revision != Some(revision) {
        for quote in quotes.values_mut() {
            quote.cached = true;
        }
    }
    Simulation {
        quotes,
        quote_revision: revision,
        ..Simulation::new()
    }
}

fn record(id: AccountId, account: Account) -> AccountRecord {
    AccountRecord {
        id,
        name: account.name,
        created: account.created,
        revision: account.revision,
        portfolio: account.portfolio,
    }
}

fn account_ids(db: &Connection) -> Result<Vec<AccountId>, StorageError> {
    let mut query = db.prepare("SELECT id FROM portfolios ORDER BY id")?;
    Ok(query
        .query_map([], |r| Ok(AccountId(unsigned(r, 0)?)))?
        .collect::<Result<_, _>>()?)
}

fn amount(row: &Row<'_>, index: usize) -> rusqlite::Result<Decimal> {
    let text: String = row.get(index)?;
    Decimal::from_stored(&text).ok_or_else(|| {
        rusqlite::Error::FromSqlConversionFailure(
            index,
            rusqlite::types::Type::Text,
            "invalid fixed-point decimal".into(),
        )
    })
}

fn unsigned(row: &Row<'_>, index: usize) -> rusqlite::Result<u64> {
    let value: i64 = row.get(index)?;
    value
        .try_into()
        .map_err(|_| rusqlite::Error::IntegralValueOutOfRange(index, value))
}

fn sql_integer(value: u64) -> Result<i64, StorageError> {
    value
        .try_into()
        .map_err(|_| SimulationError::IdentifierExhausted.into())
}

fn load_account(db: &Connection, id: AccountId) -> Result<Account, StorageError> {
    let mut account = db.query_row(
        "SELECT name, created, revision, initial, cash, realized, fee FROM portfolios WHERE id = ?1",
        [sql_integer(id.0)?], |r| Ok(Account {
            name: r.get(0)?, created: r.get(1)?, revision: unsigned(r, 2)?,
            portfolio: Portfolio { initial: amount(r, 3)?, cash: amount(r, 4)?, realized: amount(r, 5)?, fee: amount(r, 6)?, positions: BTreeMap::new() },
            observations: Vec::new(), pending: None, confirmed: BTreeMap::new(),
        }),
    ).optional()?.ok_or(SimulationError::UnknownAccount)?;
    let p = &mut account.portfolio;
    if account.name.trim() != account.name || !(1..=48).contains(&account.name.chars().count()) {
        return Err(StorageError::Corrupt("invalid portfolio name"));
    }
    if Portfolio::new(&p.initial.to_string(), &p.fee.to_string()).is_err() || p.cash.negative() {
        return Err(StorageError::Corrupt("invalid portfolio amounts"));
    }
    let mut query =
        db.prepare("SELECT pair, symbol, units, cost FROM positions WHERE portfolio_id = ?1")?;
    let rows = query.query_map([sql_integer(id.0)?], |r| {
        Ok((
            r.get::<_, String>(0)?,
            Position {
                symbol: r.get(1)?,
                units: amount(r, 2)?,
                cost: amount(r, 3)?,
            },
        ))
    })?;
    for row in rows {
        let (pair, p) = row?;
        if !valid_id(&pair)
            || !valid_id(&p.symbol)
            || p.units.is_zero()
            || p.units.negative()
            || p.cost.is_zero()
            || p.cost.negative()
        {
            return Err(StorageError::Corrupt("invalid position"));
        }
        account.portfolio.positions.insert(pair, p);
    }
    Ok(account)
}

fn update_account(db: &Connection, id: AccountId, account: &Account) -> Result<(), StorageError> {
    let p = &account.portfolio;
    db.execute(
        "UPDATE portfolios SET cash = ?1, realized = ?2, fee = ?3, revision = ?4 WHERE id = ?5",
        params![
            p.cash().to_string(),
            p.realized().to_string(),
            p.fee_pct().to_string(),
            sql_integer(account.revision)?,
            sql_integer(id.0)?
        ],
    )?;
    Ok(())
}

fn write_position(
    db: &Connection,
    id: AccountId,
    pair: &str,
    position: Option<&Position>,
) -> Result<(), StorageError> {
    if let Some(p) = position {
        db.execute("INSERT INTO positions(portfolio_id, pair, symbol, units, cost) VALUES (?1, ?2, ?3, ?4, ?5)
            ON CONFLICT(portfolio_id, pair) DO UPDATE SET symbol = excluded.symbol, units = excluded.units, cost = excluded.cost",
            params![sql_integer(id.0)?, pair, p.symbol(), p.units().to_string(), p.cost().to_string()])?;
    } else {
        db.execute(
            "DELETE FROM positions WHERE portfolio_id = ?1 AND pair = ?2",
            params![sql_integer(id.0)?, pair],
        )?;
    }
    Ok(())
}

fn insert_trade(db: &Connection, confirmation: &Confirmation) -> Result<i64, StorageError> {
    let f = &confirmation.fill;
    Ok(db.query_row("INSERT INTO trades(portfolio_id, confirmation_id, account_revision, stamp, symbol, pair, side, units, price, fee, gross, commission, released, realized, cash_after)
        VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15) RETURNING id",
        params![sql_integer(confirmation.account.0)?, sql_integer(confirmation.id.0)?, sql_integer(confirmation.account_revision)?, confirmation.observation.stamp,
            f.symbol, f.pair, match f.side { Side::Buy => "BUY", Side::Sell => "SELL" }, f.units.to_string(), f.price.to_string(),
            f.fee_pct.to_string(), f.gross.to_string(), f.commission.to_string(), f.released.to_string(), f.realized.to_string(), f.cash_after.to_string()], |r| r.get(0))?)
}

fn insert_observation(
    db: &Connection,
    id: AccountId,
    observation: &Observation,
    trade: Option<i64>,
) -> Result<(), StorageError> {
    let valuation_id: i64 = db.query_row("INSERT INTO valuations(portfolio_id, stamp, total, trade_id) VALUES (?1, ?2, ?3, ?4) RETURNING id",
        params![sql_integer(id.0)?, observation.stamp, observation.total.as_ref().map(ToString::to_string), trade], |r| r.get(0))?;
    for (pair, issue) in &observation.issues {
        db.execute(
            "INSERT INTO valuation_issues VALUES (?1, ?2, ?3)",
            params![
                valuation_id,
                pair,
                match issue {
                    ObservationIssue::Missing => "MISSING",
                    ObservationIssue::Stale => "STALE",
                }
            ],
        )?;
    }
    Ok(())
}

fn read_observation(db: &Connection, id: i64) -> Result<ValuationRecord, StorageError> {
    let (stamp, total, trade_id): (i64, Option<String>, Option<i64>) = db.query_row(
        "SELECT stamp, total, trade_id FROM valuations WHERE id = ?1",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let total = total
        .map(|text| {
            Decimal::from_stored(&text).ok_or(StorageError::Corrupt("invalid valuation total"))
        })
        .transpose()?;
    let mut query =
        db.prepare("SELECT pair, issue FROM valuation_issues WHERE valuation_id = ?1")?;
    let rows = query.query_map([id], |r| {
        Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
    })?;
    let mut issues = BTreeMap::new();
    for row in rows {
        let (pair, issue) = row?;
        let issue = match issue.as_str() {
            "MISSING" => ObservationIssue::Missing,
            "STALE" => ObservationIssue::Stale,
            _ => return Err(StorageError::Corrupt("invalid valuation issue")),
        };
        issues.insert(pair, issue);
    }
    if total.is_some() != issues.is_empty() {
        return Err(StorageError::Corrupt("inconsistent valuation gap"));
    }
    Ok(ValuationRecord {
        id,
        trade_id,
        observation: Observation {
            stamp,
            total,
            issues,
        },
    })
}

fn read_fill(row: &Row<'_>, start: usize) -> rusqlite::Result<Fill> {
    let side = match row.get::<_, String>(start + 2)?.as_str() {
        "BUY" => Side::Buy,
        "SELL" => Side::Sell,
        _ => {
            return Err(rusqlite::Error::FromSqlConversionFailure(
                start + 2,
                rusqlite::types::Type::Text,
                "invalid trade side".into(),
            ));
        }
    };
    Ok(Fill {
        symbol: row.get(start)?,
        pair: row.get(start + 1)?,
        side,
        units: amount(row, start + 3)?,
        price: amount(row, start + 4)?,
        fee_pct: amount(row, start + 5)?,
        gross: amount(row, start + 6)?,
        commission: amount(row, start + 7)?,
        released: amount(row, start + 8)?,
        realized: amount(row, start + 9)?,
        cash_after: amount(row, start + 10)?,
    })
}

fn read_trade(db: &Connection, id: i64) -> Result<TradeRecord, StorageError> {
    let (account, preview, revision, stamp, fill) = db.query_row(
        "SELECT portfolio_id, confirmation_id, account_revision, stamp, symbol, pair, side, units, price, fee, gross, commission, released, realized, cash_after FROM trades WHERE id = ?1",
        [id], |r| {
            Ok((AccountId(unsigned(r, 0)?), PreviewId(unsigned(r, 1)?), unsigned(r, 2)?, r.get::<_, i64>(3)?, read_fill(r, 4)?))
        })?;
    let valuation_id: i64 = db.query_row(
        "SELECT id FROM valuations WHERE trade_id = ?1 AND portfolio_id = ?2",
        params![id, sql_integer(account.0)?],
        |r| r.get(0),
    )?;
    let observation = read_observation(db, valuation_id)?.observation;
    if stamp != observation.stamp {
        return Err(StorageError::Corrupt(
            "trade and valuation timestamp mismatch",
        ));
    }
    Ok(TradeRecord {
        id,
        confirmation: Confirmation {
            id: preview,
            account,
            account_revision: revision,
            fill,
            observation,
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Quote;
    use std::{
        fs,
        sync::{Arc, Barrier},
        thread,
        time::{SystemTime, UNIX_EPOCH},
    };

    #[test]
    fn same_quote_revision_competing_reviews_cannot_overspend() {
        // Model two command handlers with the same accepted session snapshot.
        // This isolates the account revision guard from quote invalidation.
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = std::env::temp_dir().join(format!(
            "terminal-m3-race-{}-{nonce}.sqlite3",
            std::process::id()
        ));
        let mut first = SqliteSimulation::open(&path).unwrap();
        let id = first.create_account("Race", "10000", "0", || 100).unwrap();
        first
            .accept_quotes(
                Quotes::from([("XBTUSD".into(), Quote::new("1", 100, false).unwrap())]),
                || 100,
            )
            .unwrap();
        let mut second = SqliteSimulation::open(&path).unwrap();
        second.quotes = first.quotes.clone();
        second.quote_revision = first.quote_revision;
        let a = first
            .preview(id, "BTC", "XBTUSD", Side::Buy, "6000", || 100)
            .unwrap();
        let b = second
            .preview(id, "BTC", "XBTUSD", Side::Buy, "6000", || 100)
            .unwrap();
        assert_eq!(a.account_revision, b.account_revision);
        assert_eq!(a.quote_revision, b.quote_revision);
        assert_ne!(a.id, b.id);
        let barrier = Arc::new(Barrier::new(2));
        let workers = [(first, a), (second, b)].map(|(mut store, preview)| {
            let barrier = barrier.clone();
            thread::spawn(move || {
                barrier.wait();
                store.confirm(id, preview.id, || 100)
            })
        });
        let results = workers.map(|worker| worker.join().unwrap());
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
        let mut store = SqliteSimulation::open(&path).unwrap();
        assert_eq!(
            store.account(id).unwrap().portfolio.cash().to_string(),
            "4000"
        );
        assert_eq!(store.trades(id).unwrap().len(), 1);
        assert_eq!(store.observations(id).unwrap().len(), 3);
        drop(store);
        fs::remove_file(path).unwrap();
    }
}
