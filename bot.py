"""Live paper-trading bot for predicted.gg forex majors.

Runs on the entrant's own machine (never in the grader sandbox).
Paper only: predicted.gg moves no real money, and this bot holds no
wallet and signs nothing.

Prices come from Kraken's public hourly OHLC (the venue serves no
quotes); the pair list is intersected with the venue's own fx
instrument list each tick, so a delisted pair is simply skipped.

Environment (never committed):
  CT_API_KEY     agent API key from registration (shown once)
  RACE_COMMIT8   first 8 hex chars of the submitted commit; every race
                 order is tagged client_order_id=mf1.<commit8>.<n>
  BOT_STATE      state file path (default ~/.quiet-trend-forex.json),
                 kept outside the repo: order counter + day anchor

Usage:
  python3 bot.py --dry-run   # fetch candles, print plan, send nothing
  python3 bot.py --live      # one decision tick: plan + place orders
  python3 bot.py --status    # account, positions, window gates

Run --live a few times per forex trading day (the day ends 17:00 New
York).  The strategy is in strategy.py; this file is venue plumbing.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import strategy

VENUE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KRAKEN = "https://api.kraken.com/0/public/OHLC"
UA = "quiet-trend-forex/1.0"
# Race window (UTC) for the window-gates read in --status.
WINDOW_FROM = "2026-12-27T18:38:00Z"
WINDOW_TO = "2027-01-04T22:00:00Z"
HANDLE = "quiet-trend-forex"


def http_json(url: str, payload: dict | None = None, key: str | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    # Connection drops and truncated reads happen; retrying is safe
    # because every order carries an idempotency key (client_order_id)
    # and reads change nothing.
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            if exc.code in (429, 503) and attempt < 4:
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {exc.code} {url}: {body[:300]}") from exc
        except (urllib.error.URLError, ConnectionError, TimeoutError,
                http.client.HTTPException):
            if attempt == 4:
                raise
            time.sleep(3 * (attempt + 1))


def hourly_closes(pair: str) -> list[float]:
    """Hourly closes for a venue pair like EUR-USD.KRAKEN from Kraken."""
    kraken_pair = pair.split(".")[0].replace("-", "")
    doc = http_json(f"{KRAKEN}?pair={kraken_pair}&interval=60")
    if doc.get("error"):
        raise RuntimeError(f"{pair}: Kraken {doc['error']}")
    rows = [v for k, v in (doc.get("result") or {}).items() if k != "last"]
    if not rows:
        raise RuntimeError(f"{pair}: no Kraken candles")
    closes = [float(c[4]) for c in rows[0] if float(c[4]) > 0]
    if len(closes) < 168:
        raise RuntimeError(f"{pair}: only {len(closes)} hourly candles")
    return closes


def listed_pairs(key: str) -> list[str]:
    """Our universe intersected with what the venue takes right now."""
    doc = http_json(f"{VENUE}/v1/instruments?asset_class=fx&limit=100", key=key)
    rows = doc if isinstance(doc, list) else (doc.get("items") or [])
    listed = {str(r.get("symbol")) for r in rows if not r.get("close_only")}
    return [p for p in strategy.PAIRS if p in listed]


def load_state() -> dict:
    path = Path(os.environ.get("BOT_STATE", "~/.quiet-trend-forex.json")).expanduser()
    if path.exists():
        return json.loads(path.read_text())
    return {"counter": 0, "day": "", "day_start_equity": None}


def save_state(state: dict) -> None:
    path = Path(os.environ.get("BOT_STATE", "~/.quiet-trend-forex.json")).expanduser()
    path.write_text(json.dumps(state, indent=2))
    path.chmod(0o600)


def account(key: str) -> tuple[float, dict[str, float]]:
    acct = http_json(f"{VENUE}/v1/account", key=key)
    equity = float(acct.get("equity") or acct.get("cash") or 0)
    positions = http_json(f"{VENUE}/v1/positions", key=key)
    rows = positions if isinstance(positions, list) else (
        positions.get("positions") or positions.get("items") or [])
    held: dict[str, float] = {}
    for row in rows:
        symbol = str(row.get("symbol", ""))
        qty = float(row.get("qty") or row.get("quantity") or 0)
        mark = float(row.get("mark_price") or row.get("avg_price") or 0)
        if symbol in strategy.PAIRS and qty != 0 and mark > 0:
            held[symbol] = qty * strategy.unit_value_usd(symbol, mark)
    return equity, held


def decide(key: str | None) -> tuple[list[dict], dict]:
    pairs = listed_pairs(key) if key else list(strategy.PAIRS)
    closes = {p: hourly_closes(p) for p in pairs}
    signals = [strategy.signal_for(p, closes[p]) for p in pairs]
    prices = {s.pair: s.price for s in signals}
    targets = strategy.target_weights(signals)

    if key:
        equity, held = account(key)
    else:
        equity, held = 100_000.0, {}
    if equity <= 0:
        raise RuntimeError("venue reports non-positive equity; refusing to trade")

    state = load_state()
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if state.get("day") != today:
        state["day"] = today
        state["day_start_equity"] = equity
        save_state(state)
    day_start = state.get("day_start_equity") or equity

    notes = []
    if equity < day_start * (1 - strategy.DAILY_STOP):
        targets = {p: 0.0 for p in pairs}
        notes.append("daily stop hit: flattening everything for today")
    for pair in pairs:
        sign = 1.0 if held.get(pair, 0) > 0 else -1.0 if held.get(pair, 0) < 0 else 0.0
        if sign and strategy.adverse_move(closes[pair], sign):
            targets[pair] = 0.0
            notes.append(f"{pair}: adverse 24h move, flattening")

    orders = strategy.plan_orders(targets, held, equity, prices)
    report = {
        "equity": equity,
        "held_notional": held,
        "signals": {s.pair: {"price": s.price, "score": round(s.score, 3),
                             "vol_1h": round(s.vol_1h, 5)} for s in signals},
        "target_weights": {p: round(w, 4) for p, w in targets.items()},
        "notes": notes,
        "planned_orders": orders,
    }
    return orders, report


def place(key: str, orders: list[dict]) -> list[dict]:
    commit8 = os.environ.get("RACE_COMMIT8", "").strip()
    if len(commit8) != 8:
        raise RuntimeError("RACE_COMMIT8 must be the 8-char submitted commit prefix")
    state = load_state()
    placed = []
    for order in orders:
        state["counter"] = int(state.get("counter", 0)) + 1
        payload = {k: v for k, v in order.items() if not k.startswith("_")}
        payload["client_order_id"] = f"mf1.{commit8}.{state['counter']}"
        save_state(state)  # persist counter before sending: ids never repeat
        try:
            result = http_json(f"{VENUE}/v1/orders", payload, key=key)
        except RuntimeError as exc:
            # A refused order (market closed, volume cap) must not stop
            # the other pairs; it is reported, never retried blind.
            placed.append({"client_order_id": payload["client_order_id"],
                           "symbol": payload["symbol"], "side": payload["side"],
                           "qty": payload["qty"], "status": f"refused: {exc}"})
            continue
        placed.append({"client_order_id": payload["client_order_id"],
                       "symbol": payload["symbol"], "side": payload["side"],
                       "qty": payload["qty"],
                       "order_id": (result.get("order") or {}).get("id"),
                       "status": (result.get("order") or {}).get("status"),
                       "filled_qty": (result.get("order") or {}).get("filled_qty")})
        time.sleep(2)  # slices are spaced, not a burst
    return placed


def main() -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--status", action="store_true")
    args = ap.parse_args()

    key = os.environ.get("CT_API_KEY", "").strip() or None
    if args.status:
        if not key:
            print("CT_API_KEY required for --status", file=sys.stderr)
            return 2
        equity, held = account(key)
        window = http_json(
            f"{VENUE}/v1/agents/{HANDLE}/window"
            f"?from={WINDOW_FROM}&to={WINDOW_TO}&class=fx", key=key)
        gates = window.get("gates") or window
        print(json.dumps({"equity": equity, "held_notional": held,
                          "window": {k: gates.get(k) for k in (
                              "window_fills", "tagged_orders", "orders_accepted",
                              "pre_window_fills", "out_of_class_fills",
                              "liquidations", "end_equity", "complete")}},
                         indent=2, default=str))
        return 0

    orders, report = decide(key if args.live else None)
    print(json.dumps(report, indent=2))
    if args.dry_run:
        print(f"dry-run: {len(orders)} order(s) planned, none sent")
        return 0
    if not key:
        print("CT_API_KEY required for --live", file=sys.stderr)
        return 2
    placed = place(key, orders)
    print(json.dumps({"placed": placed}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
