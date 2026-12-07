# BTC Ledger bot: ride a confirmed alt/BTC burst, exit only on real damage.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line per asset per
# 15-minute step on stdin (ETH, SOL, RAY, prices in pBTC per unit), one JSON
# decision line out per line in: {"action":"hold"} or
# {"action":"buy"/"sell","pct":N} with N a whole number 20..100.
# Score = final BTC x (1 - worst drawdown), exact integers.
#
# Strategy (see STRATEGY.md for the full reasoning and the backtests):
#   * Per asset, buy PCT% of total holdings when the close is more than
#     ENTRY_THR above the close ENTRY_N steps ago (a real 3-hour burst, not
#     15-minute noise) AND at least CONFIRM of the three assets show the same
#     burst at the same time (cross-asset confirmation: alts move together
#     against BTC, so a lone asset's jump is usually noise). One buy per
#     asset, no pyramiding.
#   * Hold through the noise. Exit the whole position only when the close
#     falls STOP below the highest close since entry (trailing stop, the
#     crash insurance). Re-enter after COOLDOWN steps if a fresh burst
#     confirms.
#   * The bot replays its own ledger (BTC balance, positions, pending fills)
#     from its own decisions and the prices it has seen, so it never sends a
#     buy it cannot afford and always knows what it holds. All arithmetic is
#     exact Python integers; no randomness, no floats in decisions, no I/O
#     besides stdin/stdout, stdlib only. Two runs on the same candles give
#     the same answers.
#
# Laid out like the kit's baselines: the grader runs
# `python3 -P -s /bot/main.py` with this directory mounted at /bot.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
FEE_BPS = 30
BPS = 10_000
HOLD = {"action": "hold"}

# --- Strategy parameters (tuned on the practice window + 5 synthetic stress
# windows; see STRATEGY.md). All comparisons are exact integers. ---
ENTRY_N = 12        # burst lookback, in candles (12 x 15 min = 3 hours)
ENTRY_THR_BP = 200  # burst threshold, in basis points (+2% over ENTRY_N candles)
CONFIRM = 2         # assets (of ETH/SOL/RAY) that must show the burst at once
PCT = 33            # percent of total holdings per buy (33 x 3 ~= fully invested)
STOP_BP = 500       # trailing stop, in basis points (exit 5% under the peak since entry)
COOLDOWN = 12       # steps to wait after an exit before re-entering the same asset
REENTRY = True      # allow re-entry after an exit

ASSETS = ("ETH", "SOL", "RAY")


def after_fee(x):
    return (x * (BPS - FEE_BPS)) // BPS


def value(qty, price):
    return (qty * price) // PBTC


class AssetState:
    __slots__ = ("hist", "held", "pending", "peak", "last_exit_t", "qty")

    def __init__(self):
        self.hist = []        # closes seen, oldest first
        self.held = False     # a filled buy is open (per the bot's own ledger replay)
        # pending: (side, t of the line it was decided on, spend or qty) or None
        self.pending = None
        self.peak = 0         # highest close since entry
        self.last_exit_t = -10 ** 18
        self.qty = 0          # position in 10^-12 units (per the bot's own ledger replay)


class Bot:
    def __init__(self):
        self.btc = PBTC              # BTC balance in pBTC (own ledger replay)
        self.latest = {}             # asset -> latest close seen
        self.view = {a: AssetState() for a in ASSETS}

    def reset(self):
        self.__init__()

    def equity(self):
        e = self.btc
        for a in ASSETS:
            q = self.view[a].qty
            if q > 0:
                e += value(q, self.latest[a])
        return e

    def _burst(self, asset):
        """True when this asset's close is more than ENTRY_THR_BP above its
        close ENTRY_N candles ago."""
        h = self.view[asset].hist
        if len(h) < ENTRY_N + 1:
            return False
        return h[-1] * 10000 > h[-1 - ENTRY_N] * (10000 + ENTRY_THR_BP)

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t, open_, close = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
        if asset not in self.view or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)
        v = self.view[asset]
        # Resolve the pending order from this asset's previous line: it filled
        # at this candle's open iff this line closes exactly one step after
        # the line the order was decided on; otherwise the replay rejected it
        # (no candle at the next step) and nothing changed.
        p = v.pending
        v.pending = None
        if p is not None:
            side, pt, amount = p
            if t == pt + STEP_MS:
                if side == "buy":
                    q = (after_fee(amount) * PBTC) // o
                    if q > 0:
                        self.btc -= amount
                        v.qty += q
                        v.held = True
                        v.peak = k
                else:  # sell
                    gross = value(amount, o)
                    self.btc += after_fee(gross)
                    v.qty -= amount
                    if v.qty <= 0:
                        v.qty = 0
                        v.held = False
        self.latest[asset] = k
        v.hist.append(k)
        if v.held and k > v.peak:
            v.peak = k

        # --- exit: trailing stop only ---
        if v.held:
            if v.peak > 0 and k * 10000 < v.peak * (10000 - STOP_BP):
                return self._sell(asset, v, t)
            return HOLD

        # --- entry: confirmed burst ---
        if not REENTRY and v.last_exit_t > -10 ** 17:
            return HOLD
        if t - v.last_exit_t < COOLDOWN * STEP_MS:
            return HOLD
        if not self._burst(asset):
            return HOLD
        n_ok = sum(1 for a in ASSETS if self._burst(a))
        if n_ok < CONFIRM:
            return HOLD
        # Affordability: spend = floor(E * PCT / 100); never send a buy the
        # replay would reject for insufficient BTC (its spend must fit the BTC
        # balance less the spend of buys still waiting to fill).
        e = self.equity()
        spend = (e * PCT) // 100
        waiting = 0
        for a in ASSETS:
            pp = self.view[a].pending
            if pp is not None and pp[0] == "buy":
                waiting += pp[2]
        if spend > self.btc - waiting:
            return HOLD
        v.pending = ("buy", t, spend)
        return {"action": "buy", "pct": PCT}

    def _sell(self, asset, v, t):
        # Sell 100%: the replay sells the whole position when the asked amount
        # is at least the position. Record the quantity now; the fill at the
        # next open settles it.
        v.pending = ("sell", t, v.qty)
        v.last_exit_t = t
        return {"action": "sell", "pct": 100}


BOT = Bot()


def reset():
    BOT.reset()


def decide(line):
    d = BOT.decide(line)
    return json.dumps(d, separators=(",", ":"))


def main():
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(decide(line) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
