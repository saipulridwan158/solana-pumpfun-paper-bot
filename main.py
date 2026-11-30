"""Pump.fun replay paper-trading bot: momentum entry scalper with TP / SL / time exit.

Why it is shaped like this:
  - The rank key is net PnL in SOL, but a paid place needs the round-trip guardrail: at
    least 20 distinct coins each with a round trip whose buy spent >= 0.01 SOL, and max
    drawdown <= 50%. A bot that buys and sits fails that bar, so capital has to cycle:
    every position is closed by take profit, stop loss, or a time stop.
  - Exits are evaluated on every batch against the curve's latest reserves (marks arrive
    even when a coin stops trading), not only on batches that carry that coin's events.
    Missing that was the first version's bug: five positions filled, none ever closed,
    max_open_positions stayed full and the bot went idle for the rest of the window.
  - Entry: a coin created within ENTRY_MAX_SLOTS slots that already drew ENTRY_MIN_SOL_IN
    of buy SOL over ENTRY_MIN_TRADES trades, so only curves with real demand get bought.

Deterministic: decisions read only batch events, marks and state; never the clock.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

STAKE_LAMPORTS = makefun_bot.LAMPORTS_PER_SOL * 3 // 100   # 0.03 SOL
MIN_BUY_LAMPORTS = makefun_bot.LAMPORTS_PER_SOL // 200     # skip a coin whose size cap is under 0.005 SOL
MAX_SLIPPAGE_BPS = 10_000

ENTRY_MAX_SLOTS = 120
ENTRY_MIN_SOL_IN = 300_000_000    # 0.3 SOL of buys: only coins with real demand
ENTRY_MIN_TRADES = 6
TP_RATIO = 1.1                    # +10% take profit: skim winners fast, the window is -EV
SL_RATIO = 0.85                   # -15% stop: cut losers before the rug completes
MAX_HOLD_SLOTS = 240              # time stop: keep slots and capital cycling

created_slot = {}     # mint -> slot of its CreateEvent
mom = {}              # mint -> [buy sol lamports, sell count] seen so far
decided = set()       # mints already evaluated for entry
entry = {}            # mint -> [entry price lamports/token, entry slot]


def on_batch(state, batch):
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    max_orders = caps["max_orders_per_batch"]
    max_pos = caps["max_open_positions"]

    for f in batch["fills"]:
        mint = f.get("mint")
        side = f.get("side")
        if side == "buy" and f.get("status") == "filled":
            tok = int(f.get("token_amount", 0) or 0)
            cost = int(f.get("quote_lamports", 0) or 0)
            if tok > 0 and cost > 0:
                entry[mint] = [cost / tok, batch["slot"]]
        elif side == "sell":
            entry.pop(mint, None)

    # fold this batch's events into the momentum book
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            created_slot[mint] = e["slot"]
            continue
        if kind == "TradeEvent":
            m = mom.get(mint)
            if m is None:
                m = mom[mint] = [0, 0]
            if e.get("is_buy"):
                m[0] += int(e.get("sol_amount", 0))
            else:
                m[1] += 1

    orders = []

    # 1) exits first, for every position, on the freshest curve state (marks included)
    for mint, pos in state.positions.items():
        if mint not in entry or pos.token_amount <= 0:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.virtual_token_reserves <= 0:
            continue
        if curve.complete:
            entry.pop(mint, None)          # the harness closes it
            continue
        ep = entry[mint][0]
        if ep <= 0:
            continue
        ratio = (curve.virtual_quote_reserves / curve.virtual_token_reserves) / ep
        if ratio >= TP_RATIO or ratio <= SL_RATIO or batch["slot"] - entry[mint][1] >= MAX_HOLD_SLOTS:
            if len(orders) >= max_orders:
                break
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})

    # 2) entries, only on the coins this batch actually traded
    for e in batch["events"]:
        mint = e["mint"]
        if e["event"] != "TradeEvent":
            continue
        if mint in decided or mint in entry:
            continue
        if len(orders) >= max_orders:
            break
        cs = created_slot.get(mint)
        if cs is None:
            continue
        if e["slot"] - cs > ENTRY_MAX_SLOTS:
            decided.add(mint)
            continue
        if state.committed_position_count() >= max_pos:
            break
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            decided.add(mint)
            continue
        m = mom.get(mint)
        if m is None or m[0] < ENTRY_MIN_SOL_IN or curve.trades < ENTRY_MIN_TRADES:
            continue
        cap = state.max_buy_lamports(mint)
        if cap < MIN_BUY_LAMPORTS:
            continue
        amount = min(cap, STAKE_LAMPORTS)
        if state.free_cash_lamports() < amount + tx:
            decided.add(mint)
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        decided.add(mint)

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
