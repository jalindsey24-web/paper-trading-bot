# 15-minute strategy ideas

Each `*.py` here defines `versions(wins)` returning `(name, rows)` pairs; `rows` is a list of
`(window_end_iso, net_pnl_per_contract, risk_per_contract)`. Use `fifteen_rr3` helpers (`asks`, `bids`,
`hold`, `bracket`, `cost`) so every fill pays the Kalshi taker fee plus 1c slippage. Only use data
available at the decision minute (looks for minutes <= the entry minute, earlier windows).

`fifteen_pipeline.py` runs every version on the cached real Kalshi data and applies the pass rule
(discovery t-bar that rises with the number of versions ever tried, plus holdout and forward checks).
`registry.json` records when each version was first tested; do not edit it by hand.
