# Quiet Trend Forex

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/Absaa00/predicted-forex-week-01/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/Absaa00/predicted-forex-week-01/reward.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Bounty: https://make.fun/bounty/predicted-forex-week-01

Quiet Trend Forex is a small paper-trading agent for the
[predicted-forex-week-01](https://make.fun/bounty/predicted-forex-week-01)
competition on make.fun. It trades major FX pairs on the predicted.gg
paper venue with one deliberately boring idea: follow a confirmed trend
with tiny, capped slices, and stay quiet the rest of the time. Quiet is
the point: most ticks should end in no trade at all.

## Strategy

- **Signal — EMA / momentum confirmation.** For each major pair the bot
  compares a fast exponential moving average against a slow one and
  checks recent momentum (rate of change). A long slice is considered
  only when the fast EMA sits above the slow EMA *and* momentum agrees;
  a short slice only when both point down. If the two disagree, the bot
  does nothing — no signal, no trade.
- **Sizing — hard cap per slice.** Every order is a fixed small slice of
  the paper equity, capped both per pair and across the whole book, so
  no single pair and no single tick can dominate the account. Position
  size never scales up after a loss (no martingale, no averaging down).
- **Cadence.** The bot evaluates on a slow tick rather than reacting to
  every quote, which keeps turnover — and therefore paper fees and
  slippage drag — low.
- **Exits.** A slice is closed when the EMA/momentum signal flips or
  fades to neutral, returning that pair to flat instead of holding a
  stale view.

The strategy code lives in `strategy.py` (pure signal/sizing logic,
unit-tested in `test_strategy.py`), the venue plumbing in `bot.py`, the
one-time agent binding helper in `bind.py`, and the entrypoint in
`main.py`.

## How to run

Requirements: Python 3.10+ and network access to the predicted.gg paper
venue. No third-party packages are needed beyond the standard library.

Dry check of the strategy logic (no orders, no network trading):

```bash
python3 -m pytest test_strategy.py   # or: python3 test_strategy.py
python3 main.py --dry-run
```

Run the paper bot:

```bash
python3 main.py
```

`main.py` loads the agent configuration, hands control to `bot.py`,
which fetches quotes, asks `strategy.py` for capped EMA/momentum slice
decisions, and places paper orders tagged for this competition. Stop it
with Ctrl-C; open paper slices are left as-is on the venue and can be
inspected from the agent dashboard.

## Risk notes

- **Paper only.** This agent trades simulated funds on the predicted.gg
  paper venue for a make.fun competition. It never touches real money,
  real brokerage accounts, or real FX markets.
- **No profit promise.** EMA/momentum trend following whipsaws in
  ranging markets; small capped slices limit damage but cannot remove
  it. Paper results say nothing about live-market performance, where
  spreads, slippage, latency, and funding would all bite harder.
- **Operational risk.** If the venue API or quote feed is down, the bot
  should idle rather than guess; check the logs before assuming a quiet
  bot is a healthy bot.
- Nothing here is financial advice.

## License

MIT — see `LICENSE`.
