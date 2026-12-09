"""Early-momentum bracket bot for the Pump.fun 6H Paper Sprint (make.fun).

Strategy, in one paragraph: watch every new bonding curve from its
CreateEvent; when at least two trades have pushed its price at least 5%
above its creation price within 40 slots of creation, buy a fixed
0.05 SOL stake (never more than the per-mint size cap allows). Then
manage the position with a bracket: take profit at +80% over the average
entry cost, stop out at -25%, and once a position has run up 30% or more,
trail it -- sell everything if the price falls 40% from its peak since
entry. A position that is still underwater after 1500 slots (~10 minutes)
is sold too: a sideways loser earns nothing by sitting, and its slot is
worth more on the next fresh coin. Coins that never show early momentum are discarded after the
40-slot decision window so the bot keeps its five open slots for fresh
coins. A curve that completes is never bought or sold (the replay closes
it itself).

The bot speaks agent-fun/replay/v2: it reads hello / batch / done JSON
lines on stdin and writes exactly one reply per batch on stdout. It is
fully deterministic: no clock, no environment, no unseeded random, only
integer arithmetic on the reserves the harness reports, and iteration in
first-seen order. Every entry is executed twice by the grader and the
two action logs must match byte for byte, so determinism is load-bearing
here, not cosmetic.

Guardrails the strategy is sized for (competition.yaml): capital 10 SOL,
max 5 open positions, round trips of at least 0.01 SOL on at least 20
distinct mints, max drawdown 50%. The 0.05 SOL stake clears the
0.01 SOL round-trip floor five times over, and the bracket exits recycle
the five slots so the bot keeps trading new coins through the window.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

#: Fixed stake per coin (0.05 SOL); the round-trip floor is 0.01 SOL.
STAKE_LAMPORTS = SOL // 20
#: Smallest buy worth placing: the size cap must allow at least this much.
MIN_BUY_LAMPORTS = SOL // 200
#: Slippage tolerance on every order (5%).
MAX_SLIPPAGE_BPS = 500

#: Entry trigger: price >= 5% above the creation price ...
MOMENTUM_NUM, MOMENTUM_DEN = 21, 20
#: ... after at least this many trades on the curve ...
MIN_TRADES = 2
#: ... decided within this many slots of the CreateEvent, else discarded.
DECIDE_SLOTS = 40

#: Take profit at +80% over the average entry cost per token.
TAKE_PROFIT_NUM, TAKE_PROFIT_DEN = 9, 5
#: Stop loss at -25% under the average entry cost per token.
STOP_LOSS_NUM, STOP_LOSS_DEN = 3, 4
#: Arm the trailing stop once the price has run up 30% over entry ...
TRAIL_ARM_NUM, TRAIL_ARM_DEN = 13, 10
#: ... then sell if the price falls 40% from its peak since entry.
TRAIL_DROP_NUM, TRAIL_DROP_DEN = 3, 5
#: Stale exit: a position still under water after this many slots is sold
#: to recycle its slot for a fresh coin (winners keep running).
MAX_HOLD_SLOTS = 1500

#: mint -> (virtual_quote_reserves, virtual_token_reserves, creation slot)
_created = {}
#: mint -> number of TradeEvents seen since creation
_trades = {}
#: mints already bought or discarded; a decided coin is never revisited
_decided = set()
#: mint -> (virtual_quote_reserves, virtual_token_reserves) peak price since entry
_peak = {}
#: mint -> slot of the batch the buy order was decided on
_entry_slot = {}


def _ratio_at_least(vq, vt, vq0, vt0, num, den):
    """True when price vq/vt is >= num/den times price vq0/vt0 (integer math)."""
    return vq * vt0 * den >= vt * vq0 * num


def _ratio_at_most(vq, vt, vq0, vt0, num, den):
    """True when price vq/vt is <= num/den times price vq0/vt0 (integer math)."""
    return vq * vt0 * den <= vt * vq0 * num


def _price_per_token(vq, vt):
    """Price in lamports per token as a (numerator, denominator) pair."""
    return vq, vt


def on_hello(state):
    """Reset all per-run memory; a run starts with no coins known."""
    _created.clear()
    _trades.clear()
    _decided.clear()
    _peak.clear()
    _entry_slot.clear()


def _note_events(batch):
    """Fold this batch's events into the per-coin memory."""
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            if mint not in _created:
                _created[mint] = (
                    int(e["virtual_quote_reserves"]),
                    int(e["virtual_token_reserves"]),
                    int(e["slot"]),
                )
                _trades.setdefault(mint, 0)
        elif kind == "TradeEvent":
            _trades[mint] = _trades.get(mint, 0) + 1


def _exit_orders(state, orders):
    """Append sell orders for held positions whose bracket has triggered."""
    for mint in sorted(state.positions):
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            _peak.pop(mint, None)
            _entry_slot.pop(mint, None)
            continue
        if holding.token_amount <= 0 or holding.cost_lamports <= 0:
            continue
        vq = curve.virtual_quote_reserves
        vt = curve.virtual_token_reserves
        if vt <= 0:
            continue
        # Average entry cost per token: cost_lamports / token_amount.
        entry_num, entry_den = holding.cost_lamports, holding.token_amount
        # Track the peak price since entry (as a reserves pair).
        peak = _peak.get(mint)
        if peak is None or vq * peak[1] > vt * peak[0]:
            _peak[mint] = (vq, vt)
            peak = (vq, vt)
        take_profit = _ratio_at_least(vq, vt, entry_num, entry_den, TAKE_PROFIT_NUM, TAKE_PROFIT_DEN)
        stop_loss = _ratio_at_most(vq, vt, entry_num, entry_den, STOP_LOSS_NUM, STOP_LOSS_DEN)
        armed = _ratio_at_least(peak[0], peak[1], entry_num, entry_den, TRAIL_ARM_NUM, TRAIL_ARM_DEN)
        trailed_off = armed and _ratio_at_most(vq, vt, peak[0], peak[1], TRAIL_DROP_NUM, TRAIL_DROP_DEN)
        # Stale exit: still under water long after entry -- free the slot.
        bought_slot = _entry_slot.get(mint)
        stale = (
            bought_slot is not None
            and state.slot - bought_slot > MAX_HOLD_SLOTS
            and _ratio_at_most(vq, vt, entry_num, entry_den, 1, 1)
        )
        if take_profit or stop_loss or trailed_off or stale:
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            _peak.pop(mint, None)
            _entry_slot.pop(mint, None)


def _entry_orders(state, batch, orders):
    """Append buy orders for fresh coins whose early momentum just triggered."""
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    for e in batch["events"]:
        if len(orders) >= caps["max_orders_per_batch"]:
            return
        mint = e["mint"]
        if mint in _decided:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            _decided.add(mint)
            continue
        created = _created.get(mint)
        if created is None:
            continue
        vq0, vt0, created_slot = created
        if batch["slot"] - created_slot > DECIDE_SLOTS:
            _decided.add(mint)
            continue
        if _trades.get(mint, 0) < MIN_TRADES:
            continue
        vq = curve.virtual_quote_reserves
        vt = curve.virtual_token_reserves
        if vt <= 0 or not _ratio_at_least(vq, vt, vq0, vt0, MOMENTUM_NUM, MOMENTUM_DEN):
            continue
        cap = state.max_buy_lamports(mint)
        if cap < MIN_BUY_LAMPORTS:
            continue
        amount = min(cap, STAKE_LAMPORTS)
        if slots <= 0 or free < amount + tx:
            continue
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        )
        _decided.add(mint)
        _entry_slot[mint] = batch["slot"]
        free -= amount + tx
        slots -= 1


def on_batch(state, batch):
    """Decide this batch's orders: bracket exits first, then fresh entries.

    The hello message carries the capital and caps, each batch carries the
    slot, the events, the fills and the account, and the reply carries the
    orders for that slot -- one reply per batch, echoing its seq.
    """
    _note_events(batch)
    orders = []
    _exit_orders(state, orders)
    _entry_orders(state, batch, orders)
    return orders


def on_done(state, done):
    """End of the replay window; nothing left to decide."""
    return None


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_hello=on_hello, on_done=on_done)
