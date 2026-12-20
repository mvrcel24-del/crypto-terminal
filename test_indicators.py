"""Numerical reference cases for trailing indicators."""

import math
import unittest

from indicators import ema, rsi, sma, volatility, warmup


class IndicatorTests(unittest.TestCase):
    def test_sma_windows(self):
        prices = list(range(1, 61))
        for period in (20, 50):
            values = sma(prices, period)
            self.assertTrue(math.isnan(values[period - 2]))
            self.assertEqual(values[period - 1], (period + 1) / 2)
            self.assertEqual(values[-1], 60 - (period - 1) / 2)

    def test_ema_seed_and_recursive_weight(self):
        values = ema(list(range(1, 21)) + [21, 32.5])
        self.assertTrue(math.isnan(values[18]))
        self.assertEqual(values[19:], [10.5, 11.5, 13.5])

    def test_wilder_seed_and_smoothing(self):
        # Seven gains of 2 and seven losses of 1, then a loss of 7.
        prices = [100]
        for change in [2, -1] * 7 + [-7]:
            prices.append(prices[-1] + change)
        values = rsi(prices)
        self.assertTrue(math.isnan(values[13]))
        self.assertAlmostEqual(values[14], 100 * 2 / 3)
        # New averages are 13/14 and (6.5+7)/14.
        self.assertAlmostEqual(values[15], 100 * 13 / 26.5)

    def test_rsi_limits(self):
        self.assertEqual(rsi(list(range(1, 30)))[-1], 100)
        self.assertEqual(rsi(list(range(30, 0, -1)))[-1], 0)
        self.assertEqual(rsi([20] * 30)[-1], 50)

    def test_rolling_return_sample_deviation(self):
        # One return of 10% and 19 zero returns have sample SD 10/sqrt(20).
        values = volatility([100] + [110] * 21)
        self.assertTrue(math.isnan(values[19]))
        self.assertAlmostEqual(values[20], 10 / math.sqrt(20))
        self.assertEqual(values[21], 0)
        self.assertAlmostEqual(volatility([100, 110, 99], 2)[2], math.sqrt(200))

    def test_first_visible_value(self):
        for name, function in (("sma20", lambda p: sma(p, 20)), ("sma50", lambda p: sma(p, 50)),
                               ("ema20", ema), ("rsi", rsi), ("volatility", volatility)):
            start = warmup({name})
            values = function(list(range(1, start + 2)))
            self.assertTrue(math.isfinite(values[start]), name)

    def test_return_overflow(self):
        with self.assertRaisesRegex(ValueError, "out of range"):
            volatility([1e-300, 1e300] + [1.0] * 19)
