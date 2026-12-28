"""Quiet Trend Forex — pure signal and sizing maths.

Nothing in this module touches the network, the filesystem, or the clock.
Given hourly closes for a handful of major dollar pairs it answers one
question: what fraction of paper equity should sit in each pair right now?

The temperament is deliberately dull:

* direction comes from a slow/fast EMA spread (24h vs 96h) blended with
  120h momentum, both divided by realised volatility so a loud pair does
  not shout over a quiet one;
* a deadband keeps the book flat when the blend is weak — most hours,
  most pairs, no position at all;
* no pair may exceed 12% of equity and the whole book may not exceed
  35% gross, however confident the blend feels;
* positions walk toward their targets in slices of at most 3% of equity
  per tick, so a regime flip is a stroll, not a jump;
* if equity is down 0.8% from the day's opening mark, every target goes
  to zero and the slices walk the book home.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

FAST_HOURS = 24
SLOW_HOURS = 96
MOMENTUM_HOURS = 120
PAIR_CAP = 0.12          # max |weight| for a single pair, fraction of equity
GROSS_CAP = 0.35         # max sum of |weights| across the book
SLICE = 0.03             # max weight change per pair per tick
DEADBAND = 0.15          # |score| below this means "no opinion, stay flat"
DAILY_STOP = 0.008       # 0.8% down from day-start equity flattens targets
MIN_TRADE_USD = 250.0    # ignore slices smaller than this notional

# symbol -> Kraken public OHLC pair name
PAIRS = {
    "EUR-USD": "EURUSD",
    "GBP-USD": "GBPUSD",
    "AUD-USD": "AUDUSD",
    "USD-CAD": "USDCAD",
    "USD-CHF": "USDCHF",
}


@dataclass(frozen=True)
class Reading:
    """One pair's opinion at one tick."""

    symbol: str
    price: float
    score: float        # -1..1, signed conviction
    target: float       # target weight before the gross cap, fraction of equity


def ema(values: list[float], period: int) -> float:
    """Exponential moving average of the tail of ``values``.

    Seeded with the first value and smoothed with k = 2/(period+1), the
    textbook convention.  An empty series is a programming error, not a
    market view, so it raises.
    """
    if not values:
        raise ValueError("ema() needs at least one value")
    if period < 1:
        raise ValueError("ema() period must be positive")
    k = 2.0 / (period + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc += k * (v - acc)
    return acc


def hourly_sigma(closes: list[float], window: int = MOMENTUM_HOURS) -> float:
    """Stdev of hourly log returns over the last ``window`` hours.

    Returns 0.0 when there is not enough history to say anything; callers
    treat that as "no signal" rather than dividing by a made-up number.
    """
    tail = closes[-(window + 1):]
    if len(tail) < 3 or any(p <= 0 for p in tail):
        return 0.0
    rets = [math.log(b / a) for a, b in zip(tail, tail[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var)


def score_pair(closes: list[float]) -> float:
    """Blend EMA trend and momentum into a -1..1 conviction score.

    Both ingredients are expressed in units of the pair's own volatility:
    the EMA spread as a fraction of price over a typical day's move, the
    120h log return over a typical 120h move.  ``tanh`` then squashes
    each into -1..1 so one wild week cannot dominate the book.
    """
    need = MOMENTUM_HOURS + 1
    if len(closes) < need or closes[-1] <= 0:
        return 0.0
    sigma = hourly_sigma(closes)
    if sigma <= 0:
        return 0.0
    fast = ema(closes[-SLOW_HOURS * 2:], FAST_HOURS)
    slow = ema(closes[-SLOW_HOURS * 2:], SLOW_HOURS)
    spread = (fast - slow) / closes[-1]
    trend_z = spread / (sigma * math.sqrt(FAST_HOURS))
    momentum = math.log(closes[-1] / closes[-1 - MOMENTUM_HOURS])
    momentum_z = momentum / (sigma * math.sqrt(MOMENTUM_HOURS))
    blended = 0.55 * math.tanh(trend_z) + 0.45 * math.tanh(momentum_z)
    return max(-1.0, min(1.0, blended))


def target_weight(score: float) -> float:
    """Map a conviction score to a target weight, honouring the deadband."""
    if abs(score) < DEADBAND:
        return 0.0
    # Rescale so a score just past the deadband starts near zero weight
    # instead of jumping straight to a meaningful position.
    scaled = (abs(score) - DEADBAND) / (1.0 - DEADBAND)
    return math.copysign(PAIR_CAP * scaled, score)


def read_book(closes_by_symbol: dict[str, list[float]]) -> list[Reading]:
    """Score every known pair that has usable history, in PAIRS order."""
    readings = []
    for symbol in PAIRS:
        closes = closes_by_symbol.get(symbol) or []
        if not closes or closes[-1] <= 0:
            continue
        score = score_pair(closes)
        readings.append(
            Reading(symbol=symbol, price=closes[-1], score=score,
                    target=target_weight(score))
        )
    return readings


def apply_gross_cap(targets: dict[str, float]) -> dict[str, float]:
    """Scale all targets down proportionally if gross exceeds the cap."""
    gross = sum(abs(w) for w in targets.values())
    if gross <= GROSS_CAP or gross == 0:
        return dict(targets)
    factor = GROSS_CAP / gross
    return {symbol: w * factor for symbol, w in targets.items()}


def daily_stop_hit(equity: float, day_start_equity: float) -> bool:
    """True when equity has fallen at least DAILY_STOP from the day mark."""
    if day_start_equity <= 0:
        return False
    return equity <= day_start_equity * (1.0 - DAILY_STOP)


@dataclass(frozen=True)
class Slice:
    """One order-sized step toward a target weight."""

    symbol: str
    delta_weight: float   # signed, fraction of equity
    notional_usd: float   # signed dollars this step represents

    @property
    def side(self) -> str:
        return "buy" if self.delta_weight > 0 else "sell"


def plan_slices(
    readings: list[Reading],
    current_weights: dict[str, float],
    equity: float,
    day_start_equity: float,
) -> list[Slice]:
    """Turn readings plus current weights into this tick's slices.

    When the daily stop is hit every target is treated as zero, so the
    same slicing machinery that builds positions also unwinds them.
    Slices below MIN_TRADE_USD are dropped as noise.
    """
    if equity <= 0:
        return []
    stopped = daily_stop_hit(equity, day_start_equity)
    targets = {r.symbol: (0.0 if stopped else r.target) for r in readings}
    if not stopped:
        targets = apply_gross_cap(targets)
    slices = []
    for reading in readings:
        current = current_weights.get(reading.symbol, 0.0)
        gap = targets[reading.symbol] - current
        step = max(-SLICE, min(SLICE, gap))
        notional = step * equity
        if abs(notional) < MIN_TRADE_USD:
            continue
        slices.append(Slice(symbol=reading.symbol, delta_weight=step,
                            notional_usd=notional))
    return slices


def client_order_id(race_commit: str, counter: int) -> str:
    """Tag an order with the submitted commit and a monotone counter.

    Format ``mf1.<commit8>.<n>`` — the venue echoes it back on every
    fill, which is how the entry proves its orders came from this code.
    """
    tag = (race_commit or "unknown0")[:8]
    if counter < 1:
        raise ValueError("counter must be positive")
    return f"mf1.{tag}.{counter}"
