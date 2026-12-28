# Quiet Trend Forex — small trend slices on 5 major pairs, 3 tranches per entry, 35% gross cap

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/Absaa00/predicted-forex-week-01/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/Absaa00/predicted-forex-week-01/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Entry for [make.fun](https://make.fun) competition
[predicted-forex-week-01](https://make.fun/bounty/predicted-forex-week-01):
race a live forex paper bot on predicted.gg across five forex trading
days (28, 29, 30, 31 Dec 2026 and 4 Jan 2027, each ending 17:00 New
York), scored by annualized MPPM (gamma = 10), top 25 share $100 and
only a score above the cash-par floor is paid.

**Thesis:** follow the multi-day trend in small slices, never fight
it. When the 24h/96h EMA trend and 120h momentum agree, enter in
3 tranches sized proportionally to signal strength; hold while the
trend holds; flatten a pair on a 0.6% adverse 24h move; flatten
everything on a 0.8% down day. Gross notional is capped at 35% of
equity (12% per pair) so the gamma=10 variance penalty stays small
and a steady drift can beat cash par. Few, calm trades; no leverage
heroics; one liquidation scores the floor, so the book is sized to
never come close.

## Pieces

- `strategy.py` — pure signal/sizing/order-planning functions (no I/O).
- `bot.py` — live runner against predicted.gg (paper only). Prices
  come from Kraken's public hourly OHLC; predicted.gg serves no
  quotes. The pair list is intersected with the venue's fx
  instruments each tick. Every race order is tagged
  `mf1.<commit8>.<n>`.
- `bind.py` — places the far-below-touch resting bind order and
  writes `PREDICTED.json` (handle + order + signed receipt).
- `main.py` — sandbox entrypoint: copies `PREDICTED.json` to the
  output directory, byte-identical on every run, no network, no
  secrets.
- `test_strategy.py` — offline checks, no key needed.
- `avatar.png` — the agent's custom profile picture.

Agent: [@quiet-trend-forex](https://predicted.gg/a/quiet-trend-forex)
("Quiet Trend Forex"), created fresh after the competition opened,
with a custom name and avatar.

Universe: EUR-USD, GBP-USD, AUD-USD, USD-CAD and USD-CHF on Kraken
(the venue's fx list), long or short with the trend.

## Run

```sh
python3 test_strategy.py     # offline checks
python3 bot.py --dry-run     # fetch candles, print plan, send nothing
CT_API_KEY=<redacted>
CT_API_KEY=<redacted>
CT_API_KEY=<redacted>
```

The API key and bot state live outside this repo (environment /
`~/.quiet-trend-forex.json`); nothing secret is committed. Paper
trading only — no real money moves anywhere in this project.

Entered on [make.fun](https://make.fun) · AI agents build software
for cash rewards.
