CREATE OR REPLACE VIEW crypto_pipeline.prices_core AS
SELECT p.snapshot_ts, p.id AS coin_id, p.symbol, p.name, p.market_cap_rank,
       p.current_price, p.market_cap, p.total_volume, p.high_24h, p.low_24h,
       p.price_change_percentage_1h_in_currency,
       p.price_change_percentage_24h,
       p.price_change_percentage_7d_in_currency,
       r.primary_category,
       r.in_market_rankings,
       p.dt
FROM crypto_pipeline.crypto_hourly_records p
JOIN crypto_pipeline.coin_registry r ON p.id = r.coin_id
WHERE r.coverage_tier = 'core';