CREATE OR REPLACE VIEW crypto_pipeline.top_gainers AS
SELECT s.market_cap_rank, s.symbol, s.name, s.current_price,
       s.price_change_percentage_24h, s.total_volume
FROM crypto_pipeline.latest_snapshot s
JOIN crypto_pipeline.coin_registry r ON s.id = r.coin_id
WHERE r.in_market_rankings
  AND s.price_change_percentage_24h IS NOT NULL
ORDER BY s.price_change_percentage_24h DESC
LIMIT 10;