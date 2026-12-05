# Crypto Data Pipeline on AWS

An hourly serverless ETL pipeline that snapshots the top 250 cryptocurrencies by market cap from CoinGecko, stores them as Parquet on S3, and makes them queryable through Athena. It ran for a month, and the main deliverable is a documented cost log of what it takes to run.

> **Status: run complete.** 729 hourly snapshots, 2026-10-28 to 2026-11-27. Ingestion resources (schedule, Lambda, SSM parameter) were torn down on 2026-12-05; the S3 buckets and Athena table are kept for Part 2. The LLM query layer (Part 2) is still to come.

## Architecture

```
CoinGecko API
     │  hourly (EventBridge Scheduler)
     ▼
  Lambda ──► S3 raw/      (untouched API response, JSON)
     │
     └─────► S3 curated/  (cleaned Parquet, partitioned by date)
                   │
                   ▼
            Athena table (partition projection) + views
```

| Component | Purpose |
|---|---|
| EventBridge Scheduler | Triggers the Lambda every hour and passes the scheduled time |
| Lambda (Python) | Fetches one `/coins/markets` page, writes raw JSON and curated Parquet |
| SSM Parameter Store | Holds the CoinGecko API key (SecureString) |
| S3 | `raw/` for the API response, `curated/` for Parquet |
| Athena + Glue | SQL over `curated/` with partition projection, no crawler |

## Design decisions

- **Idempotent writes.** `snapshot_ts` is the scheduled time truncated to the hour, and every S3 key is built from it. A retry or re-run overwrites the same file instead of creating a duplicate.
- **Raw kept next to curated.** The curated Parquet can be rebuilt from `raw/` at any time (the Lambda has a `rebuild_from_raw` maintenance mode, which needs a temporary read policy).
- **Stable Parquet schema.** All numeric columns are cast to `float64` before writing. pandas would otherwise write `int64` or `double` depending on the hour's data, and Athena fails when the same column has different types across files.
- **Partition projection.** The `dt` partition is computed from a date range, so new days appear automatically with no crawler or manual partition registration.
- **Least-privilege IAM.** The Lambda role can only `PutObject` to `raw/*` and `curated/*` and read one SSM parameter.

## Repo layout

```
lambda/        Lambda function code
sql/           Athena table and view definitions
iam/           IAM policy documents (placeholders for account and bucket)
docs/          Cost log, lessons learned, cost exports, screenshots
data-sample/   One curated snapshot for inspecting the schema
```

## Data

Each hourly snapshot has 250 rows (one per coin) with price, market cap, volume, 24h range, supply and all-time high/low fields, plus `snapshot_ts`. The run produced 729 snapshots (about 182,000 rows). Athena views provide the latest snapshot and the top 10 gainers and losers.

## Evidence

![Hourly schedule: rate(1 hours), end date 2026-11-27](docs/screenshots/01-eventbridge/2026-10-29-schedule-config.png)

![729 hourly snapshots, last at 2026-11-27 22:00 UTC](docs/screenshots/04-athena/2026-11-28-final-b1-last-snapshot.png)

More in [`docs/screenshots/`](docs/screenshots/) and [`docs/cost-log.md`](docs/cost-log.md).

## Cost

Full weekly log, method and exports: [`docs/cost-log.md`](docs/cost-log.md).

| Measure | Result |
|---|---|
| Gross usage (2026-10-28 to 2026-11-28) | $0.0167, fully offset by credits (net $0) |
| Cost per 1,000 snapshots | about $0.0229 (includes two test runs, one rebuild and my Athena queries) |
| Cost by service | S3 96.3%, Athena 3.6%, Secrets Manager 0.09%, everything else $0 |
| Lambda | 732 runs, about 1,394 GB-seconds billed, about 3.8 s per run |
| Storage at the end | 223.8 MB (raw 174.3 MB, curated 49.5 MB) |
| Athena scan, benchmark B1 | 1.28 KB at 13 files, 71.90 KB at 729 files |

## What I'd change at larger scale

Cost was not the constraint here: gross usage over the whole run was $0.0167, about 0.01% of the credits. The changes below are about data volume and query speed. None of them is tested.

- **Compact small files.** B1's scan grew linearly with file count, about 0.1 KB per file. Daily Parquet files would cut the per-file overhead.
- **Expire raw data.** `raw/` is 78% of stored bytes and no query reads it. A lifecycle rule after a rebuild window would shrink storage. S3 was 96% of gross cost, but the export doesn't separate storage from requests, so I can't say how much this would save.
- **Cut cold-start time.** Billed time averaged about 3.8 s per run against about 0.9 s in the Duration metric, because init is billed and an hourly schedule means nearly every run is a cold start. A lighter package than pandas might help.
- **Add alerting that works.** The budget alert email stayed unverified, so I checked spend by hand each week. A CloudWatch alarm on Lambda errors and a dead-letter queue would cover failures.
- **Use infrastructure as code,** so the setup is reproducible.

## Reproducing this

> The files in `iam/` and `sql/create_table.sql` are templates. Replace
> `<DATA_BUCKET>`, `<ACCOUNT_ID>` and `<REGION>` with your own values before
> using them. IAM and Athena will reject them with the angle brackets left in.

1. Create an S3 bucket with Block Public Access on, and a second bucket for Athena results.
2. Store a CoinGecko Demo API key in SSM Parameter Store as a SecureString.
3. Create the Lambda (Python, 512 MB, 60 s timeout) with the AWS SDK for pandas layer, using the policy in `iam/`.
4. Set the environment variables `BUCKET` and `SSM_PARAM_NAME`.
5. Create an EventBridge Scheduler schedule, `rate(1 hours)`, with the payload `{"scheduled_time": "<aws.scheduler.scheduled-time>"}`.
6. Create an Athena workgroup with the results bucket as its output location, then run the SQL in `sql/` to create the table and views.

## Attribution

Market data provided by [CoinGecko](https://www.coingecko.com).

## License

MIT, see [LICENSE](LICENSE). The license covers the code only, not the CoinGecko data.# Crypto Data Pipeline on AWS

An hourly serverless ETL pipeline that snapshots the top 250 cryptocurrencies by market cap from CoinGecko, stores them as Parquet on S3, and makes them queryable through Athena. It ran for a month, and the main deliverable is a documented cost log of what it takes to run.

> **Status: run complete.** 729 hourly snapshots, 2026-10-28 to 2026-11-27. The LLM query layer (Part 2) is still to come.

## Architecture

```
CoinGecko API
     │  hourly (EventBridge Scheduler)
     ▼
  Lambda ──► S3 raw/      (untouched API response, JSON)
     │
     └─────► S3 curated/  (cleaned Parquet, partitioned by date)
                   │
                   ▼
            Athena table (partition projection) + views
```

| Component | Purpose |
|---|---|
| EventBridge Scheduler | Triggers the Lambda every hour and passes the scheduled time |
| Lambda (Python) | Fetches one `/coins/markets` page, writes raw JSON and curated Parquet |
| SSM Parameter Store | Holds the CoinGecko API key (SecureString) |
| S3 | `raw/` for the API response, `curated/` for Parquet |
| Athena + Glue | SQL over `curated/` with partition projection, no crawler |

## Design decisions

- **Idempotent writes.** `snapshot_ts` is the scheduled time truncated to the hour, and every S3 key is built from it. A retry or re-run overwrites the same file instead of creating a duplicate.
- **Raw kept next to curated.** The curated Parquet can be rebuilt from `raw/` at any time (the Lambda has a `rebuild_from_raw` maintenance mode, which needs a temporary read policy).
- **Stable Parquet schema.** All numeric columns are cast to `float64` before writing. pandas would otherwise write `int64` or `double` depending on the hour's data, and Athena fails when the same column has different types across files.
- **Partition projection.** The `dt` partition is computed from a date range, so new days appear automatically with no crawler or manual partition registration.
- **Least-privilege IAM.** The Lambda role can only `PutObject` to `raw/*` and `curated/*` and read one SSM parameter.

## Repo layout

```
lambda/        Lambda function code
sql/           Athena table and view definitions
iam/           IAM policy documents (placeholders for account and bucket)
docs/          Cost log, lessons learned, cost exports, screenshots
data-sample/   One curated snapshot for inspecting the schema
```

## Data

Each hourly snapshot has 250 rows (one per coin) with price, market cap, volume, 24h range, supply and all-time high/low fields, plus `snapshot_ts`. The run produced 729 snapshots (about 182,000 rows). Athena views provide the latest snapshot and the top 10 gainers and losers.

## Evidence

![Hourly schedule: rate(1 hours), end date 2026-11-27](docs/screenshots/01-eventbridge/2026-10-29-schedule-config.png)

![729 hourly snapshots, last at 2026-11-27 22:00 UTC](docs/screenshots/04-athena/2026-11-28-final-b1-last-snapshot.png)

More in [`docs/screenshots/`](docs/screenshots/) and [`docs/cost-log.md`](docs/cost-log.md).

## Cost

Full weekly log, method and exports: [`docs/cost-log.md`](docs/cost-log.md).

| Measure | Result |
|---|---|
| Gross usage (2026-10-28 to 2026-11-28) | $0.0167, fully offset by credits (net $0) |
| Cost per 1,000 snapshots | about $0.0229 (includes two test runs, one rebuild and my Athena queries) |
| Cost by service | S3 96.3%, Athena 3.6%, Secrets Manager 0.09%, everything else $0 |
| Lambda | 732 runs, about 1,394 GB-seconds billed, about 3.8 s per run |
| Storage at the end | 223.8 MB (raw 174.3 MB, curated 49.5 MB) |
| Athena scan, benchmark B1 | 1.28 KB at 13 files, 71.90 KB at 729 files |

## What I'd change at larger scale

Cost was not the constraint here: gross usage over the whole run was $0.0167, about 0.01% of the credits. The changes below are about data volume and query speed. None of them is tested.

- **Compact small files.** B1's scan grew linearly with file count, about 0.1 KB per file. Daily Parquet files would cut the per-file overhead.
- **Expire raw data.** `raw/` is 78% of stored bytes and no query reads it. A lifecycle rule after a rebuild window would shrink storage. S3 was 96% of gross cost, but the export doesn't separate storage from requests, so I can't say how much this would save.
- **Cut cold-start time.** Billed time averaged about 3.8 s per run against about 0.9 s in the Duration metric, because init is billed and an hourly schedule means nearly every run is a cold start. A lighter package than pandas might help.
- **Add error monitoring.** Budget alerts cover spend, not failures. A CloudWatch alarm on Lambda errors and a dead-letter queue would catch failed runs.
- **Use infrastructure as code,** so the setup is reproducible.

## Reproducing this

> The files in `iam/` and `sql/create_table.sql` are templates. Replace
> `<DATA_BUCKET>`, `<ACCOUNT_ID>` and `<REGION>` with your own values before
> using them. IAM and Athena will reject them with the angle brackets left in.

1. Create an S3 bucket with Block Public Access on, and a second bucket for Athena results.
2. Store a CoinGecko Demo API key in SSM Parameter Store as a SecureString.
3. Create the Lambda (Python, 512 MB, 60 s timeout) with the AWS SDK for pandas layer, using the policy in `iam/`.
4. Set the environment variables `BUCKET` and `SSM_PARAM_NAME`.
5. Create an EventBridge Scheduler schedule, `rate(1 hours)`, with the payload `{"scheduled_time": "<aws.scheduler.scheduled-time>"}`.
6. Create an Athena workgroup with the results bucket as its output location, then run the SQL in `sql/` to create the table and views.

## Attribution

Market data provided by [CoinGecko](https://www.coingecko.com).

## License

MIT, see [LICENSE](LICENSE). The license covers the code only, not the CoinGecko data.