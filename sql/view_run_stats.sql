CREATE OR REPLACE VIEW crypto_pipeline.run_stats AS
SELECT count(DISTINCT snapshot_ts) AS total_runs,
       min(snapshot_ts) AS first_run,
       max(snapshot_ts) AS latest_run
FROM crypto_pipeline.crypto_hourly_records;