# Paper trading bot (paper only, not financial advice)

Three strategies trade three separate simulated $10,000 wallets, long or short, across Bitcoin, Ether,
Solana, gold, silver, copper and WTI crude. Never places real orders; needs no account or keys.

| Strategy | Idea |
|---|---|
| `blend` | RSI (daily, weekly) + support/resistance + 50-day trend + cycle context (BTC halving, gold seasonality). Stop beyond nearest level, target at next level. |
| `trend` | 3/6-month momentum, price vs 200-day, 50 vs 200-day, 55-day breakouts. 3 ATR trailing stop, no fixed target. |
| `rsi_trend` | 2-day RSI under 10 above the 200-day (buy dips), over 90 below it (short bounces). Exit at the 5-day average or 2.5 ATR stop. |

Sizing: each trade risks about 1% of its wallet at the stop (0.5x to 1.5x by strength), max 30% of equity per position.
Trades open at strength 30 or more (1 to 100).

    pip install yfinance
    python bot.py --live          # fetch 5y of Yahoo prices, run all three wallets (wallets/*.json, report.json)
    python backtest.py            # test every strategy on the cached history (backtest.json)
    python export_dashboard.py    # dashboard/*.json for the dashboard page
    python bot.py --reset         # restart all wallets at $10,000

GitHub Actions runs the bot hourly and the backtest daily (.github/workflows/paper-trade.yml).
Backtests ignore fees, slippage and funding, so real results would be worse.
