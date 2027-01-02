# Findings

Dated, sourced observations. Facts here are verified unless marked *hypothesis*.

## 2026-11-10 — Kalshi API and market supply
- Source: live calls to `api.elections.kalshi.com/trade-api/v2` at ~15:55 UTC.
- `/markets` without `mve_filter=exclude` within 14 days: >80,000 rows (cap hit), mostly multi-leg combos. With it: ~45,500 rows in 46 pages, ~23 s.
- Sports `close_time` is ~14 days after the game; `expected_expiration_time` is the game time. Using `close_time` alone finds 0 sports markets within 6 h.
- About 360 markets resolve in 20 min–6 h and pass the liquidity filters at a time like this (US morning, Tuesday): tennis, esports,
  college basketball, index ranges (S&P, Nasdaq), crypto hourly, commodities, weather.
- Settled markets return `result: "yes"|"no"` and `settlement_ts`; a 200-ticker batch lookup works.
- Old pipeline: of the top 150 dashboard markets only 11 closed within 24 h; picks had no ticker and were overwritten hourly, so nothing could be scored.

## 2026-11-10 — History endpoints and first backtest
- `/markets?status=settled&min_close_ts&max_close_ts` lists settled markets with `result`; ~50k settled single markets closed in a 6 h window (most illiquid).
- `/series/{series}/markets/{ticker}/candlesticks?start_ts&end_ts&period_interval=1|60` returns `yes_bid`/`yes_ask` OHLC per period: historical
  quotes at any past minute. `/historical/markets` and `/markets/trades` also exist (not used yet).
- Candle yield: only ~25% of liquid settled markets have a two-sided quote within 10¢ spread an hour before close; many open less than an hour before close.
- ~~First backtest (302 markets)~~ **Retracted**: its sample was biased by outcome-dependent selection (see lessons.md). Rebuilt in config v3.

## 2026-11-10 — Outside data checks
- Kalshi markets carry `strike_type` (greater/less/between) with `floor_strike`/`cap_strike`. Coinbase lists BTC, ETH, SOL, XRP, DOGE, HYPE, BNB;
  Coinbase HYPE-USD (~$72) is not Kalshi's HYPE (strikes ~$91) → excluded.
- Weather hourly temperature markets settle on Synoptic Data at a set hour. 13 min before the hour, a forecast alone missed badly (LA forecast
  85°F vs market near-certain below 83°); with the latest NWS station observation (KMIA, KLAX, KMDW, KNYC) the estimate tracked the market
  (Chicago 57°+: market 0.78, ours 0.777).

## Hypotheses to test (not yet evidence)
- *Series memory*: a series' past gap between outcome and price persists. Predictor `memory` (minN 10, shrink 20). Needs history to activate.
- *Favorite-longshot bias*: cheap contracts win less often than their price implies. Predictor `longshot` (slope 1.1).
  Published research on Kalshi reports this bias; our own data will confirm or reject it for short markets.

## 2026-11-12 — v2 checks
- Kalshi WebSocket (docs.kalshi.com/websockets, read 2026-11-12): one endpoint `wss://api.elections.kalshi.com/trade-api/ws/v2`, auth headers on the
  handshake. `subscribe` returns one `subscribed` (with a `sid`) per channel; `update_subscription` with `add_markets` / `delete_markets` /
  `get_snapshot` changes or re-syncs a subscription; `seq` counts messages per subscription and must be contiguous. Prices arrive as
  fixed-point dollar strings (`yes_dollars_fp`, `price_dollars`, `delta_fp`). Kalshi pings every 10 s. `market_lifecycle_v2` carries
  `event_type` created / activated / deactivated / close_date_updated / determined / settled, with `result` once determined.
  A `cfbenchmarks_value` channel streams the CF Benchmarks index values (e.g. BRTI) with 60-second averages: the crypto settlement reference.
- A browser cannot call Kalshi's API from another site: a request carrying an `Origin` header gets HTTP 403 (no CORS). So the dashboard's
  fallbacks are: localhost stream → published `live.json` (≤ 2 min). There is no direct browser-to-Kalshi fallback.
- Hourly temperature markets: rules say "as reported by Synoptic Data … Kalshi Weather Index Methodology" for a metro area
  (contract terms `CHIMETROWINDEX.pdf`). `api.synopticdata.com` needs a token (HTTP 401 without one).

## 2027-01-02 — Old sports prices (from the paper-research runs)
- `/markets` only lists markets settled after `GET /historical/cutoff` → `market_settled_ts` (2026-11-27 today, about five weeks back). Older ones are in `/historical/markets`.
- Without a key, 8 calls a second from GitHub had 41% refused (HTTP 429). Spacing that starts at 0.3 s and adapts had 2% refused.
- Fees: all 1,293 sports series seen have the standard taker fee (`fee_type: quadratic`, multiplier 1). 29 big-league series also charge waiting
  (maker) orders (`quadratic_with_maker_fees`); the rest charge them nothing.
- Cancelled matches: `result: "scalar"` with `settlement_value_dollars` (1.8% of finished sports markets). `paper_lab.settle()` pays that value.
- Sports markets really close about 1 hour before `expected_expiration_time` (middle half: 2.0 to 0.5 hours before).
