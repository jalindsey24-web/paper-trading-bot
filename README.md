# Paper trading analysis bot (paper only, not financial advice)

Simulated $10,000 wallet that goes long or short crypto, metals and energy, scored on
RSI (daily and weekly), support/resistance, 50-day trend, momentum and cycle context
(Bitcoin halving cycle, gold seasonality). Never places real orders; needs no account or keys.

## Run it
    pip install yfinance          # only for --live
    python bot.py --live          # fetch fresh Yahoo Finance prices, update wallet.json and report.json
    python bot.py                 # reuse data/*.csv
    python bot.py --reset         # start a fresh $10,000 wallet
    python export_dashboard.py    # write dashboard/*.json for the dashboard page

Each run: marks positions to market, closes any that hit stop or target (or whose signal flipped
with strength >= 50), then opens new trades for signals with strength >= 30, sized at up to 25%
of equity scaled by strength.

## First run (Dec 4, 2026)
Cloud sandbox could not reach price APIs, so prices were read from Yahoo Finance history pages
and saved to data/. BTC, ETH and gold were current; SOL, silver, copper and crude came back weeks
stale and were not traded (see data/_unavailable.json).
