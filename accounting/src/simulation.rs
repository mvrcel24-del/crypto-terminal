//! Serialized in-memory lifecycle for simulated portfolios.
//! The caller supplies authoritative quote batches and clock readings.
use crate::{
    AllocationSlice, Decimal, Error, Fill, Mark, Portfolio, Quotes, Side, Valuation,
    decimal::LEDGER,
};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicU64, Ordering};

#[cfg(test)]
mod invariants;
mod storage;
pub use storage::{
    AccountRecord, HistoryTrade, MAX_PAGE_SIZE, SqliteSimulation, StorageError, TradeCursor,
    TradePage, TradeRecord, ValuationRecord,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct AccountId(u64);

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct PreviewId(u64);

impl AccountId {
    /// Opaque identifier within the owning simulation or database.
    pub fn from_raw(value: u64) -> Option<Self> {
        (value != 0).then_some(Self(value))
    }

    pub fn get(self) -> u64 {
        self.0
    }
}

impl PreviewId {
    /// Restore a previously issued identifier for a retry in the same store.
    pub fn from_raw(value: u64) -> Option<Self> {
        (value != 0).then_some(Self(value))
    }

    pub fn get(self) -> u64 {
        self.0
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum SimulationError {
    Accounting(Error),
    InvalidName,
    DuplicateName,
    UnknownAccount,
    UnknownPreview,
    PreviewChanged,
    PreviewExpired,
    ClockBeforeCreation,
    IdentifierExhausted,
}

impl From<Error> for SimulationError {
    fn from(error: Error) -> Self {
        Self::Accounting(error)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ObservationIssue {
    Missing,
    Stale,
}

/// Append order preserves observations even when timestamps are identical.
/// A missing total represents a gap, with the affected pairs and reasons.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Observation {
    pub stamp: i64,
    pub total: Option<Decimal>,
    pub issues: BTreeMap<String, ObservationIssue>,
}

impl Observation {
    fn capture(portfolio: &Portfolio, quotes: &Quotes, now: i64) -> Self {
        let valuation = portfolio.valuation(quotes, now);
        let issues = valuation
            .marks
            .into_iter()
            .filter_map(|(pair, mark)| {
                let issue = match mark {
                    Mark::Missing => ObservationIssue::Missing,
                    Mark::Stale => ObservationIssue::Stale,
                    Mark::Priced { .. } => return None,
                };
                Some((pair, issue))
            })
            .collect();
        Self {
            stamp: now,
            total: valuation.totals.map(|t| t.value),
            issues,
        }
    }
}

/// Exact details for explicit review. The service retains its own copy.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Preview {
    pub id: PreviewId,
    pub account: AccountId,
    pub account_revision: u64,
    pub quote_revision: u64,
    pub quote_received: i64,
    pub reviewed_at: i64,
    pub cash_before: Decimal,
    pub held_before: Decimal,
    pub cash_delta: Decimal,
    pub fill: Fill,
}

#[derive(Clone)]
struct Pending {
    preview: Preview,
    // Preserve the original input scale and exponent for the replay.
    quantity: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Confirmation {
    pub id: PreviewId,
    pub account: AccountId,
    pub account_revision: u64,
    pub fill: Fill,
    pub observation: Observation,
}

pub struct Account {
    name: String,
    created: i64,
    revision: u64,
    portfolio: Portfolio,
    observations: Vec<Observation>,
    pending: Option<Pending>,
    confirmed: BTreeMap<PreviewId, Confirmation>,
}

impl Account {
    pub fn name(&self) -> &str {
        &self.name
    }

    pub fn created(&self) -> i64 {
        self.created
    }

    pub fn revision(&self) -> u64 {
        self.revision
    }

    pub fn portfolio(&self) -> &Portfolio {
        &self.portfolio
    }

    pub fn observations(&self) -> &[Observation] {
        &self.observations
    }

    fn check_clock(&self, now: i64) -> Result<(), SimulationError> {
        if now < self.created {
            Err(SimulationError::ClockBeforeCreation)
        } else {
            Ok(())
        }
    }
}

fn next(value: u64) -> Result<u64, SimulationError> {
    value
        .checked_add(1)
        .ok_or(SimulationError::IdentifierExhausted)
}

// Do not recycle account or review handles when a Simulation is replaced.
// Only uniqueness is needed here. Simulation's exclusive borrow orders writes.
fn new_handle() -> Result<u64, SimulationError> {
    static NEXT: AtomicU64 = AtomicU64::new(1);
    NEXT.try_update(Ordering::Relaxed, Ordering::Relaxed, |value| {
        value.checked_add(1)
    })
    .map_err(|_| SimulationError::IdentifierExhausted)
}

/// All mutations require exclusive access. An application can place this
/// service behind its serialized command boundary. IDs are process-local.
#[derive(Default)]
pub struct Simulation {
    accounts: BTreeMap<AccountId, Account>,
    quotes: Quotes,
    quote_revision: u64,
}

impl Simulation {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn create_account(
        &mut self,
        name: &str,
        capital: &str,
        fee_pct: &str,
        now: i64,
    ) -> Result<AccountId, SimulationError> {
        let name = name.trim();
        if !(1..=48).contains(&name.chars().count()) {
            return Err(SimulationError::InvalidName);
        }
        if self.accounts.values().any(|account| account.name == name) {
            return Err(SimulationError::DuplicateName);
        }
        let portfolio = Portfolio::new(capital, fee_pct)?;
        let observation = Observation::capture(&portfolio, &self.quotes, now);
        let id = AccountId(new_handle()?);
        self.accounts.insert(
            id,
            Account {
                name: name.into(),
                created: now,
                revision: 0,
                portfolio,
                observations: vec![observation],
                pending: None,
                confirmed: BTreeMap::new(),
            },
        );
        Ok(id)
    }

    pub fn account(&self, id: AccountId) -> Result<&Account, SimulationError> {
        self.accounts
            .get(&id)
            .ok_or(SimulationError::UnknownAccount)
    }

    fn account_mut(&mut self, id: AccountId) -> Result<&mut Account, SimulationError> {
        self.accounts
            .get_mut(&id)
            .ok_or(SimulationError::UnknownAccount)
    }

    pub fn set_fee(&mut self, id: AccountId, rate: &str) -> Result<(), SimulationError> {
        let account = self.account_mut(id)?;
        let revision = next(account.revision)?;
        account.portfolio.set_fee(rate)?;
        account.revision = revision;
        Ok(())
    }

    pub fn quote_revision(&self) -> u64 {
        self.quote_revision
    }

    /// Accept a complete refresh for the watched/held set, including an empty
    /// batch on failure. Only open positions need omitted quotes for stale marks.
    /// Preflight every account before changing quotes or recording any marks.
    pub fn accept_quotes(&mut self, mut quotes: Quotes, now: i64) -> Result<(), SimulationError> {
        for account in self.accounts.values() {
            account.check_clock(now)?;
        }
        let revision = next(self.quote_revision)?;
        // A bad receipt must stay ineligible until a fresh batch replaces it,
        // even if the wall clock subsequently moves into its validity window.
        for quote in quotes.values_mut() {
            if !quote.fresh(now) {
                quote.cached = true;
            }
        }
        let held = self
            .accounts
            .values()
            .flat_map(|a| a.portfolio.positions().keys());
        for pair in held {
            if !quotes.contains_key(pair)
                && let Some(previous) = self.quotes.get(pair)
            {
                let mut stale = previous.clone();
                stale.cached = true;
                quotes.insert(pair.clone(), stale);
            }
        }
        for account in self.accounts.values_mut() {
            account
                .observations
                .push(Observation::capture(&account.portfolio, &quotes, now));
        }
        self.quotes = quotes;
        self.quote_revision = revision;
        Ok(())
    }

    pub fn valuation(&self, id: AccountId, now: i64) -> Result<Valuation, SimulationError> {
        let account = self.account(id)?;
        account.check_clock(now)?;
        Ok(account.portfolio.valuation(&self.quotes, now))
    }

    pub fn allocation(
        &self,
        id: AccountId,
        now: i64,
    ) -> Result<Option<Vec<AllocationSlice>>, SimulationError> {
        let account = self.account(id)?;
        account.check_clock(now)?;
        Ok(account.portfolio.allocation(&self.quotes, now))
    }

    /// Start a review, replacing any earlier pending review for this account.
    /// Simulating on a copy uses exactly the same math as the commit path.
    pub fn preview(
        &mut self,
        id: AccountId,
        symbol: &str,
        pair: &str,
        side: Side,
        quantity: &str,
        now: i64,
    ) -> Result<Preview, SimulationError> {
        self.account_mut(id)?.pending = None;
        let account = self.account(id)?;
        account.check_clock(now)?;
        let mut candidate = account.portfolio.clone();
        let fill = candidate.trade(symbol, pair, side, quantity, &self.quotes, now)?;
        let quote = self.quotes.get(pair).ok_or(Error::FreshQuoteRequired)?;
        let preview = Preview {
            id: PreviewId(new_handle()?),
            account: id,
            account_revision: account.revision,
            quote_revision: self.quote_revision,
            quote_received: quote.received,
            reviewed_at: now,
            cash_before: account.portfolio.cash().clone(),
            held_before: account
                .portfolio
                .positions()
                .get(pair)
                .map(|p| p.units().clone())
                .unwrap_or_default(),
            cash_delta: fill.cash_after.sub(account.portfolio.cash(), LEDGER),
            fill,
        };
        self.account_mut(id)?.pending = Some(Pending {
            preview: preview.clone(),
            quantity: quantity.into(),
        });
        Ok(preview)
    }

    pub fn cancel(&mut self, id: AccountId, preview: PreviewId) -> Result<(), SimulationError> {
        let account = self.account_mut(id)?;
        if account
            .pending
            .as_ref()
            .is_some_and(|p| p.preview.id == preview)
        {
            account.pending = None;
            Ok(())
        } else {
            Err(SimulationError::UnknownPreview)
        }
    }

    /// Commit once, or return the original result for a successful retry.
    /// A rejected matching token is consumed and requires a new review.
    pub fn confirm(
        &mut self,
        id: AccountId,
        preview: PreviewId,
        now: i64,
    ) -> Result<Confirmation, SimulationError> {
        let account = self.account_mut(id)?;
        if let Some(result) = account.confirmed.get(&preview) {
            return Ok(result.clone());
        }
        if !account
            .pending
            .as_ref()
            .is_some_and(|p| p.preview.id == preview)
        {
            return Err(SimulationError::UnknownPreview);
        }
        let pending = account
            .pending
            .take()
            .ok_or(SimulationError::UnknownPreview)?;
        let account = self.account(id)?;
        account.check_clock(now)?;
        let reviewed = pending.preview;
        if reviewed.account_revision != account.revision
            || reviewed.quote_revision != self.quote_revision
        {
            return Err(SimulationError::PreviewChanged);
        }
        if now < reviewed.reviewed_at
            || !self
                .quotes
                .get(&reviewed.fill.pair)
                .is_some_and(|q| q.fresh(now))
        {
            return Err(SimulationError::PreviewExpired);
        }
        let revision = next(account.revision)?;
        let mut candidate = account.portfolio.clone();
        let fill = candidate.trade(
            &reviewed.fill.symbol,
            &reviewed.fill.pair,
            reviewed.fill.side,
            &pending.quantity,
            &self.quotes,
            now,
        )?;
        let observation = Observation::capture(&candidate, &self.quotes, now);
        let result = Confirmation {
            id: preview,
            account: id,
            account_revision: revision,
            fill,
            observation,
        };
        let account = self.account_mut(id)?;
        account.portfolio = candidate;
        account.revision = revision;
        account.observations.push(result.observation.clone());
        account.confirmed.insert(preview, result.clone());
        Ok(result)
    }
}
