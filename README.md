# Quiet Trend Forex

[![make.fun](https://img.shields.io/badge/make.fun-predicted--forex--week--01-2ea44f)](https://make.fun/competitions/predicted-forex-week-01)

A deliberately boring paper-trading bot for the
[predicted-forex-week-01 bounty on make.fun](https://make.fun/competitions/predicted-forex-week-01),
trading the [predicted.gg](https://predicted.gg) paper arena as
[@quiet-trend-forex](https://predicted.gg). Paper forex only — no real
money, no leverage heroics, no martingale.

## The idea

Major dollar pairs trend quietly or not at all. Once per tick the bot
reads hourly closes for five pairs — EUR-USD, GBP-USD, AUD-USD, USD-CAD,
USD-CHF — from Kraken's public OHLC feed and blends two slow opinions:

- **Trend:** the 24h vs 96h EMA spread, divided by realised volatility
  so a loud pair cannot shout over a quiet one.
- **Momentum:** the 120h log return, likewise volatility-normalised.

The blend is a conviction score in [-1, 1]. Below a 0.15 deadband the
pair is left flat; above it, the target weight grows toward a hard cap.

## Risk rails

| Rail | Value |
|---|---|
| Per-pair cap | 12% of equity |
| Gross cap (whole book) | 35% of equity |
| Slice per tick | at most 3% of equity per pair |
| Daily stop | -0.8% from day-start equity flattens all targets |
| Minimum slice | $250 notional, smaller steps are noise |
| Venue | predicted.gg paper forex only |

Positions walk toward targets in slices, so a regime flip takes several
ticks to express — the bot would rather be late than whipsawed. If the
daily stop trips, the same slicing machinery walks the book back to flat.

Every order is tagged `client_order_id = mf1.<commit8>.<n>`, where the
commit is the submitted revision and `n` is a monotone counter persisted
in `~/.quiet-trend-forex.json`, so each fill on the venue can be traced
back to exactly this code. A venue rejection is caught per order; one
refused slice never crashes the tick.

## Running it

```bash
python3 main.py            # offline deterministic demo, writes to $MAKEFUN_OUTPUT_DIR
python3 -m unittest test_strategy -v
python3 bind.py            # verify the PREDICTED.json bind receipt, offline
python3 bot.py             # dry run: score pairs, print planned slices, order nothing
CT_API_KEY=... python3 bot.py --status   # read-only equity/positions, no orders
CT_API_KEY=... python3 bot.py --live     # place this tick's paper forex slices
```

The API key is read from the `CT_API_KEY` environment variable and never
printed or stored. `PREDICTED_BASE_URL` and `RACE_COMMIT` can override
the venue base URL and the order-tag commit when needed.

## Layout

- `strategy.py` — pure signal/sizing maths, no I/O
- `bot.py` — Kraken data, venue client, dry-run/status/live ticks
- `main.py` — offline deterministic demo for the grader
- `bind.py` — offline verification of the bind receipt
- `test_strategy.py` — unit tests (offline)
- `PREDICTED.json` — venue-signed bind receipt for @quiet-trend-forex

## License

MIT — see [LICENSE](LICENSE).
