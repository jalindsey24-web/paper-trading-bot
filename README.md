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

## Risk sizing and your Kalshi account (read-only)
`risk.py` sizes a trade from balance, risk %, entry and stop, and reports the margin, effective leverage and an
estimated liquidation price at a given leverage, warning when liquidation would come before the stop.
`kalshi_account.py` reads your Kalshi balance and positions. It only sends GET requests to four allow-listed paths
and has no order code. To connect it:
1. On kalshi.com, Account > API Keys > Create New API Key. Give it only the **read** scope. Save the private key file.
2. In this repo on GitHub: Settings > Secrets and variables > Actions > New repository secret.
   Add `KALSHI_API_KEY_ID` (the key ID) and `KALSHI_PRIVATE_KEY` (the whole private key file, including the BEGIN/END lines).
3. Actions > Paper trade > Run workflow. The next run reads your account; with no secrets it skips quietly.
Your balance and positions are then written to kalshi_account.json in this private repo and shown on the dashboard.

## Kalshi DEMO trading (fake money, real API)
`demo_trader.py` mirrors the trend-following wallet onto a Kalshi demo account. It is hard-locked to the demo host,
uses separate demo keys, and only plans orders until you switch it on.
1. Create a demo account at demo.kalshi.co and an API key there (demo keys are separate from production).
2. In this repo: Settings > Secrets and variables > Actions. Add secrets `KALSHI_DEMO_API_KEY_ID` and `KALSHI_DEMO_PRIVATE_KEY`.
3. Check `demo_trades.json` after the next run: it lists the matched demo markets and the orders it would send.
4. To let it send demo orders, add a repository **variable** (Variables tab) `DEMO_TRADING_ENABLED` = `true`.
   Delete it, or commit a file named `KILL_SWITCH`, to stop new orders.
Limits: 1% demo-equity risk per position, at most 25% of equity per position and 1x total exposure, at most
6 orders per run, close-only after a 5% daily drawdown. Real-money trading is not built.

## Real-money trading (small, capped)

`live_trader.py` mirrors the **trend** wallet onto a real Kalshi account. Real money can be lost; this is not financial advice.

Limits enforced in code:
- `HARD_CAP_USD` (default $100) is the most that may ever be in positions. The repo variable `LIVE_MAX_CAPITAL` can lower it but never raise it. Exposure is also never more than the account holds, so there is no leverage.
- Each position is at most 40% of the cap, and risks about 2% of the cap at its stop. At most 4 orders per run.
- If the account is down 10% on the day (UTC), only closing orders are allowed until the next day.
- `KILL_SWITCH`: create a file with that name in the repo to close every position this bot manages and open nothing.
- It only touches the markets it mirrors. Positions you open by hand elsewhere are left alone.

Setup:
1. In the unused Kalshi account, create an API key with trading permission and download the private key. Don't share it with anyone, including in chat.
2. In GitHub, go to Settings > Secrets and variables > Actions. Add the secrets `KALSHI_LIVE_API_KEY_ID` and `KALSHI_LIVE_PRIVATE_KEY` (paste the whole PEM file).
3. Run the workflow by hand from the Actions tab. With no `LIVE_TRADING_ENABLED` variable it only writes `live_trades.json` with the exact orders it would send. Check the matched markets and sizes there.
4. When the plan looks right, add the repository **variable** `LIVE_TRADING_ENABLED` = `true`. Delete it, or add `KILL_SWITCH`, to stop.
