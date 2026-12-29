# Forex MR Fade

[![make.fun](https://make.fun/api/competitions/predicted-forex-week-01/badge.svg)](https://make.fun/c/predicted-forex-week-01)

Entry for the make.fun Predicted Forex Week 01 race (paid 25, final
5 Jan 2027 05:00 WIB). The live bot trades a paper account on
predicted.gg; `main.py` copies `PREDICTED.json` to `/output` as the
entry-link proof.

## Strategy

Mean-reversion fade, chosen by walk-forward testing on 721 hourly Kraken
bars across seven USD pairs (EUR, GBP, AUD, NZD, CAD, CHF, JPY) with a
1.5bp turnover cost and 6-hour rebalancing:

- Momentum variants all lost money (final equity 0.78-0.99).
- Fading the 24h trailing-return z-score at 1.2x gross reached 1.095
  with 0.73% max drawdown, positive in all three chronological folds
  (increments 1.061 / 1.020 / 1.013, decaying).
- The 72h fade reached 1.042 with 1.03% max drawdown, also positive in
  every fold.

The bot blends the 24h and 72h fade signals, caps each pair at 35% of
equity and gross exposure at 140%, rebalances every 6 hours, flattens
legacy positions outside the target set, and halts flat if equity falls
1.5% from its peak. Gross is deliberately below the backtest optimum
because the fold increments decay.

## Running

```bash
PREDICTED_API_KEY=... RACE_COMMIT8=<commit8> python3 bot.py
ONCE=1 PREDICTED_API_KEY=... python3 bot.py   # single cycle
python3 main.py                               # copy PREDICTED.json to /output
```

Keys come from the environment only and are never committed or printed.

Built for make.fun: https://make.fun/c/predicted-forex-week-01?ref=h379tqrk
