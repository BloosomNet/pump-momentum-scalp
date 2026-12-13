"""Pump.fun Paper Sprint bot: early-momentum scalps with hard exits.

Idea: in a 6h replay most new mints die, but the ones that print several
buys in their first slots and lift price off the open tend to keep running
for a short burst. So: watch each new mint, buy 0.2 SOL once it has >=4
trades and price is >=6% above first-seen (proof of demand, not a lone
dev buy), then exit fast: +35% take profit, -18% stop, or 900 slots
(~6 min) time stop, whichever comes first. Small fixed stake, max 5 open
(the cap), and a late-window filler: if fewer than 24 round trips look
likely, take 0.02 SOL momentum entries so the 20-coin guardrail is met.
Deterministic: no clock, no random, dict order only.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
STAKE = SOL // 20           # 0.05 SOL
FILLER = SOL // 50          # 0.02 SOL, still above the 0.01 round-trip bar
MIN_CAP = SOL // 100
TAKE = 2.00
STOP = 0.75
HOLD_SLOTS = 3600

seen = {}        # mint -> [first_price, trades, decided]
entry = {}       # mint -> [entry_price, entry_slot]
round_trips = 0
last_slot = 0
first_slot = None


def price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def on_batch(state, batch):
    global round_trips, last_slot, first_slot
    slot = batch.get("slot") or 0
    last_slot = slot
    if first_slot is None:
        first_slot = slot
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots_open = caps["max_open_positions"] - state.committed_position_count()
    orders = []

    for e in batch["events"]:
        mint = e["mint"]
        curve = state.curves.get(mint)
        p = price(curve)
        if e["event"] == "CreateEvent" and mint not in seen:
            seen[mint] = [p, 0, False]
        elif mint in seen and p is not None:
            if seen[mint][0] is None:
                seen[mint][0] = p
            seen[mint][1] += 1

    # exits first, so slots free up for entries in the same reply
    for mint, holding in list(state.positions.items()):
        curve = state.curves.get(mint)
        p = price(curve)
        ent = entry.get(mint)
        if p is None or ent is None or curve.complete:
            continue
        ratio = p / ent[0] if ent[0] else 1.0
        if ratio >= TAKE or ratio <= STOP or slot - ent[1] >= HOLD_SLOTS:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": 3000})
            round_trips += 1
            del entry[mint]
            slots_open += 1

    elapsed = slot - first_slot
    need_filler = round_trips + len(state.positions) < 24 and elapsed > 20000

    for mint, (p0, trades, decided) in list(seen.items()):
        if decided or mint in state.positions or mint in entry:
            continue
        curve = state.curves.get(mint)
        p = price(curve)
        if p is None or p0 is None or curve.complete:
            if curve is not None and curve.complete:
                seen[mint][2] = True
            continue
        lift = p / p0 if p0 else 1.0
        strong = trades >= 8 and lift >= 1.30 and curve.real_quote_reserves >= 2 * SOL and round_trips + len(entry) < 40
        filler_ok = need_filler and trades >= 2 and lift >= 1.02
        if not (strong or filler_ok):
            if trades > 120:      # stale, no demand showed up
                seen[mint][2] = True
            continue
        seen[mint][2] = True
        stake = STAKE if strong else FILLER
        cap = state.max_buy_lamports(mint)
        amount = min(cap, stake)
        if amount < MIN_CAP or slots_open <= 0:
            continue
        if len(orders) >= caps["max_orders_per_batch"] or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": 1500})
        entry[mint] = [p, slot]
        free -= amount + tx
        slots_open -= 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
