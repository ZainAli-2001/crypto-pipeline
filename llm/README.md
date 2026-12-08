## Coin tiers

Coverage is the share of the 729 hourly snapshots in which a coin appeared in
the top 250 by market cap. It measures how consistently a coin stayed in the
top 250, not data quality.

| Tier | Rule | Coins |
|---|---|---|
| core | coverage ≥ 0.80 | 236 |
| intermittent | 0.10 ≤ coverage < 0.80 | 37 |
| transient | coverage < 0.10 | 29 |

The 0.80 line sits in a gap in the data (only 2 coins fall between 70% and
80%). The 0.10 line is a convention: the low tail has no natural break, and
moving it to 0.12 would shift only 4 coins. Questions about price history use
`prices_stable`; the registry also carries `coverage_since_first_seen`, so
late entrants that stayed present are not mistaken for unreliable coins.

## Asset metadata

Every coin has one row in `coin_asset_metadata`. The classification was
drafted with an LLM (Gemini), cross-checked against CoinGecko's category data
through the API, and 9 primary categories were corrected afterwards (recorded
2026-12-08). It is not an authoritative taxonomy: the sector labels give the
text-to-SQL layer something to query, and some are debatable. `coin_registry`
exposes three columns:

- `primary_category`: one of 13 sectors (DeFi 53, Layer 1 52, Stablecoins 42,
  RWA 28, Meme Coins 22, AI 18, Tokenized Stocks & Commodities 17, DePIN 16,
  Exchange & Wallet Tokens 15, Gaming & Metaverse 11, Oracles & Data 10,
  Layer 2 9, Privacy 9).
- `peg_asset`: USD (35), EUR (2), JPY (2) or RUB (1) for the 40 stablecoins
  that hold a peg. NULL for everything else, including two stablecoins that
  trade above $1 (`re-protocol-reusd`, `apyusd`) and gold or silver tokens.
- `in_market_rankings`: false for Stablecoins and RWA (except
  `collector-crypt`, whose price floats) and for two coins with unusable
  prices (`alpha-bulgaria-warrants`, `verified-emeralds`): 71 coins excluded,
  231 included. Ranking views (`top_gainers`, `top_losers`) apply it by
  default. Questions that name a stablecoin explicitly are not filtered.

Depeg analysis is limited to USD-pegged coins, because the dataset has no EUR,
JPY, RUB or gold price series to compare against.

## Known trade-off: the registry rescans the table

`coin_registry` is a view, so every query that uses it (including
`prices_core`, which joins it) recomputes it from `crypto_hourly_records`. It
reads `snapshot_ts`, `id`, `symbol` and `name` across all 729 files each time,
whatever the question asks. Measured on the final dataset: queries on the
registry scanned 2.40 MB, counting rows through the prices view scanned
4.65 MB, and a query that reads only `snapshot_ts` (B1) scanned 71.90 KB.
Athena bills a 10 MB minimum per query, so at this size all of these cost the
same minimum. The effect shows in scanned bytes and run time, not in spend.

The registry was built after ingestion ended, so this overhead was not part of
the weekly cost log. At larger scale I would materialise the registry once
(a CTAS table in Parquet) and refresh it on a schedule. With a frozen dataset
it would never need refreshing, but I kept it as a view so the tiers and
metadata stay plain SQL that is easy to change.