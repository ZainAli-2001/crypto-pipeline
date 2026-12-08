CREATE OR REPLACE VIEW crypto_pipeline.coin_registry AS
WITH c AS (
  SELECT id AS coin_id,
         max_by(symbol, snapshot_ts) AS symbol,
         max_by(name, snapshot_ts) AS name,
         count(DISTINCT snapshot_ts) AS obs,
         min(snapshot_ts) AS first_seen,
         max(snapshot_ts) AS last_seen
  FROM crypto_pipeline.crypto_hourly_records
  GROUP BY id
)
SELECT c.coin_id, c.symbol, c.name, c.obs,
       c.obs * 1.0 / r.total_runs AS coverage,
       c.obs * 1.0 / (date_diff('hour', c.first_seen, r.latest_run) + 1) AS coverage_since_first_seen,
       c.first_seen, c.last_seen,
       (c.last_seen = r.latest_run) AS is_active,
       CASE WHEN c.obs * 1.0 / r.total_runs >= 0.80 THEN 'core'
            WHEN c.obs * 1.0 / r.total_runs < 0.10 THEN 'transient'
            ELSE 'intermittent' END AS coverage_tier,
       m.primary_category,
       m.peg_asset,
       m.in_market_rankings
FROM c
CROSS JOIN crypto_pipeline.run_stats r
LEFT JOIN crypto_pipeline.coin_asset_metadata m ON c.coin_id = m.coin_id;