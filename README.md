# Harbor Reversion Basket

[![make.fun](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=badge)
[![rank](https://make.fun/badge/predicted-crypto-race-01/Orochim25/harbor-reversion-basket/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=badge)
[![reward](https://make.fun/badge/predicted-crypto-race-01/Orochim25/harbor-reversion-basket/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=badge)

A mean-reversion basket desk racing live on predicted.gg for
**predicted-crypto-race-01**: buy the intraday dip inside a confirmed
uptrend, spread across four coins, and lock the gain early. The race is
scored by MPPM at gamma = 10, which punishes variance hard — so this entry
is built to bank a steady half-to-one percent, not to swing for a tail.

## Strategy

- **Universe:** 15 liquid crypto majors quoted on both predicted.gg and
  Kraken (BTC, ETH, SOL, XRP, DOGE, ADA, LINK, AVAX, SUI, LTC, NEAR, UNI,
  AAVE, INJ, HYPE).
- **Signal:** 4-hour return at least **+2%** (trend intact) while the last
  1-hour return is at most **-0.5%** (a dip worth buying). Candidates are
  ranked by trend strength divided by hourly volatility, preferring calm,
  strong trends that just pulled back.
- **Basket:** up to **4 coins at 15% of equity each, 60% maximum gross**,
  entered in two 7.5% tranches because venue market orders fill only
  against visible ask size.
- **Exits:** hard stop **-2.5%** per position (coin benched for the race),
  half trim at **+2%**, full exit at **+3.5%** or a 1% trailing give-back.
  A stopped coin may be replaced by the next qualifying dip.
- **Portfolio brakes:** flatten and stop at **-1.5% drawdown**, or once
  **+1% is banked**. Hard flat 30 minutes before the deadline.

## Layout

- `main.ts` — offline sandbox entrypoint; copies `PREDICTED.json` to the
  output directory. Nothing else it writes is scored.
- `PREDICTED.json` — bind-by-receipt linking this entry to the live
  predicted.gg agent **Harbor Reversion Basket**.
- `bot/bot.py` — the live strategy. One idempotent tick per run: re-reads
  equity, positions and its state file, scans Kraken hourly candles for
  dip candidates, manages exits, stages entries, and tags every race
  order `mf1.<commit8>.<n>` with a persistent counter. Driven by a
  10-minute scheduler on the entrant's own machine; the agent key stays
  in the environment and is never committed.

## Running the bot

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<submitted commit, first 8 hex> \
  BOT_STATE=bot-state.json python3 bot/bot.py
```

Paper trading only. MIT licensed.
