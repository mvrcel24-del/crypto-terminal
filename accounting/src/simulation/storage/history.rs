use super::{
    AccountId, Connection, SimulationError, SqliteSimulation, StorageError, params, read_fill,
    sql_integer,
};
use crate::{Fill, Side};
use std::{
    fs::{self, File},
    io::{self, BufWriter, Write},
    path::{Path, PathBuf},
    sync::atomic::{AtomicU64, Ordering},
};

pub const MAX_PAGE_SIZE: usize = 1_000;

/// Execution details at the time of the fill, independent of current holdings.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HistoryTrade {
    pub id: i64,
    /// UTC Unix seconds.
    pub stamp: i64,
    pub fill: Fill,
}

/// Opaque continuation within one portfolio in the originating database.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TradeCursor {
    account: AccountId,
    before: i64,
}

#[derive(Debug, PartialEq, Eq)]
pub struct TradePage {
    pub trades: Vec<HistoryTrade>,
    pub next_cursor: Option<TradeCursor>,
}

impl SqliteSimulation {
    /// Start with None and pass back next_cursor to continue toward older fills.
    /// An intervening append only appears when starting again from the newest page.
    pub fn trade_page(
        &mut self,
        account: AccountId,
        cursor: Option<TradeCursor>,
        limit: usize,
    ) -> Result<TradePage, StorageError> {
        if !(1..=MAX_PAGE_SIZE).contains(&limit) {
            return Err(StorageError::InvalidPageSize);
        }
        if cursor.is_some_and(|c| c.account != account) {
            return Err(StorageError::InvalidCursor);
        }
        let tx = self.connection.transaction()?;
        let portfolio = require_account(&tx, account)?;
        // IDs are positive. The inclusive upper bound also admits i64::MAX
        // on the first page without a special query or an overflowing sentinel.
        let upper = cursor.map_or(i64::MAX, |c| c.before - 1);
        let mut trades: Vec<HistoryTrade> = Vec::new();
        let mut next_cursor = None;
        {
            let mut query = tx.prepare(
                "SELECT id, stamp, symbol, pair, side, units, price, fee, gross,
                        commission, released, realized, cash_after
                 FROM trades WHERE portfolio_id = ?1 AND id <= ?2
                 ORDER BY id DESC LIMIT ?3",
            )?;
            let mut rows = query.query(params![portfolio, upper, limit as i64 + 1])?;
            while let Some(row) = rows.next()? {
                if trades.len() == limit {
                    next_cursor = Some(TradeCursor {
                        account,
                        before: trades[limit - 1].id,
                    });
                    break;
                }
                trades.push(HistoryTrade {
                    id: row.get(0)?,
                    stamp: row.get(1)?,
                    fill: read_fill(row, 2)?,
                });
            }
        }
        tx.commit()?;
        Ok(TradePage {
            trades,
            next_cursor,
        })
    }

    /// Save a consistent, oldest-first CSV snapshot and return the fill count.
    /// Publish only after the temporary file has been flushed and synced.
    pub fn export_csv(
        &mut self,
        account: AccountId,
        path: impl AsRef<Path>,
    ) -> Result<usize, StorageError> {
        let path = path.as_ref();
        let tx = self.connection.transaction()?;
        let portfolio = require_account(&tx, account)?;
        if let Some(db) = tx.path().filter(|name| !name.is_empty())
            && path.try_exists()?
            && fs::canonicalize(path)? == fs::canonicalize(db)?
        {
            return Err(StorageError::Export(io::Error::new(
                io::ErrorKind::InvalidInput,
                "CSV destination is the active database",
            )));
        }
        let (temp, file) = temporary_file(path)?;
        let result = (|| {
            let mut writer = BufWriter::new(file);
            let count = write_csv(&tx, portfolio, &mut writer)?;
            writer.flush()?;
            writer.get_ref().sync_all()?;
            drop(writer);
            tx.commit()?;
            fs::rename(&temp, path)?;
            Ok(count)
        })();
        if result.is_err() {
            let _ = fs::remove_file(temp);
        }
        result
    }
}

impl From<io::Error> for StorageError {
    fn from(error: io::Error) -> Self {
        Self::Export(error)
    }
}

fn require_account(db: &Connection, account: AccountId) -> Result<i64, StorageError> {
    let id = sql_integer(account.get())?;
    if !db
        .prepare("SELECT 1 FROM portfolios WHERE id = ?1")?
        .exists([id])?
    {
        return Err(SimulationError::UnknownAccount.into());
    }
    Ok(id)
}

fn temporary_file(path: &Path) -> io::Result<(PathBuf, File)> {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    if path.file_name().is_none() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "missing CSV filename",
        ));
    }
    loop {
        let sequence = NEXT.fetch_add(1, Ordering::Relaxed);
        let temp = path.with_file_name(format!(".terminal-{}-{sequence}.tmp", std::process::id()));
        if temp == path {
            continue;
        }
        match File::create_new(&temp) {
            Ok(file) => return Ok((temp, file)),
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error),
        }
    }
}

fn write_csv(db: &Connection, portfolio: i64, out: &mut impl Write) -> Result<usize, StorageError> {
    let mut query = db.prepare(
        "SELECT strftime('%Y-%m-%dT%H:%M:%S+00:00', stamp, 'unixepoch'),
                symbol, pair, side, units, price, fee, gross, commission, released, realized, cash_after
         FROM trades WHERE portfolio_id = ?1 ORDER BY id",
    )?;
    let mut rows = query.query([portfolio])?;
    out.write_all(
        b"time_utc,symbol,pair,side,units,price,fee_pct,commission,realized,cash_after\r\n",
    )?;
    let mut count = 0;
    while let Some(row) = rows.next()? {
        // SQLite also accepts year zero, outside Python datetime's range.
        let time: Option<String> = row.get(0)?;
        let time = time
            .filter(|s| !s.starts_with("0000-"))
            .ok_or(StorageError::Corrupt(
                "trade timestamp outside UTC datetime range",
            ))?;
        let fill = read_fill(row, 1)?;
        let side = match fill.side {
            Side::Buy => "BUY",
            Side::Sell => "SELL",
        };
        write!(out, "{time},")?;
        write_field(out, &fill.symbol)?;
        out.write_all(b",")?;
        write_field(out, &fill.pair)?;
        write!(
            out,
            ",{side},{},{},{},{},{},{}\r\n",
            fill.units, fill.price, fill.fee_pct, fill.commission, fill.realized, fill.cash_after
        )?;
        count += 1;
    }
    Ok(count)
}

fn write_field(out: &mut impl Write, field: &str) -> io::Result<()> {
    if field.contains([',', '"', '\r', '\n']) {
        write!(out, "\"{}\"", field.replace('"', "\"\""))
    } else {
        out.write_all(field.as_bytes())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_write_returns_export_error_instead_of_a_partial_success() {
        let store = SqliteSimulation::open(":memory:").unwrap();
        let mut buffer = [0; 32];
        let error = write_csv(&store.connection, 1, &mut buffer.as_mut_slice()).unwrap_err();
        assert!(matches!(error, StorageError::Export(e) if e.kind() == io::ErrorKind::WriteZero));
    }
}
