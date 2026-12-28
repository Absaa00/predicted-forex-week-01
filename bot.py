#!/usr/bin/env python3
"""Quiet Trend Forex — one paper-trading tick at a time.

Modes
-----
(default)   Dry run.  Fetch hourly Kraken closes, score the five major
            dollar pairs, print the slices that *would* be sent.
            Nothing is ordered and the order counter does not move.
--status    Read-only.  Print paper equity, open forex positions, the
            persisted order counter and the commit tag.  No orders.
--live      Place this tick's slices on the predicted.gg paper venue.
            Paper forex only — there is no real-money path in this file.

The venue key comes from the CT_API_KEY environment variable and is
never printed.  Orders carry ``client_order_id = mf1.<commit8>.<n>``
where the commit is $RACE_COMMIT or this repo's HEAD and ``n`` is a
counter persisted in ~/.quiet-trend-forex.json, so tags stay unique
and monotone across ticks, restarts and rewrites.

A venue rejection (HTTP error, timeout, a refused order body) is
caught per order: the tick reports it and carries on with the next
slice instead of crashing halfway through the book.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import strategy

STATE_PATH = Path.home() / ".quiet-trend-forex.json"
KRAKEN_OHLC = "https://api.kraken.com/0/public/OHLC"
DEFAULT_BASE = "https://api.predicted.gg"  # venue API host; the bare domain serves the web app, not JSON
ASSUMED_EQUITY = 100_000.0  # paper starting balance, dry-run fallback only


def venue_symbol(symbol: str) -> str:
    """Strategy names pairs EUR-USD; the venue lists EUR-USD.KRAKEN."""
    return symbol if symbol.endswith(".KRAKEN") else symbol + ".KRAKEN"


def plain_symbol(symbol: str) -> str:
    """Inverse of venue_symbol, for matching position rows back."""
    return symbol[:-len(".KRAKEN")] if symbol.endswith(".KRAKEN") else symbol


def usd_per_unit(symbol: str, price: float) -> float:
    """Dollar value of one base-currency unit at the quoted price.

    EUR-USD at 1.07: one euro is $1.07.  USD-CAD at 1.44: the base is
    the dollar itself, so one unit is $1 however the pair is quoted.
    """
    base, _, quote = plain_symbol(symbol).partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(f"{symbol}: no USD leg to size against")


# ---------------------------------------------------------------- state

def load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        data = {}
    return {
        "counter": int(data.get("counter", 0)),
        "day": data.get("day"),
        "day_start_equity": float(data.get("day_start_equity", 0.0)),
    }


def save_state(state: dict) -> None:
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(STATE_PATH)


def race_commit() -> str:
    env = (os.environ.get("RACE_COMMIT8") or os.environ.get("RACE_COMMIT") or "").strip()
    if env:
        return env[:8]
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True, text=True, timeout=10, check=True,
        )
        return out.stdout.strip()[:8]
    except (OSError, subprocess.SubprocessError):
        return "unknown0"


# ------------------------------------------------------------ venue API

class Venue:
    """Minimal predicted.gg paper client; forex orders only."""

    def __init__(self, api_key: str) -> None:
        self.base = os.environ.get("PREDICTED_BASE_URL", DEFAULT_BASE).rstrip("/")
        self.key = api_key

    def _call(self, method: str, path: str, payload: dict | None = None):
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            self.base + path,
            data=body,
            method=method,
            headers={
                "Authorization": f"Bearer {self.key}",
                "X-API-Key": self.key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "quiet-trend-forex/2",
            },
        )
        # Reads retry on truncated transports; orders do not, because a
        # half-read reply may still mean the venue took the slice.
        attempts = 4 if method == "GET" else 1
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip() else {}
            except urllib.error.HTTPError:
                raise
            except Exception:
                if attempt == attempts - 1:
                    raise
                time.sleep(2 * (attempt + 1))

    def account(self):
        return self._call("GET", "/v1/account")

    def positions(self):
        return self._call("GET", "/v1/positions")

    def place_forex(self, symbol: str, side: str, qty: float, tag: str):
        return self._call("POST", "/v1/orders", {
            "symbol": venue_symbol(symbol),
            "side": side,
            "qty": f"{qty:.4f}",
            "type": "market",
            "asset_class": "fx",
            "time_in_force": "gtc",
            "client_order_id": tag,
        })


def _dig_number(obj, names: tuple[str, ...]) -> float | None:
    """First numeric value among ``names``, searching one level deep."""
    if isinstance(obj, dict):
        for name in names:
            value = obj.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
            if isinstance(value, str):
                try:
                    return float(value)
                except ValueError:
                    pass
        for value in obj.values():
            found = _dig_number(value, names)
            if found is not None:
                return found
    return None


def equity_of(account) -> float | None:
    return _dig_number(account, ("equity", "portfolio_value", "net_liquidation",
                                 "account_value", "balance", "cash"))


def position_rows(payload) -> list[dict]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("positions", "items", "data", "results"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return []


def current_weights(payload, equity: float,
                    prices: dict[str, float]) -> dict[str, float]:
    """Signed weight per pair from the venue's position rows."""
    weights: dict[str, float] = {}
    if equity <= 0:
        return weights
    for row in position_rows(payload):
        symbol = plain_symbol(str(row.get("symbol", "")).upper())
        if symbol not in strategy.PAIRS:
            continue
        qty = _dig_number(row, ("qty", "quantity", "units", "shares")) or 0.0
        side = str(row.get("side", "")).lower()
        if side in ("short", "sell") and qty > 0:
            qty = -qty
        value = _dig_number(row, ("market_value", "current_value",
                                  "notional", "value"))
        if value is not None:
            signed = abs(value) if qty >= 0 else -abs(value)
        else:
            price = _dig_number(row, ("current_price", "price", "mark",
                                      "avg_entry_price")) or prices.get(symbol, 0.0)
            signed = qty * usd_per_unit(symbol, price)
        weights[symbol] = weights.get(symbol, 0.0) + signed / equity
    return weights


# ------------------------------------------------------------- market data

def kraken_closes(kraken_pair: str) -> list[float]:
    """Hourly closes from Kraken's public OHLC, last partial candle dropped."""
    query = urllib.parse.urlencode({"pair": kraken_pair, "interval": 60})
    req = urllib.request.Request(
        f"{KRAKEN_OHLC}?{query}",
        headers={"User-Agent": "quiet-trend-forex/2", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8", "replace"))
    if payload.get("error"):
        raise RuntimeError(f"Kraken error for {kraken_pair}: {payload['error']}")
    result = payload.get("result") or {}
    candles = next((v for k, v in result.items() if k != "last"), [])
    closes = [float(c[4]) for c in candles]
    return closes[:-1] if len(closes) > 1 else closes


def fetch_closes() -> dict[str, list[float]]:
    closes: dict[str, list[float]] = {}
    for symbol, kraken_pair in strategy.PAIRS.items():
        try:
            closes[symbol] = kraken_closes(kraken_pair)
        except Exception as exc:  # one dead feed must not kill the tick
            print(f"warn: no Kraken data for {symbol}: {exc}", file=sys.stderr)
    return closes


# ------------------------------------------------------------------ ticks

def describe(readings, slices, equity: float, stopped: bool) -> None:
    print(f"equity ${equity:,.2f}" + ("  DAILY STOP — targets zero" if stopped else ""))
    for r in readings:
        print(f"  {r.symbol} px {r.price:.5f} score {r.score:+.3f} "
              f"target {r.target:+.2%}")
    if not slices:
        print("  no slices this tick")
    for s in slices:
        print(f"  slice {s.side} {s.symbol} ${abs(s.notional_usd):,.0f} "
              f"({s.delta_weight:+.2%} of equity)")


def tick(live: bool) -> int:
    state = load_state()
    key = os.environ.get("CT_API_KEY", "").strip()
    venue = Venue(key) if key else None
    if live and venue is None:
        print("error: --live needs CT_API_KEY in the environment", file=sys.stderr)
        return 2

    equity = ASSUMED_EQUITY
    positions_payload = []
    if venue is not None:
        try:
            found = equity_of(venue.account())
            if found:
                equity = found
            positions_payload = venue.positions()
        except Exception as exc:
            if live:
                print(f"error: venue read failed, not trading blind: {exc}",
                      file=sys.stderr)
                return 1
            print(f"warn: venue read failed ({exc}); dry run on assumed equity",
                  file=sys.stderr)

    today = datetime.now(timezone.utc).date().isoformat()
    if state["day"] != today or state["day_start_equity"] <= 0:
        state["day"] = today
        state["day_start_equity"] = equity
        if live:
            save_state(state)

    closes = fetch_closes()
    readings = strategy.read_book(closes)
    prices = {r.symbol: r.price for r in readings}
    weights = current_weights(positions_payload, equity, prices)
    stopped = strategy.daily_stop_hit(equity, state["day_start_equity"])
    slices = strategy.plan_slices(readings, weights, equity,
                                  state["day_start_equity"])
    describe(readings, slices, equity, stopped)

    if not live:
        print("dry run — no orders sent, counter unchanged at "
              f"{state['counter']}")
        return 0

    commit = race_commit()
    placed = rejected = 0
    for s in slices:
        price = prices[s.symbol]
        qty = abs(s.notional_usd) / usd_per_unit(s.symbol, price)
        state["counter"] += 1
        tag = strategy.client_order_id(commit, state["counter"])
        save_state(state)  # burn the number before sending; never reuse a tag
        try:
            reply = venue.place_forex(s.symbol, s.side, qty, tag)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            print(f"rejected {tag} {s.side} {s.symbol}: HTTP {exc.code} {detail}")
            rejected += 1
            continue
        except Exception as exc:  # timeouts, DNS, malformed replies
            print(f"rejected {tag} {s.side} {s.symbol}: {exc}")
            rejected += 1
            continue
        status = ""
        if isinstance(reply, dict):
            order = reply.get("order") if isinstance(reply.get("order"), dict) else reply
            status = str(order.get("status", "")) if isinstance(order, dict) else ""
            if reply.get("error") or status.lower() in ("rejected", "failed"):
                print(f"rejected {tag} {s.side} {s.symbol}: {reply}")
                rejected += 1
                continue
        print(f"placed {tag} {s.side} {s.symbol} qty {qty:.4f}"
              + (f" status {status}" if status else ""))
        placed += 1
    print(f"tick done: {placed} placed, {rejected} rejected, "
          f"counter now {state['counter']}")
    return 0


def status() -> int:
    state = load_state()
    print(f"counter {state['counter']}  day {state['day']}  "
          f"day-start equity ${state['day_start_equity']:,.2f}  "
          f"tag commit {race_commit()}")
    key = os.environ.get("CT_API_KEY", "").strip()
    if not key:
        print("CT_API_KEY not set — venue status unavailable, no orders sent")
        return 0
    venue = Venue(key)
    try:
        account = venue.account()
        rows = position_rows(venue.positions())
    except Exception as exc:
        print(f"venue read failed: {exc}")
        return 1
    equity = equity_of(account)
    print(f"paper equity ${equity:,.2f}" if equity else f"account: {account}")
    fx = [r for r in rows if plain_symbol(str(r.get("symbol", "")).upper()) in strategy.PAIRS]
    if not fx:
        print("no open forex positions")
    for row in fx:
        print(f"  {row.get('symbol')} qty {row.get('qty', row.get('quantity'))} "
              f"value {row.get('market_value', row.get('current_value', '?'))}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--live", action="store_true",
                       help="place paper forex slices on predicted.gg")
    group.add_argument("--status", action="store_true",
                       help="read-only account/position report, no orders")
    args = parser.parse_args(argv)
    if args.status:
        return status()
    return tick(live=args.live)


if __name__ == "__main__":
    raise SystemExit(main())
