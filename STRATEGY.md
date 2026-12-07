# STRATEGY.md — BTC Ledger bot

## The game in one paragraph

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY against
BTC on 15-minute candles. Every trade pays 0.3% and must be at least 20% of
total holdings; fills happen at the next candle's open. Score =
final BTC x (1 - worst drawdown), computed from exact integers. The entry
needs at least one filled trade or it takes no prize. The final window
(11–14 Dec 2026) is recorded after entries close, so the bot is tuned on the
practice window (1–4 Dec) plus synthetic stress windows — it cannot see the
future, so it is built to survive the regimes it has not seen.

## What the practice data actually looks like

On the practice window all three alts rose against BTC (ETH +9.5%, SOL +7.1%,
RAY +9.9%), but the move was a slow grind with noisy 15-minute candles
(mean |return| 0.21–0.35% per candle, lag-1 autocorrelation slightly
negative: -0.13 to -0.16 for ETH/SOL — the 15-minute scale mean-reverts).
The house momentum baseline (buy 20% on an up candle, sell 100% on a down
candle) churns 440 trades and finishes at **0.621 BTC score** — it is exactly
wrong at this horizon. Buy-and-hold scores ~1.054–1.071, but buy-and-hold
with no exit would give back everything in a downtrend final.

The first genuine burst — a +2% move over 3 hours confirmed across assets —
does not appear until step 231 of 288. So any rule that waits for real
confirmation misses the early grind by design; the trade is protection
against the unseen final, not squeezing the practice window.

## The rule

Per asset, on each line:

1. **Entry — a confirmed burst.** Buy 33% of total holdings when the close
   is more than 2% above the close 12 candles (3 hours) ago, **and** at least
   2 of the 3 assets show the same burst at the same time. Alts move
   together against BTC, so a lone asset's jump is usually noise; the
   2-of-3 requirement is what keeps the bot out of downtrends. One buy per
   asset, no pyramiding.
2. **Hold through the noise.** No exit on single candles, no moving-average
   exit — both were tested and whipsaw (the SMA-96 exit alone dropped the
   practice score from 1.037 to 0.931 with 45 trades).
3. **Exit — trailing stop only.** Sell 100% when the close falls 5% below
   the highest close since entry. This is crash insurance: it never fired on
   any test window (the practice window's worst asset drawdown was 4.7%),
   but it caps the loss if the final window reverses after entry.
   Re-entry is allowed 12 steps after an exit if a fresh burst confirms.

## Why these numbers

Grid-searched over the practice window and five synthetic stress windows
(returns inverted = a -9% downtrend, time reversed = another downtrend,
drift removed = flat and choppy, first-72-steps inverted = dip then rally,
last-144-steps inverted = rally then crash):

| config | practice | inverted | reversed | flat | dip→rally | rally→crash | mean | worst |
|---|---|---|---|---|---|---|---|---|
| **chosen: burst 2%/3h, 2-of-3, 33%, stop 5%** | **1.0374** | **1.0000** | **1.0000** | **1.0207** | **1.0378** | **1.0000** | **1.0160** | **1.0000** |
| same, threshold 1% | 1.0498 | 0.9095 | 0.9714 | 1.0278 | 1.0414 | 0.9344 | 0.9891 | 0.9095 |
| same, threshold 1.5% | 1.0461 | 0.9193 | 0.9689 | 1.0237 | 1.0452 | 0.9193 | 0.9871 | 0.9193 |
| staged entry (20% early + add) | 1.0374 | 0.9445 | 0.9826 | 1.0198 | 1.0419 | 0.9599 | 0.9977 | 0.9445 |
| SMA trend follower (best) | 0.9862 | — | — | — | — | — | — | — |
| house momentum baseline | 0.6209 | — | — | — | — | — | — | — |
| hold (never trades, no prize) | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

Scores are in BTC (score = final BTC x (1 - worst drawdown)). The 2%
threshold is the cliff: at 1–1.5% the bot buys dead-cat bounces in
downtrends and loses 8–9%; at 2% it never trades in either synthetic
downtrend (worst case = exactly 1.0000, the hold score) while still
capturing the practice burst. Staged/pyramid entries add nothing — the
early leg loses money in downtrends and the add-on fires at the same moment
as the single strict entry anyway.

## How the bot knows what it holds

The replay sends no balance, so the bot replays its own ledger: BTC
balance, positions and pending fills, from its own decisions and the prices
it has seen. A pending order is treated as filled at the next line's open
only when that line closes exactly one step after the decision (otherwise
it was rejected — e.g. a missing candle — and nothing changed). The bot
never sends a buy whose spend exceeds its simulated BTC balance less the
spend of buys still waiting to fill, so it never gets an
`insufficient_btc` rejection. It tracks the peak close since entry for the
trailing stop.

## Determinism and limits

All arithmetic is exact Python integers (prices are compared as ints, the
2% threshold as basis points — no floats anywhere in a decision). No
randomness, no wall-clock time, no network, no files, stdlib only. Two
runs on the same candles give the same answers (verified by the kit's
local grader: two executions, identical action log). The bot answers each
line before reading the next and exits on end of input; it writes nothing
to stderr.

## Honest limitations

- The final window is unseen. The bot's edge is regime selection (it only
  trades a confirmed multi-asset burst), not prediction: if the final is a
  slow grind with no 2%-in-3-hours burst, it trades nothing and scores
  1.0000 — the same as holding, and it takes no prize without a trade.
- If the final bursts early and then crashes more than 5%, the stop exits
  at about -5% of the position and the score lands near 0.95–0.97.
- The 2% threshold was tuned on one practice window plus mirrors of it;
  the mirrors are not new data. The plateau is wide (thresholds 2–3% and
  lookbacks 12–48 candles all give worst-case 1.0000), which is the reason
  to trust it more than a single sharp optimum.
