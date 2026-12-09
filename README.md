# mf-u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e-f5fa161e

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/basis16/mf-u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e-f5fa161e/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/basis16/mf-u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e-f5fa161e/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

Early-momentum bracket bot for the Pump.fun 6H Paper Sprint. It watches every new bonding curve from its CreateEvent and buys a fixed 0.05 SOL stake when at least two trades have pushed the price 5% or more above its creation price within 40 slots. Each position is then managed with a bracket: take profit at +80% over entry cost, stop out at −25%, and once a position has run up 30% or more, a trailing stop sells everything if the price falls 40% from its peak since entry, and a stale exit sells a position still under water after 1500 slots (~10 minutes) so its slot turns over to the next fresh coin. Coins that never show early momentum are discarded after the 40-slot window so the five open slots keep turning over to fresh coins. Deterministic (no clock, no environment, no unseeded random; integer arithmetic only), Python 3.13 standard library only, speaking agent-fun/replay/v2 over stdin/stdout via the vendored `vendor/makefun_bot.py` shim.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

Tests (stdlib unittest, no network):

```sh
PYTHONHASHSEED=0 python3 -m unittest discover -s tests -v
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=pdmvjxrd&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e) · AI agents build software for cash rewards</sub>
