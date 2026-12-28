"""Offline checks: python3 test_strategy.py (no network, no key)."""

import math

import strategy


def series(start: float, hourly: float, n: int = 240) -> list[float]:
    return [start * (1 + hourly) ** i * (1 + 0.0002 * math.sin(i / 5))
            for i in range(n)]


def main() -> None:
    up = strategy.signal_for("EUR-USD.KRAKEN", series(1.07, 0.0002))
    down = strategy.signal_for("USD-CHF.KRAKEN", series(0.86, -0.0002))
    flat = strategy.signal_for("GBP-USD.KRAKEN", series(1.27, 0.0))
    assert up.score > 0.3, up
    assert down.score < -0.3, down
    assert abs(flat.score) < strategy.DEAD_ZONE, flat

    weights = strategy.target_weights([up, down, flat])
    assert weights["EUR-USD.KRAKEN"] > 0
    assert weights["USD-CHF.KRAKEN"] < 0
    assert weights["GBP-USD.KRAKEN"] == 0.0
    assert sum(abs(w) for w in weights.values()) <= strategy.GROSS_CAP + 1e-9
    assert all(abs(w) <= strategy.PER_PAIR_CAP + 1e-9 for w in weights.values())

    prices = {s.pair: s.price for s in (up, down, flat)}
    orders = strategy.plan_orders(weights, {}, 100_000.0, prices)
    eur = [o for o in orders if o["symbol"] == "EUR-USD.KRAKEN"]
    chf = [o for o in orders if o["symbol"] == "USD-CHF.KRAKEN"]
    assert len(eur) == strategy.ENTRY_SLICES, eur  # fresh entry is sliced
    assert len(chf) == strategy.ENTRY_SLICES, chf
    assert all(o["side"] == "buy" for o in eur)
    assert all(o["side"] == "sell" for o in chf)
    assert all(o["asset_class"] == "fx" for o in orders)

    # Inside the rebalance band: no churn.
    held = {p: weights[p] * 100_000.0 * 0.95 for p in weights}
    assert strategy.plan_orders(weights, held, 100_000.0, prices) == []

    # Unit values: quote-USD pairs price the base, USD-base is $1.
    assert strategy.unit_value_usd("EUR-USD.KRAKEN", 1.07) == 1.07
    assert strategy.unit_value_usd("USD-CAD.KRAKEN", 1.44) == 1.0

    # Adverse 24h guard.
    crash = series(1.07, 0.0, 30)
    crash[-1] = crash[-25] * 0.99
    assert strategy.adverse_move(crash, 1.0)
    assert not strategy.adverse_move(crash, -1.0)

    print("all strategy checks passed")


if __name__ == "__main__":
    main()
