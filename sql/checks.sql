-- 1. Duplicate metadata rows 
SELECT coin_id, count(*) AS n
FROM crypto_pipeline.coin_asset_metadata
GROUP BY coin_id HAVING count(*) > 1;

-- 2. Registry coins with no metadata, and metadata with no registry coin
SELECT count(*) AS registry_without_metadata
FROM crypto_pipeline.coin_registry WHERE primary_category IS NULL;

SELECT count(*) AS metadata_without_registry
FROM crypto_pipeline.coin_asset_metadata m
LEFT JOIN crypto_pipeline.coin_registry r ON m.coin_id = r.coin_id
WHERE r.coin_id IS NULL;

-- 3. Tier counts 
SELECT coverage_tier, count(*) AS coins
FROM crypto_pipeline.coin_registry GROUP BY coverage_tier ORDER BY coverage_tier;

-- 4. Ranking flag 
SELECT in_market_rankings, count(*) AS coins
FROM crypto_pipeline.coin_registry GROUP BY in_market_rankings;

-- 5. Pegs 
SELECT peg_asset, count(*) AS coins
FROM crypto_pipeline.coin_registry GROUP BY peg_asset ORDER BY peg_asset;

-- 6. prices_core row count 
SELECT count(*) FROM crypto_pipeline.prices_core;

-- 7. Rankings views return 10 rows and contain no excluded coin 
SELECT count(*) FROM crypto_pipeline.top_gainers g
JOIN crypto_pipeline.coin_registry r ON g.symbol = r.symbol AND g.name = r.name
WHERE NOT r.in_market_rankings;

-- 8. Sector counts 
SELECT primary_category, count(*) AS coins
FROM crypto_pipeline.coin_registry GROUP BY primary_category ORDER BY coins DESC;