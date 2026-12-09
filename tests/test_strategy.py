"""Unit tests for main.py (stdlib unittest, no network).

Run: PYTHONHASHSEED=0 python3 -m unittest discover -s tests -v
from the repository root.

Note on prices: the bonding curve is a constant product, so a trade that
pays in ``q`` SOL of quote moves the price by ((30+q)/30)**2. A 2 SOL
buy lifts the price ~14%, a 5 SOL buy ~36%, a 6 SOL buy ~44%. Entry
costs in the tests use 1.8e12 tokens for a 0.05 SOL stake, which is the
token count a 0.05 SOL buy at the creation price actually returns
(0.05 SOL / (30 SOL / 1.073e15 tokens)).
"""

import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor"))

import makefun_bot as sdk  # noqa: E402
import main  # noqa: E402

SOL = sdk.LAMPORTS_PER_SOL
INITIAL_VQ = 30_000_000_000
INITIAL_VT = 1_073_000_000_000_000
INITIAL_RT = 793_100_000_000_000
VT_MINUS_RT = INITIAL_VT - INITIAL_RT
#: Tokens a 0.05 SOL buy at the creation price returns (approx).
ENTRY_TOKENS = 1_800_000_000_000
ENTRY_COST = 50_000_000


def key(label):
    """A valid-looking base58 address for a label made of base58 letters."""
    return (label + "x" * 44)[:44]


def hello(**over):
    msg = {
        "type": "hello",
        "protocol": sdk.PROTOCOL,
        "seed": "42",
        "universe": {
            "program": sdk.PUMP_PROGRAM_ID,
            "quote": "SOL",
            "mayhem": "excluded",
            "exclude_cashback": True,
            "sample": {"hash": "sha256", "modulus": 1, "residue": 0},
        },
        "capital": {"lamports": str(10 * SOL)},
        "caps": {
            "max_open_positions": 5,
            "max_order_bps_of_real_reserve": 100,
            "max_orders_per_batch": 16,
            "shorts": False,
            "leverage": False,
        },
        "latency_slots": 2,
        "fees": {
            "protocol_bps_fallback": 95,
            "creator_bps_fallback": 30,
            "base_fee_lamports": "5000",
            "priority_fee_lamports": "100000",
            "failed_tx_bps": 200,
        },
    }
    msg.update(over)
    return msg


def create(mint, slot):
    return {
        "event": "CreateEvent",
        "mint": mint,
        "slot": slot,
        "virtual_token_reserves": str(INITIAL_VT),
        "virtual_quote_reserves": str(INITIAL_VQ),
        "virtual_sol_reserves": str(INITIAL_VQ),
        "real_token_reserves": str(INITIAL_RT),
    }


def trade(mint, slot, real_quote):
    """A TradeEvent whose reserves put the price at (VQ + real_quote) / VT.

    real_quote is the quote paid in so far; the price rises with it.
    """
    vq = INITIAL_VQ + real_quote
    vt = INITIAL_VQ * INITIAL_VT // vq
    return {
        "event": "TradeEvent",
        "mint": mint,
        "slot": slot,
        "virtual_token_reserves": str(vt),
        "virtual_quote_reserves": str(vq),
        "real_token_reserves": str(vt - VT_MINUS_RT),
        "real_quote_reserves": str(real_quote),
    }


def complete(mint, slot):
    return {"event": "CompleteEvent", "mint": mint, "slot": slot}


def account(cash=10 * SOL, positions=()):
    return {
        "cash_lamports": str(cash),
        "positions": [{"mint": m, "token_amount": str(t), "cost_lamports": str(c)} for m, t, c in positions],
    }


def batch(seq, slot, events=(), marks=(), fills=(), acct=None):
    return {
        "type": "batch",
        "seq": seq,
        "slot": slot,
        "events": list(events),
        "marks": list(marks),
        "fills": list(fills),
        "account": acct if acct is not None else account(),
    }


def done(seq, acct=None, reason="end_of_data"):
    return {"type": "done", "seq": seq, "reason": reason, "account": acct if acct is not None else account()}


def fill(client_id, mint, status="filled", side="buy", slot=0):
    return {
        "client_id": client_id,
        "mint": mint,
        "side": side,
        "status": status,
        "reason": "max_slippage" if status == "rejected" else None,
        "decided_slot": slot,
        "slot": slot,
        "quote_lamports": "0",
        "token_amount": "0",
        "fee_lamports": "0",
        "tx_fee_lamports": "0",
        "fee_fallback": False,
    }


def stream(*messages):
    return io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in messages))


def drive(messages):
    """Run main.py's callbacks over the messages; return the reply lines."""
    out = io.StringIO()
    sdk.run(main.on_batch, on_hello=main.on_hello, on_done=main.on_done, input=stream(*messages), output=out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def replies_to_orders(replies):
    return [r["orders"] for r in replies]


A, B, C = key("AAA"), key("BBB"), key("CCC")


def rising_trades(mint, slot, quote):
    """Two buys that lift the price: each trade's real_quote grows."""
    return [trade(mint, slot, quote // 2), trade(mint, slot, quote)]


class EntryTrigger(unittest.TestCase):
    def test_no_buy_before_any_trade(self):
        replies = drive([hello(), batch(0, 100, events=[create(A, 100)]), done(1)])
        self.assertEqual(replies_to_orders(replies), [[]])

    def test_no_buy_on_one_trade_only(self):
        replies = drive([hello(), batch(0, 100, events=[create(A, 100), trade(A, 100, 2 * SOL)]), done(1)])
        self.assertEqual(replies_to_orders(replies), [[]])

    def test_no_buy_when_price_barely_moves(self):
        # Two trades but only +2% on price: below the 5% momentum trigger.
        small = int(0.01 * INITIAL_VQ)
        replies = drive(
            [hello(), batch(0, 100, events=[create(A, 100)] + rising_trades(A, 100, small)), done(1)]
        )
        self.assertEqual(replies_to_orders(replies), [[]])

    def test_buy_when_two_trades_push_price_up(self):
        # Two trades totalling 5 SOL: price +36%, size cap 0.05 SOL, so the
        # full 0.05 SOL stake is bought.
        replies = drive(
            [hello(), batch(0, 100, events=[create(A, 100)] + rising_trades(A, 100, 5 * SOL)), done(1)]
        )
        orders = replies_to_orders(replies)[0]
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")
        self.assertEqual(orders[0]["mint"], A)
        self.assertEqual(orders[0]["quote_lamports"], str(main.STAKE_LAMPORTS))
        self.assertEqual(orders[0]["max_slippage_bps"], 500)

    def test_buy_amount_is_min_of_cap_and_stake(self):
        # Two trades totalling 2 SOL: price +14%, but the size cap is 1% of
        # the 2 SOL real reserve = 0.02 SOL, so only 0.02 SOL is bought.
        replies = drive(
            [hello(), batch(0, 100, events=[create(A, 100)] + rising_trades(A, 100, 2 * SOL)), done(1)]
        )
        orders = replies_to_orders(replies)[0]
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["quote_lamports"], "20000000")

    def test_no_buy_when_cap_below_min_buy(self):
        # Price up 14% but the real reserve behind the cap is only 0.1 SOL,
        # so the cap (0.001 SOL) is below the 0.005 SOL minimum: no buy.
        event = trade(A, 100, 2 * SOL)
        event["real_quote_reserves"] = str(100_000_000)
        replies = drive(
            [hello(), batch(0, 100, events=[create(A, 100), trade(A, 100, SOL), event]), done(1)]
        )
        self.assertEqual(replies_to_orders(replies), [[]])

    def test_stale_candidate_is_discarded(self):
        # Momentum arrives 50 slots after creation: past the 40-slot window.
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100)]),
                batch(1, 150, events=rising_trades(A, 150, 2 * SOL)),
                batch(2, 151, events=rising_trades(A, 151, 2 * SOL)),
                done(3),
            ]
        )
        self.assertEqual(replies_to_orders(replies), [[], [], []])

    def test_completed_curve_is_never_bought(self):
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100)] + rising_trades(A, 100, 2 * SOL) + [complete(A, 100)]),
                done(1),
            ]
        )
        self.assertEqual(replies_to_orders(replies), [[]])

    def test_at_most_five_open_positions(self):
        mints = [key("M" + chr(65 + i)) for i in range(6)]
        events = []
        for m in mints:
            events += [create(m, 100)] + rising_trades(m, 100, 2 * SOL)
        replies = drive([hello(), batch(0, 100, events=events), done(1)])
        orders = replies_to_orders(replies)[0]
        self.assertEqual(len(orders), 5)
        self.assertEqual({o["mint"] for o in orders}, set(mints[:5]))

    def test_no_buy_when_cash_is_short(self):
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100)] + rising_trades(A, 100, 5 * SOL),
                      acct=account(cash=main.STAKE_LAMPORTS // 2)),
                done(1),
            ]
        )
        self.assertEqual(replies_to_orders(replies), [[]])


class BracketExits(unittest.TestCase):
    def test_take_profit_at_plus_80pct(self):
        # Entry cost 0.05 SOL for ENTRY_TOKENS; a 30 SOL trade lifts the
        # price 4x, far past the +80% take-profit: sell everything.
        pos = [(A, ENTRY_TOKENS, ENTRY_COST)]
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100), trade(A, 100, 30 * SOL)],
                      acct=account(cash=9 * SOL, positions=pos)),
                done(1),
            ]
        )
        orders = replies_to_orders(replies)[0]
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0], {"side": "sell", "mint": A, "token_amount": str(ENTRY_TOKENS),
                                     "max_slippage_bps": 500, "client_id": "o1"})

    def test_stop_loss_at_minus_25pct(self):
        # A mark halves the price (-75%): past the -25% stop-loss.
        pos = [(A, ENTRY_TOKENS, ENTRY_COST)]
        low_mark = {
            "mint": A, "slot": 101,
            "virtual_token_reserves": str(INITIAL_VT),
            "virtual_quote_reserves": str(INITIAL_VQ // 2),
            "real_token_reserves": str(INITIAL_RT),
            "real_quote_reserves": str(15 * SOL),
        }
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100)], acct=account(cash=9 * SOL, positions=pos)),
                batch(1, 101, marks=[low_mark], acct=account(cash=9 * SOL, positions=pos)),
                done(2),
            ]
        )
        orders = replies_to_orders(replies)[1]
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_no_exit_inside_the_bracket(self):
        # Price +21%: above entry, below the +80% take-profit and the +30%
        # trailing arm, so the bot holds.
        pos = [(A, ENTRY_TOKENS, ENTRY_COST)]
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100), trade(A, 100, 3 * SOL)],
                      acct=account(cash=9 * SOL, positions=pos)),
                done(1),
            ]
        )
        self.assertEqual(replies_to_orders(replies), [[]])

    def test_trailing_stop_after_a_run_up(self):
        # Batch 0: a 6 SOL trade lifts the price +44%: arms the trailing
        # stop (peak recorded), below the +80% take-profit, so hold.
        # Batch 1: a mark drops the price to (25/30)^2 = 69% of entry --
        # 48% below the 144% peak -- so the trailing stop sells.
        pos = [(A, ENTRY_TOKENS, ENTRY_COST)]
        drop_mark = {
            "mint": A, "slot": 101,
            "virtual_token_reserves": str(INITIAL_VT),
            "virtual_quote_reserves": str(25_000_000_000),
            "real_token_reserves": str(INITIAL_RT),
            "real_quote_reserves": str(0),
        }
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100), trade(A, 100, 6 * SOL)],
                      acct=account(cash=9 * SOL, positions=pos)),
                batch(1, 101, marks=[drop_mark], acct=account(cash=9 * SOL, positions=pos)),
                done(2),
            ]
        )
        self.assertEqual(replies_to_orders(replies)[0], [])
        orders = replies_to_orders(replies)[1]
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_no_sell_when_curve_completed(self):
        pos = [(A, ENTRY_TOKENS, ENTRY_COST)]
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100), complete(A, 100), trade(A, 100, 30 * SOL)],
                      acct=account(cash=9 * SOL, positions=pos)),
                done(1),
            ]
        )
        self.assertEqual(replies_to_orders(replies), [[]])

    def test_stale_loser_sold_after_max_hold(self):
        # Bought at slot 100; at slot 1700 (1600 slots later) the price is
        # 13% under entry -- past the 1500-slot hold, still under water,
        # so the stale exit sells to recycle the slot.
        pos = [(A, ENTRY_TOKENS, ENTRY_COST)]
        under_mark = {
            "mint": A, "slot": 1700,
            "virtual_token_reserves": str(INITIAL_VT),
            "virtual_quote_reserves": str(28_000_000_000),
            "real_token_reserves": str(INITIAL_RT),
            "real_quote_reserves": str(0),
        }
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100)] + rising_trades(A, 100, 5 * SOL)),
                batch(1, 101, fills=[fill("o1", A, slot=101)],
                      acct=account(cash=9 * SOL, positions=pos)),
                batch(2, 1700, marks=[under_mark], acct=account(cash=9 * SOL, positions=pos)),
                done(3),
            ]
        )
        self.assertEqual(replies_to_orders(replies)[0][0]["side"], "buy")
        self.assertEqual(replies_to_orders(replies)[1], [])
        orders = replies_to_orders(replies)[2]
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_stale_winner_keeps_running(self):
        # Same hold, but the price is 14% OVER entry at slot 1700: above
        # water, so the stale exit does not fire and the bot holds for the
        # take-profit instead.
        pos = [(A, ENTRY_TOKENS, ENTRY_COST)]
        over_mark = {
            "mint": A, "slot": 1700,
            "virtual_token_reserves": str(INITIAL_VT),
            "virtual_quote_reserves": str(32_000_000_000),
            "real_token_reserves": str(INITIAL_RT),
            "real_quote_reserves": str(2 * SOL),
        }
        replies = drive(
            [
                hello(),
                batch(0, 100, events=[create(A, 100)] + rising_trades(A, 100, 5 * SOL)),
                batch(1, 101, fills=[fill("o1", A, slot=101)],
                      acct=account(cash=9 * SOL, positions=pos)),
                batch(2, 1700, marks=[over_mark], acct=account(cash=9 * SOL, positions=pos)),
                done(3),
            ]
        )
        self.assertEqual(replies_to_orders(replies)[2], [])


class DeterminismAndProtocol(unittest.TestCase):
    def _messages(self):
        mints = [key("D" + chr(65 + i)) for i in range(3)]
        events = []
        for m in mints:
            events += [create(m, 100)] + rising_trades(m, 100, 2 * SOL)
        return [
            hello(),
            batch(0, 100, events=events),
            batch(1, 101, events=[trade(mints[0], 101, 30 * SOL)],
                  fills=[fill("o1", mints[0], slot=101)],
                  acct=account(cash=9 * SOL, positions=[(mints[0], ENTRY_TOKENS, ENTRY_COST)])),
            done(2),
        ]

    def test_two_runs_are_byte_identical(self):
        def run_once():
            out = io.StringIO()
            sdk.run(main.on_batch, on_hello=main.on_hello, on_done=main.on_done,
                    input=stream(*self._messages()), output=out)
            return out.getvalue()

        first = run_once()
        second = run_once()
        self.assertEqual(first, second)
        self.assertIn('"seq":0', first)
        self.assertIn('"seq":1', first)

    def test_one_reply_per_batch_echoing_seq(self):
        out = io.StringIO()
        sdk.run(main.on_batch, on_hello=main.on_hello, on_done=main.on_done,
                input=stream(*self._messages()), output=out)
        lines = out.getvalue().splitlines()
        self.assertEqual([json.loads(x)["seq"] for x in lines], [0, 1])
        for line in lines:
            self.assertEqual(json.loads(line)["type"], "reply")


if __name__ == "__main__":
    unittest.main(verbosity=2)
