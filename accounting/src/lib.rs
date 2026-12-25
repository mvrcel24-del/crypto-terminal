//! Virtual USD accounting and its SQLite persistence adapter.
//! The domain calculation is independent of I/O, exchange connections and the
//! wall clock. Input amounts are exact decimal strings, with explicit quotes
//! and UTC seconds supplied by the caller.
mod allocation;
mod decimal;
mod simulation;

pub use allocation::{AllocationKind, AllocationSlice};
pub use decimal::Decimal;
use decimal::{DISPLAY, LEDGER};
pub use simulation::{
    Account, AccountId, AccountRecord, Confirmation, HistoryTrade, MAX_PAGE_SIZE, Observation,
    ObservationIssue, Preview, PreviewId, Simulation, SimulationError, SqliteSimulation,
    StorageError, TradeCursor, TradePage, TradeRecord, ValuationRecord,
};
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    InvalidCapital,
    InvalidFee,
    InvalidQuantity,
    InvalidPrice,
    InvalidMarket,
    FreshQuoteRequired,
    InsufficientCash,
    InsufficientUnits,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    Buy,
    Sell,
}

#[derive(Clone, Debug)]
pub struct Quote {
    price: Decimal,
    received: i64,
    cached: bool,
}

impl Quote {
    pub fn new(price: &str, received: i64, cached: bool) -> Result<Self, Error> {
        Ok(Self {
            price: Decimal::parse(price, 18, false).ok_or(Error::InvalidPrice)?,
            received,
            cached,
        })
    }

    fn fresh(&self, now: i64) -> bool {
        !self.cached
            && now
                .checked_sub(self.received)
                .is_some_and(|age| (0..=90).contains(&age))
    }
}

pub type Quotes = BTreeMap<String, Quote>;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Position {
    symbol: String,
    units: Decimal,
    cost: Decimal,
}

impl Position {
    pub fn symbol(&self) -> &str {
        &self.symbol
    }
    pub fn units(&self) -> &Decimal {
        &self.units
    }
    pub fn cost(&self) -> &Decimal {
        &self.cost
    }

    /// Matches Position.average outside Python's local ledger context.
    /// Never used to release cost on sale.
    pub fn average(&self) -> Decimal {
        self.cost.div(&self.units, DISPLAY)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Fill {
    pub symbol: String,
    pub pair: String,
    pub side: Side,
    pub units: Decimal,
    pub price: Decimal,
    pub fee_pct: Decimal,
    pub gross: Decimal,
    pub commission: Decimal,
    pub released: Decimal,
    pub realized: Decimal,
    pub cash_after: Decimal,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Mark {
    Missing,
    Stale,
    Priced {
        value: Decimal,
        unrealized: Decimal,
        return_pct: Decimal,
    },
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Totals {
    pub value: Decimal,
    pub unrealized: Decimal,
    pub return_pct: Decimal,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Valuation {
    pub cost: Decimal,
    pub marks: BTreeMap<String, Mark>,
    /// Absent if any open holding lacks a fresh price.
    pub totals: Option<Totals>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Portfolio {
    initial: Decimal,
    cash: Decimal,
    realized: Decimal,
    fee: Decimal,
    positions: BTreeMap<String, Position>,
}

fn fee_rate(text: &str) -> Result<Decimal, Error> {
    let fee = Decimal::parse(text, 6, true)
        .ok_or(Error::InvalidFee)?
        .stored();
    if !fee.sub(&Decimal::hundred(), LEDGER).negative() {
        return Err(Error::InvalidFee);
    }
    Ok(fee)
}

fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id
            .bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
}

impl Portfolio {
    pub fn new(capital: &str, fee_pct: &str) -> Result<Self, Error> {
        let initial = Decimal::parse(capital, 12, false)
            .ok_or(Error::InvalidCapital)?
            .stored();
        Ok(Self {
            cash: initial.clone(),
            initial,
            realized: Decimal::default(),
            fee: fee_rate(fee_pct)?,
            positions: BTreeMap::new(),
        })
    }

    pub fn initial(&self) -> &Decimal {
        &self.initial
    }
    pub fn cash(&self) -> &Decimal {
        &self.cash
    }
    pub fn realized(&self) -> &Decimal {
        &self.realized
    }
    pub fn fee_pct(&self) -> &Decimal {
        &self.fee
    }
    pub fn positions(&self) -> &BTreeMap<String, Position> {
        &self.positions
    }

    pub fn set_fee(&mut self, rate: &str) -> Result<(), Error> {
        self.fee = fee_rate(rate)?;
        Ok(())
    }

    /// Apply a simulated fill. All rejections leave the portfolio unchanged.
    pub fn trade(
        &mut self,
        symbol: &str,
        pair: &str,
        side: Side,
        quantity: &str,
        quotes: &Quotes,
        now: i64,
    ) -> Result<Fill, Error> {
        let units = Decimal::parse(quantity, 12, false).ok_or(Error::InvalidQuantity)?;
        if !valid_id(symbol) || !valid_id(pair) {
            return Err(Error::InvalidMarket);
        }
        let old = self.positions.get(pair);
        if old.is_some_and(|position| position.symbol() != symbol) {
            return Err(Error::InvalidMarket);
        }
        let price = &quotes
            .get(pair)
            .filter(|q| q.fresh(now))
            .ok_or(Error::FreshQuoteRequired)?
            .price;
        let zero = Decimal::default();
        let held = old.map_or(&zero, |p| &p.units);
        let cost = old.map_or(&zero, |p| &p.cost);
        let gross = units.mul(price, LEDGER);
        let commission = gross
            .mul(&self.fee, LEDGER)
            .div(&Decimal::hundred(), LEDGER);

        let (cash, balance, basis, released, realized) = match side {
            Side::Buy => {
                let cash = self.cash.sub(&gross, LEDGER).sub(&commission, LEDGER);
                if cash.negative() {
                    return Err(Error::InsufficientCash);
                }
                (
                    cash,
                    held.add(&units),
                    cost.add(&gross).add(&commission),
                    zero.clone(),
                    zero,
                )
            }
            Side::Sell => {
                let balance = held.sub(&units, LEDGER);
                if balance.negative() {
                    return Err(Error::InsufficientUnits);
                }
                let released = if balance.is_zero() {
                    cost.clone()
                } else {
                    cost.partial_cost(&units, held)
                };
                let cash = self.cash.add(&gross).sub(&commission, LEDGER);
                let pnl = gross.sub(&commission, LEDGER).sub(&released, LEDGER);
                (cash, balance, cost.sub(&released, LEDGER), released, pnl)
            }
        };

        self.cash = cash.stored();
        self.realized = self.realized.add(&realized).stored();
        if balance.is_zero() {
            self.positions.remove(pair);
        } else {
            self.positions.insert(
                pair.into(),
                Position {
                    symbol: symbol.into(),
                    units: balance.stored(),
                    cost: basis.stored(),
                },
            );
        }
        Ok(Fill {
            symbol: symbol.into(),
            pair: pair.into(),
            side,
            units,
            price: price.clone(),
            fee_pct: self.fee.clone(),
            gross,
            commission,
            released,
            realized,
            cash_after: self.cash.clone(),
        })
    }

    pub fn valuation(&self, quotes: &Quotes, now: i64) -> Valuation {
        let mut positions: Vec<_> = self.positions.iter().collect();
        positions.sort_by_key(|(_, p)| &p.symbol);
        let mut marks = BTreeMap::new();
        let mut cost = Decimal::default();
        let mut invested = Decimal::default();
        let mut complete = true;
        for (pair, p) in positions {
            cost = cost.add(&p.cost);
            let mark = match quotes.get(pair) {
                None => Mark::Missing,
                Some(q) if !q.fresh(now) => Mark::Stale,
                Some(q) => {
                    let value = p.units.mul(&q.price, LEDGER);
                    invested = invested.add(&value);
                    // Per-row fields are computed by portfolio_ui at ambient precision.
                    let unrealized = value.sub(&p.cost, DISPLAY);
                    let return_pct = unrealized
                        .mul(&Decimal::hundred(), DISPLAY)
                        .div(&p.cost, DISPLAY);
                    Mark::Priced {
                        value,
                        unrealized,
                        return_pct,
                    }
                }
            };
            complete &= matches!(mark, Mark::Priced { .. });
            marks.insert(pair.clone(), mark);
        }
        let totals = complete.then(|| {
            let value = self.cash.add(&invested);
            let unrealized = invested.sub(&cost, LEDGER);
            let return_pct = value
                .sub(&self.initial, LEDGER)
                .mul(&Decimal::hundred(), LEDGER)
                .div(&self.initial, LEDGER);
            Totals {
                value,
                unrealized,
                return_pct,
            }
        });
        Valuation {
            cost,
            marks,
            totals,
        }
    }
}
