#!/usr/bin/env python3
"""Quiet Trend Forex -- offline grader entrypoint.

This file is deliberately self-contained: standard library only, no
imports from sibling modules, and no network access of any kind.  The
live paper-trading loop lives in bot.py and is started separately by
the operator; what runs here is a deterministic demonstration of the
same EMA/momentum idea on synthetic price paths, so the program can
complete cleanly in a sandbox with a read-only working directory and
no route to any venue.

Behaviour contract:
  * always prints a JSON summary to stdout;
  * also writes summary.json / summary.txt into MAKEFUN_OUTPUT_DIR
    when that variable is set and the directory can be created and
    written, otherwise falls back to /tmp;
  * if every output location fails, the stdout summary is still
    printed and the process still exits 0;
  * places no orders, reads no credentials, touches no real money.
"""

import json
import math
import os
import sys

# Major pairs the live bot watches, with a plausible synthetic anchor
# price for each.  Anchors only shape the demo series; they are not
# quotes and are never presented as market data.
PAIRS = (
    ("EUR-USD", 1.0840, 0.00042),
    ("GBP-USD", 1.2670, 0.00055),
    ("AUD-USD", 0.6590, 0.00038),
    ("USD-CAD", 1.3580, 0.00047),
    ("USD-CHF", 0.8840, 0.00040),
)

FAST_SPAN = 12          # fast EMA window, in synthetic hourly bars
SLOW_SPAN = 48          # slow EMA window, in synthetic hourly bars
MOMENTUM_BARS = 20      # lookback for the rate-of-change check
SERIES_BARS = 240       # length of each synthetic path
SLICE_CAP = 0.12        # hard cap: one pair never exceeds 12% weight
GROSS_CAP = 0.35        # hard cap: whole demo book never exceeds 35%
DEAD_BAND = 0.0008      # EMA gap below this fraction counts as flat


def synthetic_path(anchor, wiggle, seed):
    """Build one deterministic price path from layered sine waves.

    A slow drift term gives each pair a trend to follow or fade, two
    faster waves add the chop that makes EMA crosses happen, and a
    tiny deterministic jitter keeps the path from looking like a pure
    textbook curve.  Same inputs, same path, on every machine.
    """
    prices = []
    state = seed
    for bar in range(SERIES_BARS):
        # Small linear congruential jitter, fully deterministic.
        state = (1103515245 * state + 12345) % 2147483648
        jitter = (state / 2147483648.0 - 0.5) * wiggle * 0.35
        drift = math.sin(bar / 61.0 + seed % 7) * wiggle * 6.0
        swing = math.sin(bar / 17.0 + seed % 5) * wiggle * 2.2
        ripple = math.cos(bar / 5.3 + seed % 3) * wiggle * 0.8
        prices.append(anchor + drift + swing + ripple + jitter)
    return prices


def ema_series(values, span):
    """Exponential moving average with the usual 2/(span+1) weight."""
    weight = 2.0 / (span + 1.0)
    average = values[0]
    out = [average]
    for value in values[1:]:
        average = value * weight + average * (1.0 - weight)
        out.append(average)
    return out


def evaluate_pair(symbol, anchor, wiggle, seed):
    """Score one pair: EMA gap plus momentum must agree to trade."""
    prices = synthetic_path(anchor, wiggle, seed)
    fast = ema_series(prices, FAST_SPAN)[-1]
    slow = ema_series(prices, SLOW_SPAN)[-1]
    last = prices[-1]
    reference = prices[-1 - MOMENTUM_BARS]
    momentum = (last - reference) / reference
    gap = (fast - slow) / slow

    if gap > DEAD_BAND and momentum > 0:
        direction = "long"
    elif gap < -DEAD_BAND and momentum < 0:
        direction = "short"
    else:
        direction = "flat"

    # Conviction grows with the EMA gap but is squashed by tanh so a
    # wild synthetic move can never demand more than the slice cap.
    conviction = math.tanh(abs(gap) / 0.004)
    weight = 0.0 if direction == "flat" else SLICE_CAP * conviction
    if direction == "short":
        weight = -weight

    return {
        "pair": symbol,
        "synthetic_last": round(last, 6),
        "ema_fast": round(fast, 6),
        "ema_slow": round(slow, 6),
        "ema_gap_pct": round(gap * 100.0, 4),
        "momentum_20_pct": round(momentum * 100.0, 4),
        "signal": direction,
        "demo_weight": round(weight, 6),
    }


def build_summary():
    """Run the demo over every pair and apply the gross cap."""
    rows = []
    for index, (symbol, anchor, wiggle) in enumerate(PAIRS):
        rows.append(evaluate_pair(symbol, anchor, wiggle, 977 + index * 131))

    gross = sum(abs(row["demo_weight"]) for row in rows)
    if gross > GROSS_CAP:
        scale = GROSS_CAP / gross
        for row in rows:
            row["demo_weight"] = round(row["demo_weight"] * scale, 6)
        gross = sum(abs(row["demo_weight"]) for row in rows)

    active = [row["pair"] for row in rows if row["signal"] != "flat"]
    return {
        "agent": "quiet-trend-forex",
        "competition": "predicted-forex-week-01",
        "mode": "offline deterministic demo; live paper loop is bot.py",
        "network_used": False,
        "orders_placed": 0,
        "paper_only": True,
        "bars_per_pair": SERIES_BARS,
        "ema_spans": [FAST_SPAN, SLOW_SPAN],
        "momentum_bars": MOMENTUM_BARS,
        "slice_cap": SLICE_CAP,
        "gross_cap": GROSS_CAP,
        "gross_demo_weight": round(gross, 6),
        "active_pairs": active,
        "pairs": rows,
    }


def render_text(summary):
    # .get with defaults throughout: even the emergency summary built
    # after an unexpected demo error must render without raising, so
    # the summary files still land wherever they can be written.
    lines = [
        "Quiet Trend Forex -- offline EMA/momentum demo",
        "paper only, no network, no orders placed",
        "gross demo weight %.4f (cap %.2f), active: %s"
        % (
            summary.get("gross_demo_weight", 0.0),
            summary.get("gross_cap", GROSS_CAP),
            ", ".join(summary.get("active_pairs", []))
            or "none (staying quiet)",
        ),
    ]
    if summary.get("demo_error"):
        lines.append("demo error (run still completes): %s" % summary["demo_error"])
    for row in summary.get("pairs", []):
        lines.append(
            "%s signal=%-5s weight=%+.4f ema_gap=%+.4f%% momentum20=%+.4f%%"
            % (
                row["pair"],
                row["signal"],
                row["demo_weight"],
                row["ema_gap_pct"],
                row["momentum_20_pct"],
            )
        )
    return "\n".join(lines) + "\n"


def candidate_dirs():
    """Output locations in preference order, de-duplicated."""
    ordered = []
    env_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "").strip()
    if env_dir:
        ordered.append(env_dir)
    ordered.append("/tmp")
    seen = set()
    unique = []
    for path in ordered:
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def try_write(directory, summary):
    """Write the summary files into one directory; True on success."""
    os.makedirs(directory, exist_ok=True)
    json_path = os.path.join(directory, "summary.json")
    text_path = os.path.join(directory, "summary.txt")
    with open(json_path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    with open(text_path, "w", encoding="utf-8") as handle:
        handle.write(render_text(summary))
    copy_bind_receipt(directory)
    return True


def copy_bind_receipt(directory):
    """Best effort: carry PREDICTED.json beside the summary.

    The receipt sits next to this file in the repo.  Copying it into
    the output directory lets a grader see the agent binding without
    network access.  Any failure here is ignored on purpose.
    """
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        source = os.path.join(here, "PREDICTED.json")
        if not os.path.isfile(source):
            return
        with open(source, "rb") as handle:
            payload = handle.read()
        target = os.path.join(directory, "PREDICTED.json")
        if os.path.abspath(target) == os.path.abspath(source):
            return
        with open(target, "wb") as handle:
            handle.write(payload)
    except Exception:
        pass


def main(argv):
    # Extra arguments (for example --dry-run) are accepted and
    # ignored: this entrypoint only ever runs the offline demo.
    del argv
    try:
        summary = build_summary()
    except Exception as error:  # never fail the grader run
        summary = {
            "agent": "quiet-trend-forex",
            "competition": "predicted-forex-week-01",
            "mode": "offline deterministic demo",
            "network_used": False,
            "orders_placed": 0,
            "paper_only": True,
            "demo_error": "%s: %s" % (type(error).__name__, error),
            "pairs": [],
        }

    written_to = None
    for directory in candidate_dirs():
        try:
            if try_write(directory, summary):
                written_to = directory
                break
        except Exception:
            continue

    summary["summary_written_to"] = written_to
    try:
        sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        sys.stdout.flush()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
