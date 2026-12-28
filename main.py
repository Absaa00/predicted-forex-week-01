#!/usr/bin/env python3
"""Offline, deterministic demonstration of the Quiet Trend Forex maths.

The grader runs this file with no network and a read-only repo, so it
invents its own market: five synthetic hourly series with different
drifts and wobbles, generated from fixed formulas (no randomness, no
clock).  The strategy scores them, plans one tick of slices against a
flat $100,000 paper book, and writes a JSON summary plus a short text
report into $MAKEFUN_OUTPUT_DIR (falling back to a temp directory when
the variable is unset).  Same input, same output, every run.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path

import strategy

HOURS = 240
EQUITY = 100_000.0

# symbol -> (starting price, hourly drift, wobble amplitude, wobble period)
SCENES = {
    "EUR-USD": (1.0850, 0.00006, 0.0056, 37.0),    # gentle uptrend
    "GBP-USD": (1.2710, -0.00005, 0.0066, 41.0),   # gentle downtrend
    "AUD-USD": (0.6590, 0.000005, 0.0042, 29.0),   # going nowhere
    "USD-CAD": (1.3580, 0.000045, 0.0049, 43.0),   # dollar bid
    "USD-CHF": (0.8840, -0.000035, 0.0039, 31.0),  # dollar offered
}


def synthetic_closes() -> dict[str, list[float]]:
    """Fixed-formula hourly closes; two sine wobbles over a steady drift."""
    closes: dict[str, list[float]] = {}
    for symbol, (start, drift, amp, period) in SCENES.items():
        series = []
        for hour in range(HOURS):
            wobble = amp * math.sin(2 * math.pi * hour / period)
            ripple = 0.4 * amp * math.sin(2 * math.pi * hour / 11.0 + 1.3)
            series.append(start * math.exp(drift * hour + wobble + ripple))
        closes[symbol] = series
    return closes


def build_report() -> dict:
    readings = strategy.read_book(synthetic_closes())
    slices = strategy.plan_slices(readings, {}, EQUITY, EQUITY)
    return {
        "strategy": "quiet-trend-forex",
        "mode": "offline-deterministic-demo",
        "equity_usd": EQUITY,
        "caps": {"pair": strategy.PAIR_CAP, "gross": strategy.GROSS_CAP,
                 "slice": strategy.SLICE, "daily_stop": strategy.DAILY_STOP},
        "readings": [
            {"symbol": r.symbol, "price": round(r.price, 6),
             "score": round(r.score, 4), "target_weight": round(r.target, 4)}
            for r in readings
        ],
        "planned_slices": [
            {"symbol": s.symbol, "side": s.side,
             "notional_usd": round(abs(s.notional_usd), 2),
             "delta_weight": round(s.delta_weight, 4)}
            for s in slices
        ],
        "gross_target": round(sum(abs(r.target) for r in readings), 4),
    }


def render_text(report: dict) -> str:
    lines = [
        "Quiet Trend Forex — offline demo",
        f"paper equity ${report['equity_usd']:,.0f}, caps: "
        f"{report['caps']['pair']:.0%}/pair, {report['caps']['gross']:.0%} gross, "
        f"{report['caps']['slice']:.0%} slices, {report['caps']['daily_stop']:.1%} daily stop",
        "",
    ]
    for r in report["readings"]:
        lines.append(f"{r['symbol']} px {r['price']:.5f} "
                     f"score {r['score']:+.3f} target {r['target_weight']:+.2%}")
    lines.append("")
    if report["planned_slices"]:
        for s in report["planned_slices"]:
            lines.append(f"slice {s['side']} {s['symbol']} ${s['notional_usd']:,.0f}")
    else:
        lines.append("no slices — every pair inside its deadband")
    return "\n".join(lines) + "\n"


def main() -> int:
    report = build_report()
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR")
                   or tempfile.mkdtemp(prefix="quiet-trend-forex-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    text = render_text(report)
    (out_dir / "report.txt").write_text(text)
    print(text, end="")
    print(f"wrote {out_dir / 'summary.json'} and {out_dir / 'report.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
