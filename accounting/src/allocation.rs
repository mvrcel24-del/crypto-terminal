use crate::{Decimal, Mark, Portfolio, Quotes, Valuation, decimal::DISPLAY};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum AllocationKind {
    Cash,
    Holding { pair: String, symbol: String },
    Other,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AllocationSlice {
    pub kind: AllocationKind,
    pub value: Decimal,
    pub percent: Decimal,
}

impl Portfolio {
    /// Cash first, then the five largest marked holdings and an Other bucket.
    /// Equal values sort by symbol and then pair, matching the ledger order.
    pub fn allocation(&self, quotes: &Quotes, now: i64) -> Option<Vec<AllocationSlice>> {
        self.allocation_from(&self.valuation(quotes, now))
    }

    fn allocation_from(&self, valuation: &Valuation) -> Option<Vec<AllocationSlice>> {
        let total = &valuation.totals.as_ref()?.value;
        if total.is_zero() {
            return None;
        }
        let mut holdings: Vec<_> = self
            .positions()
            .iter()
            .filter_map(|(pair, pos)| match &valuation.marks[pair] {
                Mark::Priced { value, .. } => Some((pair, pos.symbol(), value)),
                _ => None,
            })
            .collect();
        holdings.sort_by(|a, b| {
            b.2.numeric_cmp(a.2)
                .then_with(|| a.1.cmp(b.1))
                .then_with(|| a.0.cmp(b.0))
        });

        let slice = |kind, value: &Decimal| AllocationSlice {
            kind,
            value: value.clone(),
            percent: value.mul(&Decimal::hundred(), DISPLAY).div(total, DISPLAY),
        };
        let mut result = Vec::new();
        if !self.cash().is_zero() {
            result.push(slice(AllocationKind::Cash, self.cash()));
        }
        for (pair, symbol, value) in holdings.iter().take(5) {
            result.push(slice(
                AllocationKind::Holding {
                    pair: (*pair).clone(),
                    symbol: (*symbol).into(),
                },
                value,
            ));
        }
        if holdings.len() > 5 {
            // Sum all remaining marked values at ledger precision.
            let other = holdings[5..]
                .iter()
                .fold(Decimal::default(), |sum, (_, _, value)| sum.add(value));
            result.push(slice(AllocationKind::Other, &other));
        }
        Some(result)
    }
}
