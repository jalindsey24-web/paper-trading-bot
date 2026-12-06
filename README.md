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

GitHub Actions runs a full bot cycle every 5 minutes (one looping job, restarted by the schedule; `run_cycle.sh`) and the backtest daily (.github/workflows/paper-trade.yml).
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

## Leverage by strength (paper and demo)

The **Trend + auto leverage** wallet takes the same trades as trend following, levered by strength (`risk.auto_leverage`):
1x at strength 50 or below, rising in a straight line to Kalshi's listed max for the market at 90, and the full max above 90
(BTC 6.3x, ETH 4.8x, SOL 3x, gold 15.2x; 3x where none is listed). Leverage is always cut so the liquidation price sits at least
1.5x the stop distance past entry, otherwise the stop could never fire. Leverage multiplies the position, so it multiplies
the risk too. The backtest shows its average leverage and any liquidations. To mirror it on the demo account, set the repo
variable `DEMO_STRATEGY` = `trend_lev`. The real-money trader stays at 1x.

## 15-minute crypto markets (paper)

`fifteen.py` paper-bets Kalshi's 15-minute "up or down" markets for BTC, ETH and SOL (KXBTC15M, KXETH15M, KXSOL15M) at Kalshi's
real quoted prices, using Kalshi's public market data (no key). It runs twice an hour (:07 and :37; GitHub often starts these
late, so each run bets on whichever window is open, if at least 4 minutes are left). Results in `fifteen.json`; a 7-day
signal check runs daily into `fifteen_backtest.json`. Paper only.

## Confluence scoring (all strategies)

Every signal is checked against seven independent families of evidence: 1/3/12-month momentum, the 200-day trend, a 55-day
breakout, a 2-day RSI pullback, support and resistance, weekly RSI, and the cycle. Strength becomes 80% the strategy's own
rating plus 20% a confluence score (share of families that agree, minus half the share against, plus 10 when 5 or more agree).
The strategy's own rating still decides whether to trade; confluence changes the size and, in the leverage wallet, the leverage.
That setting was the best of eight tried, so the backtest flatters it a little.

## Research wallets

- **Multi-horizon trend (AQR-style)**: 1-, 3- and 12-month momentum votes, volatility-sized (Hurst, Ooi & Pedersen 2017).
- **Day-trade rules** (`daytrade.py`): opening-range breakout and first-hour/last-hour momentum, tested on ~2 years of hourly bars
  with costs. The paper wallet only trades a rule-asset pair with t-stat >= 3 and profits in both halves of the test.
- **15-minute markets**: the momentum and RSI tilts are now off unless the daily check finds them significant (t >= 3).

## Real-money 15-minute bets (the owner's one-time exception, Dec 5 2026)

The owner chose to let the 15-minute strategy trade a small real budget before it passed a backtest; every other strategy still
needs a backtest pass. It uses the same switch (`LIVE_TRADING_ENABLED`). Limits in `fifteen.py`: at most $15 in open bets,
$1.50 per bet including fees, stop for the day after a $7.50 loss, IOC limit orders at Kalshi's ask, and the same 5-cent
edge rule as the paper bets. `KILL_SWITCH` stops it too. The real-price backtest (`fifteen.py --kalshi-backtest`) runs daily.

## Day trades (Dec 5 2026)
`daytrade.py --backtest` tests 11 published day-trading rules plus a one-day short straddle (the options day trade, proxied from
VIX/VXN/RVX/GVZ/OVX) on about two years of hourly bars, after costs, for crypto, metals, copper, oil and the three indices Kalshi lists
(S&P 500, Nasdaq 100, Russell 2000). A rule trades (paper) only with t >= 3 and profit in both halves. On Dec 5 only the S&P 500
short straddle passed (t 4.3); it paper-trades daily. It is a proxy built from implied-volatility indices, not real option or Kalshi
prices, so it does not trade real money until it also passes on Kalshi's own S&P range-market prices.

## Quick trades alongside swings (Dec 5 2026)
The owner asked for quicker trades alongside the swings. Tested on the leveraged trend trades: profit targets at 1R/2R/3R, tighter
trailing stops (2 and 1.5 ATR) and time limits (3/5/7/10/20 days), with 0, 0.1% and 0.2% round-trip costs. Time limits were fragile
(5 days looked great, 3 and 7 days lost money after costs) and were rejected. Taking profit at 2x the stop distance held up in both
halves and at every cost level (+227% at 0.1% costs vs +121% for the leveraged trend; worst drop -46% vs -37%), so it runs as the
"quick" wallet. The real account splits its capital 50/50 between trend_lev and quick, each gated by its own backtest, netted per market.

## Crypto and metals research (Dec 5 2026)
The owner narrowed the bot to crypto and metals (indices and oil dropped) and asked for deep research on both. `research.py` (run by the
Research workflow) tests ~100 rules over the longest free history (Bitcoin since 2014, Ether 2017, Solana 2020, metals 2000), after
costs; a rule passes with t >= 2.5, Sharpe >= 0.5 and profit in both halves.
- Passed (crypto): momentum at 14 to 250 days on Bitcoin and Solana; Ether and Solana traded in Bitcoin's 50-day trend direction
  (t 3.3 and 3.7); alt momentum confirmed by Bitcoin; Fear & Greed used *with* the crowd on Solana.
- Failed (crypto): Fear & Greed contrarian, day-of-week and weekend effects, short (7-day) momentum after costs, volatility filter.
  Funding-rate history (BitMEX) was blocked from GitHub's servers.
- Metals: almost nothing passed on 26 years of data. Real yields, the dollar, inflation expectations, the gold/silver ratio,
  month-end and most seasonality failed; only gold's January-February strength scraped through (t 2.7, Sharpe 0.52). Gold trend
  profits in the 4-year strategy backtest come mostly from the 2024-26 bull market.
- Adopted: the Bitcoin-lead rule in all trend wallets (alt trades against Bitcoin's trend are skipped, with it +10 strength), and
  1.5x risk on coins in the leveraged wallet. Leveraged wallet backtest after 0.1% costs: Sharpe 0.73 -> 1.00, Ether turned profitable.

## When trades close (Dec 6 2026)

The owner's rule: a trade is closed only when its setup is no longer valid, meaning the strategy's own trend votes turn
against it, or when its protective stop (or the quick wallet's profit target) is hit. Neutral days, small strength dips and
Bitcoin-filter skips no longer close trades (`core.EXIT_MODE = "invalid"`). With trading costs charged in the backtest, this
cut trades from about 980 to 400 (median hold 1 day to 17) and raised Trend + auto leverage from +313% to +434%.
