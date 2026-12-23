//! Base-ten arithmetic for the bounded inputs of the v0.9 ledger.
use num_bigint::{BigInt, Sign};
use std::fmt;

pub(crate) const LEDGER: i32 = 100;
pub(crate) const DISPLAY: i32 = 28;
const RELEASE_SCALE: i32 = 40;

/// A signed integer times 10^(-scale). Display preserves fixed-point scale.
/// Construction and arithmetic are restricted to the accounting domain.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Decimal {
    coefficient: BigInt,
    scale: i32,
    negative_zero: bool,
}

fn ten(power: i32) -> BigInt {
    BigInt::from(10).pow(power.try_into().expect("nonnegative decimal shift"))
}

fn digits(value: &BigInt) -> i32 {
    value.magnitude().to_str_radix(10).len() as i32
}

/// Divide magnitudes, rounding the nearest integer with ties to even.
fn half_even(n: &BigInt, d: &BigInt) -> BigInt {
    let q = n / d;
    let twice = (n % d) * 2u8;
    if twice > *d || (twice == *d && q.bit(0)) {
        q + 1
    } else {
        q
    }
}

impl Decimal {
    fn new(coefficient: BigInt, scale: i32) -> Self {
        Self {
            coefficient,
            scale,
            negative_zero: false,
        }
    }

    pub(crate) fn hundred() -> Self {
        Self::new(100.into(), 0)
    }

    /// Decode canonical fixed-point ledger output, including signed amounts
    /// and derived scales beyond the limits for user inputs.
    pub(crate) fn from_stored(text: &str) -> Option<Self> {
        if text.len() > 256 {
            return None;
        }
        let negative = text.starts_with('-');
        let raw = text.strip_prefix('-').unwrap_or(text);
        let (whole, fraction) = raw.split_once('.').unwrap_or((raw, ""));
        let digits = format!("{whole}{fraction}");
        if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        let coefficient: BigInt = digits.parse().ok()?;
        let negative_zero = negative && coefficient == BigInt::ZERO;
        let value = Self {
            coefficient: if negative { -coefficient } else { coefficient },
            scale: fraction.len().try_into().ok()?,
            negative_zero,
        };
        (value.to_string() == text).then_some(value)
    }

    /// Check the exponent before expanding any power of ten. Do not normalize
    /// trailing zeros away before enforcing the input scale.
    pub(crate) fn parse(text: &str, places: i32, allow_zero: bool) -> Option<Self> {
        if text.len() > 256 {
            return None;
        }
        let raw = text.trim().replace('_', "");
        let negative = raw.starts_with('-');
        let raw = raw.strip_prefix(['+', '-']).unwrap_or(&raw);
        let (mantissa, exponent) = match raw.split_once(['e', 'E']) {
            Some((m, e)) => (m, e.parse::<i32>().ok()?),
            None => (raw, 0),
        };
        let (whole, fraction) = mantissa.split_once('.').unwrap_or((mantissa, ""));
        let digits_text = format!("{whole}{fraction}");
        if digits_text.is_empty() || !digits_text.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        let coefficient: BigInt = digits_text.parse().ok()?;
        let scale = (fraction.len() as i32).checked_sub(exponent)?;
        if scale > places || scale < digits(&coefficient) - 16 {
            return None;
        }
        if coefficient == BigInt::ZERO {
            return allow_zero.then_some(Self {
                coefficient,
                scale,
                negative_zero: negative,
            });
        }
        (!negative).then_some(Self::new(coefficient, scale))
    }

    pub(crate) fn is_zero(&self) -> bool {
        self.coefficient == BigInt::ZERO
    }

    pub(crate) fn negative(&self) -> bool {
        self.coefficient.sign() == Sign::Minus
    }

    /// Compare numeric values independently of their serialized scale.
    pub fn numeric_cmp(&self, other: &Self) -> std::cmp::Ordering {
        let scale = self.scale.max(other.scale);
        self.scaled(scale).cmp(&other.scaled(scale))
    }

    /// Python stores amounts via format(value, "f") and reads them back.
    pub(crate) fn stored(mut self) -> Self {
        if self.scale < 0 {
            self.coefficient *= ten(-self.scale);
            self.scale = 0;
        }
        self
    }

    fn scaled(&self, scale: i32) -> BigInt {
        &self.coefficient * ten(scale - self.scale)
    }

    fn quantize(&self, scale: i32) -> Self {
        if self.scale <= scale {
            return Self::new(self.scaled(scale), scale);
        }
        let n = BigInt::from(self.coefficient.magnitude().clone());
        let rounded = half_even(&n, &ten(self.scale - scale));
        Self::new(if self.negative() { -rounded } else { rounded }, scale)
    }

    fn rounded(mut self, precision: i32) -> Self {
        let discard = digits(&self.coefficient) - precision;
        if discard > 0 {
            self = self.quantize(self.scale - discard);
            // Rounding a run of nines can add one significant digit.
            if digits(&self.coefficient) > precision {
                self.coefficient /= 10;
                self.scale -= 1;
            }
        }
        self
    }

    pub(crate) fn add(&self, other: &Self) -> Self {
        let scale = self.scale.max(other.scale);
        Self::new(self.scaled(scale) + other.scaled(scale), scale).rounded(LEDGER)
    }

    pub(crate) fn sub(&self, other: &Self, precision: i32) -> Self {
        let scale = self.scale.max(other.scale);
        Self::new(self.scaled(scale) - other.scaled(scale), scale).rounded(precision)
    }

    pub(crate) fn mul(&self, other: &Self, precision: i32) -> Self {
        let mut result = Self::new(
            &self.coefficient * &other.coefficient,
            self.scale + other.scale,
        );
        result.negative_zero = result.is_zero()
            && ((self.negative() || self.negative_zero)
                != (other.negative() || other.negative_zero));
        result.rounded(precision)
    }

    /// All divisors here are positive (initial capital, held units, basis or 100).
    pub(crate) fn div(&self, divisor: &Self, precision: i32) -> Self {
        debug_assert_eq!(divisor.coefficient.sign(), Sign::Plus);
        let preferred = self.scale - divisor.scale;
        if self.is_zero() {
            return Self {
                scale: preferred,
                ..self.clone()
            };
        }
        let mut n = BigInt::from(self.coefficient.magnitude().clone());
        let mut d = divisor.coefficient.clone();
        // Find floor(log10(n/d)) by comparing aligned integer magnitudes.
        let mut order = digits(&n) - digits(&d);
        if &n * ten((-order).max(0)) < &d * ten(order.max(0)) {
            order -= 1;
        }
        let shift = precision - 1 - order;
        n *= ten(shift.max(0));
        d *= ten((-shift).max(0));
        let mut scale = preferred + shift;
        let mut q = half_even(&n, &d);
        if &q * &d == n {
            // Exact quotients shed padding only down to Decimal's preferred scale.
            while scale > preferred && &q % 10u8 == BigInt::ZERO {
                q /= 10;
                scale -= 1;
            }
        }
        Self::new(if self.negative() { -q } else { q }, scale).rounded(precision)
    }

    pub(crate) fn partial_cost(&self, sold: &Self, held: &Self) -> Self {
        self.mul(sold, LEDGER)
            .div(held, LEDGER)
            .quantize(RELEASE_SCALE)
    }
}

impl fmt::Display for Decimal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.negative() || self.negative_zero {
            f.write_str("-")?;
        }
        let text = self.coefficient.magnitude().to_str_radix(10);
        if self.scale <= 0 {
            f.write_str(&text)?;
            if !self.is_zero() {
                f.write_str(&"0".repeat((-self.scale) as usize))?;
            }
            return Ok(());
        }
        let scale = self.scale as usize;
        if scale >= text.len() {
            write!(f, "0.{}{text}", "0".repeat(scale - text.len()))
        } else {
            let (whole, fraction) = text.split_at(text.len() - scale);
            write!(f, "{whole}.{fraction}")
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn release_scale_ties_go_to_even_in_both_directions() {
        for (n, expected) in [(25, 2), (35, 4), (-25, -2), (-35, -4)] {
            let raw = Decimal::new(n.into(), 41);
            assert_eq!(raw.quantize(40), Decimal::new(expected.into(), 40));
        }
    }

    #[test]
    fn ledger_precision_ties_and_carry() {
        let base = ten(100);
        for (extra, expected) in [(25, 2), (35, 4)] {
            assert_eq!(
                Decimal::new(&base + extra, 1).rounded(LEDGER),
                Decimal::new(ten(99) + expected, 0)
            );
        }
        assert_eq!(
            Decimal::new(ten(101) - 1, 1).rounded(LEDGER),
            Decimal::new(ten(99), -1)
        );
    }

    #[test]
    fn division_rounds_from_the_exact_remainder() {
        let d = Decimal::new(8.into(), 0);
        for (n, expected) in [(1, "0.12"), (3, "0.38"), (-3, "-0.38")] {
            assert_eq!(Decimal::new(n.into(), 0).div(&d, 2).to_string(), expected);
        }
        assert_eq!(
            Decimal::new(1000.into(), 2).div(&d, LEDGER).to_string(),
            "1.25"
        );
    }
}
