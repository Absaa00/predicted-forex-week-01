"""Unit tests for the Quiet Trend Forex maths and bind receipt checks.

Run with:  python3 -m unittest test_strategy -v
Everything here is offline and deterministic.
"""

import json
import math
import unittest
from pathlib import Path

import bind
import bot
import strategy


def trending(start: float, hourly: float, hours: int = 240,
             wobble: float = 0.001) -> list[float]:
    return [start * math.exp(hourly * h + wobble * math.sin(h / 5.0))
            for h in range(hours)]


class EmaTests(unittest.TestCase):
    def test_constant_series(self):
        self.assertAlmostEqual(strategy.ema([2.5] * 50, 24), 2.5)

    def test_tracks_rise(self):
        rising = [float(i) for i in range(1, 101)]
        self.assertGreater(strategy.ema(rising, 24), strategy.ema(rising, 96))

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            strategy.ema([], 24)


class ScoreTests(unittest.TestCase):
    def test_uptrend_scores_positive(self):
        self.assertGreater(strategy.score_pair(trending(1.08, 0.0004)), 0.3)

    def test_downtrend_scores_negative(self):
        self.assertLess(strategy.score_pair(trending(1.08, -0.0004)), -0.3)

    def test_short_history_is_neutral(self):
        self.assertEqual(strategy.score_pair(trending(1.08, 0.001, hours=60)), 0.0)

    def test_flat_series_is_neutral(self):
        self.assertEqual(strategy.score_pair([1.08] * 240), 0.0)

    def test_score_stays_in_bounds(self):
        wild = trending(1.08, 0.01, wobble=0.02)
        self.assertLessEqual(abs(strategy.score_pair(wild)), 1.0)


class SizingTests(unittest.TestCase):
    def test_deadband_means_flat(self):
        self.assertEqual(strategy.target_weight(0.10), 0.0)
        self.assertEqual(strategy.target_weight(-0.14), 0.0)

    def test_full_conviction_hits_pair_cap(self):
        self.assertAlmostEqual(strategy.target_weight(1.0), strategy.PAIR_CAP)
        self.assertAlmostEqual(strategy.target_weight(-1.0), -strategy.PAIR_CAP)

    def test_gross_cap_scales_proportionally(self):
        targets = {symbol: 0.12 for symbol in strategy.PAIRS}  # 60% gross
        capped = strategy.apply_gross_cap(targets)
        self.assertAlmostEqual(sum(abs(w) for w in capped.values()),
                               strategy.GROSS_CAP)
        self.assertEqual(len(set(capped.values())), 1)  # ratios preserved

    def test_gross_under_cap_untouched(self):
        targets = {"EUR-USD": 0.10, "USD-CAD": -0.05}
        self.assertEqual(strategy.apply_gross_cap(targets), targets)


class SliceTests(unittest.TestCase):
    def reading(self, symbol, target):
        return strategy.Reading(symbol=symbol, price=1.1, score=0.9, target=target)

    def test_slice_never_exceeds_step(self):
        slices = strategy.plan_slices([self.reading("EUR-USD", 0.12)],
                                      {}, 100_000.0, 100_000.0)
        self.assertEqual(len(slices), 1)
        self.assertAlmostEqual(slices[0].delta_weight, strategy.SLICE)
        self.assertEqual(slices[0].side, "buy")

    def test_at_target_no_slice(self):
        slices = strategy.plan_slices([self.reading("EUR-USD", 0.05)],
                                      {"EUR-USD": 0.05}, 100_000.0, 100_000.0)
        self.assertEqual(slices, [])

    def test_tiny_slice_dropped(self):
        slices = strategy.plan_slices([self.reading("EUR-USD", 0.001)],
                                      {}, 100_000.0, 100_000.0)
        self.assertEqual(slices, [])

    def test_daily_stop_unwinds(self):
        # Down 1% on the day: targets zero out, existing long gets sold.
        slices = strategy.plan_slices([self.reading("EUR-USD", 0.12)],
                                      {"EUR-USD": 0.09}, 99_000.0, 100_000.0)
        self.assertEqual(len(slices), 1)
        self.assertEqual(slices[0].side, "sell")
        self.assertAlmostEqual(slices[0].delta_weight, -strategy.SLICE)

    def test_daily_stop_boundary(self):
        self.assertTrue(strategy.daily_stop_hit(99_200.0, 100_000.0))
        self.assertFalse(strategy.daily_stop_hit(99_300.0, 100_000.0))
        self.assertFalse(strategy.daily_stop_hit(50_000.0, 0.0))

    def test_book_gross_never_exceeds_cap(self):
        readings = [self.reading(s, 0.12) for s in strategy.PAIRS]
        slices = strategy.plan_slices(readings, {}, 100_000.0, 100_000.0)
        # First tick is slice-limited: 5 pairs x 3% = 15% <= 35% gross.
        self.assertLessEqual(sum(abs(s.delta_weight) for s in slices),
                             strategy.GROSS_CAP)


class TagTests(unittest.TestCase):
    def test_format(self):
        self.assertEqual(strategy.client_order_id("45238e33deadbeef", 21),
                         "mf1.45238e33.21")

    def test_counter_must_be_positive(self):
        with self.assertRaises(ValueError):
            strategy.client_order_id("45238e33", 0)


class BindTests(unittest.TestCase):
    def test_shipped_receipt_is_consistent(self):
        doc = json.loads((Path(__file__).parent / "PREDICTED.json").read_text())
        self.assertEqual(bind.problems(doc), [])

    def test_tampered_nonce_flagged(self):
        doc = json.loads((Path(__file__).parent / "PREDICTED.json").read_text())
        doc["order"]["client_order_id"] = "mf1:someone-elses-nonce"
        self.assertTrue(any("differs" in p for p in bind.problems(doc)))


class VenueParsingTests(unittest.TestCase):
    def test_weights_from_market_value_and_short_side(self):
        payload = {"positions": [
            {"symbol": "EUR-USD", "qty": "5000", "market_value": "5400"},
            {"symbol": "USD-CHF", "qty": "4000", "side": "short",
             "market_value": "3500"},
            {"symbol": "BTC-USD", "qty": "1", "market_value": "90000"},
        ]}
        weights = bot.current_weights(payload, 100_000.0, {})
        self.assertAlmostEqual(weights["EUR-USD"], 0.054)
        self.assertAlmostEqual(weights["USD-CHF"], -0.035)
        self.assertNotIn("BTC-USD", weights)  # forex book only

    def test_weights_fall_back_to_qty_times_price(self):
        payload = [{"symbol": "GBP-USD", "qty": -2000}]
        weights = bot.current_weights(payload, 100_000.0, {"GBP-USD": 1.25})
        self.assertAlmostEqual(weights["GBP-USD"], -0.025)

    def test_equity_digging(self):
        self.assertEqual(bot.equity_of({"account": {"equity": "99999.55"}}),
                         99999.55)
        self.assertIsNone(bot.equity_of({"nope": 1}))


if __name__ == "__main__":
    unittest.main()
