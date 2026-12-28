"""Quiet-trend sizing for major forex pairs, tuned for MPPM(gamma=10).

Five trading days, one variance-hating score: the book stays small,
leans with the multi-day trend in slices, and never argues with it.
Position size grows smoothly with signal strength, so a sleepy
holiday tape produces tiny positions instead of a binary all-in.

Pure functions only -- no I/O -- so the live bot, the dry run and the
offline checks all share this code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Major USD pairs, named as the venue lists them (base-quote.venue).
# bot.py intersects this with GET /v1/instruments?asset_class=fx and
# trades only what the venue actually takes that day.
PAIRS = (
    "EUR-USD.KRAKEN",
    "GBP-USD.KRAKEN",
    "AUD-USD.KRAKEN",
    "USD-CAD.KRAKEN",
    "USD-CHF.KRAKEN",
)

# Risk budget.  Gross notional is capped at 35% of equity: major pairs
# move ~0.05% an hour, so even a full book keeps daily equity sigma
# near 0.1%, where the gamma=10 variance penalty is a rounding error
# and a steady drift can actually score above the cash-par floor.
# Weak signals still size tiny -- weight is proportional to |score|.
GROSS_CAP = 0.35        # max total |notional| as a fraction of equity
PER_PAIR_CAP = 0.12     # max |notional| in one pair, fraction of equity
DAILY_STOP = 0.008      # flatten everything on a 0.8% down day
ADVERSE_24H = 0.006     # flatten one pair on a 0.6% adverse day move
ENTRY_SLICES = 3        # tranches per fresh entry (timing-variance control)
REBALANCE_BAND = 0.25   # only adjust when target moves >25% from current
DEAD_ZONE = 0.08        # |score| below this is noise, not a trend


@dataclass(frozen=True)
class Signal:
    pair: str
    price: float
    score: float        # roughly -1..1, sign is the trade direction
    vol_1h: float       # stdev of hourly log returns


def ema(values: list[float], span: int) -> float:
    if not values:
        raise ValueError("ema needs at least one value")
    k = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1.0 - k)
    return acc


def hourly_vol(closes: list[float]) -> float:
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 24:
        return 0.0006
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return max(math.sqrt(var), 1e-5)


def signal_for(pair: str, closes: list[float]) -> Signal:
    """Blend EMA trend (24h vs 96h) with 120h momentum, vol-normalised.

    Forex trends are slow and hourly noise is tiny, so both ingredients
    are scaled by the pair's own hourly volatility with a floor: in a
    dead-calm tape a two-pip wiggle must not read as a trend.
    """
    closes = [c for c in closes if c > 0]
    if len(closes) < 168:
        raise ValueError(f"{pair}: need >=168 hourly closes, got {len(closes)}")
    price = closes[-1]
    vol = max(hourly_vol(closes[-169:]), 0.0004)
    spread = (ema(closes, 24) - ema(closes, 96)) / price
    mom120 = closes[-1] / closes[-121] - 1.0
    mom24 = closes[-1] / closes[-25] - 1.0
    trend_part = math.tanh(spread / (3.0 * vol))
    mom_part = math.tanh(mom120 / (10.0 * vol))
    score = 0.6 * trend_part + 0.4 * mom_part
    # A sharp last-day reversal against the blend halves conviction
    # until the averages catch up: never catch a falling pair.
    if score * mom24 < 0 and abs(mom24) > 6.0 * vol:
        score *= 0.5
    return Signal(pair=pair, price=price, score=score, vol_1h=vol)


def target_weights(signals: list[Signal]) -> dict[str, float]:
    """Signed target notional per pair, as a fraction of equity.

    Weight is proportional to |score| (weak tape, small book), damped
    when a pair is unusually volatile, then scaled under the gross cap.
    """
    raw: dict[str, float] = {}
    for sig in signals:
        if abs(sig.score) < DEAD_ZONE:
            raw[sig.pair] = 0.0
            continue
        conviction = min(abs(sig.score), 1.0)
        vol_damp = min(1.0, 0.0008 / sig.vol_1h)
        raw[sig.pair] = math.copysign(
            PER_PAIR_CAP * conviction * vol_damp, sig.score)
    gross = sum(abs(w) for w in raw.values())
    if gross > GROSS_CAP:
        scale = GROSS_CAP / gross
        raw = {p: w * scale for p, w in raw.items()}
    return raw


def unit_value_usd(pair: str, price: float) -> float:
    """US-dollar value of one unit of the base currency.

    EUR-USD at 1.07: one euro is worth $1.07.  USD-CAD at 1.44: one
    unit of base is one US dollar by definition.
    """
    base, _, quote = pair.split(".")[0].partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(f"{pair}: no USD side to size against")


def plan_orders(
    targets: dict[str, float],
    current_notional: dict[str, float],
    equity: float,
    prices: dict[str, float],
) -> list[dict]:
    """Turn target weights into slice orders.

    Fresh entries are cut into ENTRY_SLICES tranches so one bad minute
    cannot set the whole entry price.  Adjustments go in one order and
    only outside the rebalance band, keeping trade count (and spread
    paid) low.  A sign flip closes the old side first, then slices in.
    """
    orders: list[dict] = []
    for pair in PAIRS:
        if pair not in prices:
            continue
        target_usd = targets.get(pair, 0.0) * equity
        held_usd = current_notional.get(pair, 0.0)
        delta = target_usd - held_usd
        if abs(delta) < 25.0:  # dust: not worth a fill or the spread
            continue
        building = target_usd != 0.0 and abs(held_usd) < 0.5 * abs(target_usd)
        if not building and abs(delta) < REBALANCE_BAND * max(abs(target_usd), 1.0):
            continue
        if held_usd * target_usd < 0:
            orders.append(_order(pair, -held_usd, prices[pair]))
            delta = target_usd
        slices = ENTRY_SLICES if building else 1
        for _ in range(slices):
            orders.append(_order(pair, delta / slices, prices[pair]))
    return orders


def _order(pair: str, notional_usd: float, price: float) -> dict:
    qty = abs(notional_usd) / unit_value_usd(pair, price)
    return {
        "symbol": pair,
        "asset_class": "fx",
        "side": "buy" if notional_usd > 0 else "sell",
        "qty": f"{qty:.2f}",
        "type": "market",
        "time_in_force": "gtc",
        "_notional_usd": round(notional_usd, 2),
    }


def adverse_move(closes: list[float], held_sign: float) -> bool:
    """True when the last 24h moved ADVERSE_24H against a position."""
    closes = [c for c in closes if c > 0]
    if held_sign == 0 or len(closes) < 25:
        return False
    move = closes[-1] / closes[-25] - 1.0
    return move * held_sign < -ADVERSE_24H
