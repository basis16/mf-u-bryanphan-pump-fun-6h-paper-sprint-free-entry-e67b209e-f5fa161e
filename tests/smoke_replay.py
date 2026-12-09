"""Smoke replay: drive main.py over real pump.fun events from the kit's
calibration dataset and check it never crashes, answers every batch with
one valid reply, and stays deterministic.

This is NOT a backtest: fills are simulated with a deliberately simple
model (a buy fills at the curve's current price in the next batch, a sell
returns tokens x current price; only the 105,000-lamport tx fee is
charged). The real harness applies slippage, protocol/creator fees,
market impact and 2-slot latency, so no PnL number here is a score.
What it does prove: the entry/exit logic runs on real event shapes,
recycles the five position slots, and reaches the 20-distinct-mint
guardrail pace on real data.

Usage (from the repo root):
    PYTHONHASHSEED=0 python3 tests/smoke_replay.py [max_events] [max_slots]
"""

import gzip
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor"))

import makefun_bot as sdk  # noqa: E402
import main  # noqa: E402

SOL = sdk.LAMPORTS_PER_SOL
TX_FEE = 105_000

KIT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "..",
    "u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e-kit",
)
DATASET = os.path.join(KIT, "dataset", "events", "part-00000.ndjson.gz")


def hello():
    return {
        "type": "hello",
        "protocol": sdk.PROTOCOL,
        "seed": "1",
        "universe": {
            "program": sdk.PUMP_PROGRAM_ID,
            "quote": "SOL",
            "mayhem": "excluded",
            "exclude_cashback": True,
            "sample": {"hash": "sha256", "modulus": 16, "residue": 15},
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


def load_events(max_events):
    events = []
    with gzip.open(DATASET, "rt", encoding="utf-8") as f:
        for line in f:
            if len(events) >= max_events:
                break
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("event") in ("CreateEvent", "TradeEvent", "CompleteEvent"):
                events.append(e)
    return events


def run_stream(events, max_slots):
    # Group events by slot, in first-seen order; one batch per slot.
    by_slot = {}
    order = []
    for e in events:
        slot = int(e["slot"])
        if slot not in by_slot:
            if len(order) >= max_slots:
                break
            by_slot[slot] = []
            order.append(slot)
        by_slot[slot].append(e)

    curves = {}  # mint -> (vq, vt)
    cash = 10 * SOL
    positions = {}  # mint -> [tokens, cost]
    pending = {}  # client_id -> (mint, side, amount)
    stats = {"batches": 0, "buys": 0, "sells": 0, "distinct_mints": set(), "rejected": 0}

    # Drive batch by batch so fills can be simulated from the bot's replies.
    # BotState is driven directly and replies validated with to_orders.
    st = sdk.BotState(hello())
    main.on_hello(st)
    replies = []
    for seq, slot in enumerate(order):
        evs = by_slot[slot]
        for e in evs:
            if e["event"] in ("CreateEvent", "TradeEvent"):
                curves[e["mint"]] = (int(e["virtual_quote_reserves"]), int(e["virtual_token_reserves"]))
        # Simulate fills for the previous batch's orders at current prices.
        fills = []
        for cid, (mint, side, amount) in list(pending.items()):
            vqvt = curves.get(mint)
            if side == "buy":
                if vqvt is None or vqvt[1] <= 0:
                    stats["rejected"] += 1
                    fills.append({"client_id": cid, "mint": mint, "side": "buy",
                                  "status": "rejected", "reason": "not_in_universe",
                                  "decided_slot": slot, "slot": slot,
                                  "quote_lamports": "0", "token_amount": "0",
                                  "fee_lamports": "0", "tx_fee_lamports": str(TX_FEE), "fee_fallback": False})
                else:
                    vq, vt = vqvt
                    tokens = amount * vt // vq
                    cash_change = amount + TX_FEE
                    fills.append({"client_id": cid, "mint": mint, "side": "buy",
                                  "status": "filled", "reason": None,
                                  "decided_slot": slot, "slot": slot,
                                  "quote_lamports": str(amount), "token_amount": str(tokens),
                                  "fee_lamports": "0", "tx_fee_lamports": str(TX_FEE), "fee_fallback": False})
                    positions.setdefault(mint, [0, 0])
                    positions[mint][0] += tokens
                    positions[mint][1] += amount
            else:
                holding = positions.get(mint)
                if holding is None or holding[0] <= 0:
                    stats["rejected"] += 1
                    fills.append({"client_id": cid, "mint": mint, "side": "sell",
                                  "status": "rejected", "reason": "insufficient_tokens",
                                  "decided_slot": slot, "slot": slot,
                                  "quote_lamports": "0", "token_amount": "0",
                                  "fee_lamports": "0", "tx_fee_lamports": str(TX_FEE), "fee_fallback": False})
                else:
                    vq, vt = vqvt if vqvt else (1, 1)
                    proceeds = holding[0] * vq // vt if vt > 0 else 0
                    fills.append({"client_id": cid, "mint": mint, "side": "sell",
                                  "status": "filled", "reason": None,
                                  "decided_slot": slot, "slot": slot,
                                  "quote_lamports": str(proceeds), "token_amount": str(holding[0]),
                                  "fee_lamports": "0", "tx_fee_lamports": str(TX_FEE), "fee_fallback": False})
                    positions.pop(mint, None)
            pending.pop(cid, None)
        # Cash follows the fills: buys paid, sells received, every order paid its tx fee.
        for fl in fills:
            if fl["status"] == "filled" and fl["side"] == "buy":
                cash -= int(fl["quote_lamports"]) + TX_FEE
            elif fl["status"] == "filled" and fl["side"] == "sell":
                cash += int(fl["quote_lamports"]) - TX_FEE
            else:
                cash -= TX_FEE
        acct = {
            "cash_lamports": str(cash),
            "positions": [
                {"mint": m, "token_amount": str(t), "cost_lamports": str(c)}
                for m, (t, c) in positions.items() if t > 0
            ],
        }
        msg = {"type": "batch", "seq": seq, "slot": slot, "events": evs,
               "marks": [], "fills": fills, "account": acct}
        st.apply_batch(msg)
        orders = st.to_orders(main.on_batch(st, msg))
        st.record_orders(orders)
        for o in orders:
            stats["buys" if o["side"] == "buy" else "sells"] += 1
            if o["side"] == "buy":
                stats["distinct_mints"].add(o["mint"])
            pending[o["client_id"]] = (o["mint"], o["side"],
                                       int(o.get("quote_lamports", o.get("token_amount", "0"))))
        replies.append(sdk.encode_reply(seq, orders))
        stats["batches"] += 1
    return stats, replies, cash


def main_cli():
    max_events = int(sys.argv[1]) if len(sys.argv) > 1 else 30000
    max_slots = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    events = load_events(max_events)
    stats, replies, cash = run_stream(events, max_slots)
    print(f"events={len(events)} batches={stats['batches']} buys={stats['buys']} "
          f"sells={stats['sells']} distinct_mints={len(stats['distinct_mints'])} "
          f"rejected={stats['rejected']} final_cash_SOL={cash / SOL:.3f}")
    # Determinism: run the same stream again and compare reply bytes.
    _, replies2, _ = run_stream(events, max_slots)
    print("deterministic:", replies == replies2)


if __name__ == "__main__":
    main_cli()
