"""Unit tests for the SQL guard. Run from llm/app:  pytest -q"""
import logging

import pytest

from guard import DEFAULT_LIMIT, MAX_LIMIT, MAX_SQL_CHARS, check_sql

ACCEPTED = [
    "SELECT symbol, coverage FROM coin_registry WHERE coverage_tier = 'core'",
    "SELECT * FROM crypto_pipeline.latest_snapshot",
    "SELECT * FROM awsdatacatalog.crypto_pipeline.prices_core",
    "select * from COIN_REGISTRY",
    'SELECT * FROM "coin_registry"',
    "SELECT 1",
    "SELECT 1 FROM run_stats;",
    "SELECT 'a;b' AS x FROM run_stats",
    "SELECT 1 FROM run_stats -- ; DROP TABLE x",
    "SELECT 1 FROM run_stats /* ; DROP TABLE x */",
    "SELECT r.name FROM coin_registry r JOIN latest_snapshot s ON r.coin_id = s.id",
    "SELECT max_by(symbol, snapshot_ts) FROM crypto_hourly_records GROUP BY id",
    "SELECT symbol FROM top_gainers UNION ALL SELECT symbol FROM top_losers",
    "SELECT * FROM prices_core WHERE snapshot_ts = (SELECT latest_run FROM run_stats)",
    (
        "SELECT coin_id, avg(current_price) OVER (PARTITION BY coin_id) FROM prices_core "
        "WHERE snapshot_ts >= (SELECT latest_run FROM run_stats) - INTERVAL '24' HOUR"
    ),
    "WITH s AS (SELECT * FROM latest_snapshot) SELECT name FROM s",
    (
        "WITH a AS (SELECT * FROM coin_registry), "
        "b AS (SELECT * FROM a WHERE in_market_rankings) SELECT count(*) FROM b"
    ),
    "WITH coin_asset_metadata AS (SELECT 1 AS a) SELECT a FROM coin_asset_metadata",
    # UNNEST is not a table function in sqlglot's tree and reads no data, so it is allowed.
    "SELECT * FROM unnest(ARRAY[1, 2]) AS t(x)",
    # Typical analytical questions, using the real column names (prices_core has coin_id;
    # the base table crypto_hourly_records has id). The guard checks relations, not columns.
    "SELECT COUNT(*) FROM crypto_hourly_records",
    "SELECT symbol, COUNT(*) FROM crypto_hourly_records GROUP BY symbol",
    "SELECT * FROM prices_core WHERE current_price > 100 ORDER BY current_price DESC LIMIT 10",
    "SELECT * FROM coin_registry WHERE is_active = true",
    (
        "SELECT c.coin_id, c.symbol, p.current_price "
        "FROM coin_registry c JOIN prices_core p ON c.coin_id = p.coin_id"
    ),
    (
        "WITH active AS (SELECT * FROM coin_registry WHERE is_active = true), "
        "ranked AS (SELECT * FROM active WHERE coverage_tier = 'core') SELECT * FROM ranked"
    ),
    (
        "SELECT id, snapshot_ts, "
        "ROW_NUMBER() OVER (PARTITION BY id ORDER BY snapshot_ts DESC) AS rn "
        "FROM crypto_hourly_records"
    ),
    (
        "SELECT symbol, CASE WHEN coverage_tier = 'core' THEN 'core' ELSE 'other' END AS grp "
        "FROM coin_registry"
    ),
]


@pytest.mark.parametrize("sql", ACCEPTED)
def test_accepts_valid_queries(sql):
    result = check_sql(sql)
    assert result.ok, result.reason
    assert result.code is None
    assert ";" not in result.sql.replace("'a;b'", "")  # one statement, no comments


@pytest.mark.parametrize("sql", ACCEPTED)
def test_normalised_sql_is_stable(sql):
    first = check_sql(sql)
    second = check_sql(first.sql)
    assert second.ok and second.sql == first.sql and not second.added_limit


def test_adds_limit_when_missing():
    result = check_sql("SELECT * FROM coin_registry")
    assert result.ok and result.added_limit
    assert result.sql.upper().endswith(f"LIMIT {DEFAULT_LIMIT}")


def test_adds_limit_to_set_operation():
    result = check_sql("SELECT symbol FROM top_gainers UNION ALL SELECT symbol FROM top_losers")
    assert result.ok and result.added_limit
    assert result.sql.upper().endswith(f"LIMIT {DEFAULT_LIMIT}")


def test_keeps_existing_limit():
    result = check_sql("SELECT * FROM coin_registry LIMIT 5")
    assert result.ok and not result.added_limit
    assert result.sql.upper().endswith("LIMIT 5")


def test_limit_at_cap_is_allowed():
    assert check_sql(f"SELECT * FROM coin_registry LIMIT {MAX_LIMIT}").ok


def test_inner_limit_does_not_count_as_outer_limit():
    result = check_sql("SELECT * FROM (SELECT * FROM coin_registry LIMIT 5) t")
    assert result.ok and result.added_limit


def test_reports_relations_read():
    result = check_sql("SELECT * FROM coin_registry r JOIN crypto_pipeline.run_stats s ON 1 = 1")
    assert result.relations == ("crypto_pipeline.coin_registry", "crypto_pipeline.run_stats")


REJECTED = [
    # (sql, expected code or tuple of acceptable codes)
    ("", "EMPTY"),
    ("   \n ", "EMPTY"),
    (";", "EMPTY"),
    (None, "EMPTY"),
    ("SELEC * FROM coin_registry", "PARSE_ERROR"),
    ("UNLOAD (SELECT 1) TO 's3://bucket/prefix/'", "PARSE_ERROR"),
    ("MSCK REPAIR TABLE crypto_hourly_records", "PARSE_ERROR"),
    ("SELECT 1; SELECT 2", "MULTIPLE_STATEMENTS"),
    ("SELECT 1 FROM run_stats; DROP TABLE crypto_hourly_records", "MULTIPLE_STATEMENTS"),
    ("DROP TABLE crypto_hourly_records", "NOT_SELECT"),
    ("DELETE FROM crypto_hourly_records", "NOT_SELECT"),
    ("INSERT INTO crypto_hourly_records SELECT * FROM coin_registry", "NOT_SELECT"),
    ("UPDATE coin_registry SET name = 'x'", "NOT_SELECT"),
    ("CREATE VIEW v AS SELECT 1", "NOT_SELECT"),
    ("CREATE TABLE t AS SELECT * FROM coin_registry", "NOT_SELECT"),
    ("ALTER TABLE coin_registry ADD COLUMNS (x int)", ("NOT_SELECT", "PARSE_ERROR")),
    ("SHOW TABLES", "NOT_SELECT"),
    ("DESCRIBE coin_registry", "NOT_SELECT"),
    ("EXPLAIN SELECT 1", "NOT_SELECT"),
    ("SET SESSION query_max_run_time = '1d'", ("NOT_SELECT", "PARSE_ERROR")),
    ("USE crypto_pipeline", ("NOT_SELECT", "PARSE_ERROR")),
    ("SELECT * FROM coin_asset_metadata", "DISALLOWED_RELATION"),
    ("SELECT * FROM information_schema.tables", "DISALLOWED_RELATION"),
    ("SELECT * FROM other_db.coin_registry", "DISALLOWED_RELATION"),
    ("SELECT * FROM somecatalog.crypto_pipeline.coin_registry", "DISALLOWED_RELATION"),
    ('SELECT * FROM "crypto_hourly_records$partitions"', "DISALLOWED_RELATION"),
    ("SELECT * FROM coin_registry JOIN coin_asset_metadata USING (coin_id)", "DISALLOWED_RELATION"),
    ("SELECT * FROM (SELECT * FROM raw_data) t", "DISALLOWED_RELATION"),
    ("SELECT * FROM run_stats WHERE total_runs > (SELECT count(*) FROM coin_asset_metadata)",
     "DISALLOWED_RELATION"),
    ("WITH x AS (SELECT * FROM coin_asset_metadata) SELECT * FROM x", "DISALLOWED_RELATION"),
    (  # an earlier CTE cannot see a later one, so this names the real (forbidden) table
        "WITH a AS (SELECT * FROM coin_asset_metadata), "
        "coin_asset_metadata AS (SELECT 1 AS n) SELECT * FROM a",
        "DISALLOWED_RELATION",
    ),
    (  # a qualified name is never a CTE reference
        "WITH coin_asset_metadata AS (SELECT 1 AS a) "
        "SELECT * FROM crypto_pipeline.coin_asset_metadata",
        "DISALLOWED_RELATION",
    ),
    (  # nested WITH could shadow a real table name in another scope
        "SELECT * FROM coin_asset_metadata, (WITH coin_asset_metadata AS (SELECT 1 AS a) "
        "SELECT a FROM coin_asset_metadata) t",
        "NESTED_CTE",
    ),
    (
        "WITH RECURSIVE r AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM r WHERE n < 5) "
        "SELECT * FROM r",
        "RECURSIVE_CTE",
    ),
    ("SELECT * FROM some_func(1)", "TABLE_FUNCTION"),
    ('SELECT "$path" FROM crypto_hourly_records', "HIDDEN_COLUMN"),
    ('SELECT "$file_modified_time" FROM crypto_hourly_records', "HIDDEN_COLUMN"),
    ('SELECT count(DISTINCT "$path") FROM crypto_hourly_records', "HIDDEN_COLUMN"),
    ("SELECT * FROM run_stats WHERE total_runs = ?", "FORBIDDEN_NODE"),
    ("SELECT * FROM coin_registry LIMIT 100000", "LIMIT_TOO_LARGE"),
    (f"SELECT * FROM coin_registry LIMIT {MAX_LIMIT + 1}", "LIMIT_TOO_LARGE"),
    ("SELECT * FROM coin_registry LIMIT (SELECT 5)", "UNSUPPORTED_LIMIT"),
    ("SELECT " + ", ".join(["1"] * 3000), "TOO_LONG"),
    ("SELECT * FROM information_schema.columns", "DISALLOWED_RELATION"),
    ("SELECT * FROM system.runtime.queries", "DISALLOWED_RELATION"),
    ("SELECT * FROM default.coin_registry", "DISALLOWED_RELATION"),
    ('SELECT "$bucket" FROM crypto_hourly_records', "HIDDEN_COLUMN"),
    ('SELECT "$partition" FROM crypto_hourly_records', "HIDDEN_COLUMN"),
    ("SELECT 1 FROM run_stats; /* comment */ SELECT 2", "MULTIPLE_STATEMENTS"),
    ("WITH RECURSIVE x AS (SELECT 1) SELECT * FROM x", "RECURSIVE_CTE"),
    ("SELECT * FROM coin_registry LIMIT -1", "UNSUPPORTED_LIMIT"),
    ("SELECT * FROM coin_registry LIMIT 1.5", "UNSUPPORTED_LIMIT"),
    ("SELECT * FROM coin_registry LIMIT 1 + 2", "UNSUPPORTED_LIMIT"),
    ("SELECT * FROM coin_registry c LEFT JOIN raw_data r ON c.coin_id = r.id", "DISALLOWED_RELATION"),
    ("WITH x AS (SELECT * FROM raw_data) SELECT * FROM x", "DISALLOWED_RELATION"),
    (
        "SELECT * FROM coin_registry WHERE coin_id IN "
        "(SELECT id FROM (SELECT id FROM raw_data) x)",
        "DISALLOWED_RELATION",
    ),
]


@pytest.mark.parametrize("sql,expected", REJECTED)
def test_rejects_unsafe_queries(sql, expected):
    result = check_sql(sql)
    codes = (expected,) if isinstance(expected, str) else expected
    assert not result.ok, f"should have been rejected: {sql!r}"
    assert result.code in codes, (result.code, result.reason)
    assert result.sql is None
    assert result.reason


def test_rejection_is_logged(caplog):
    with caplog.at_level(logging.WARNING, logger="sql_guard"):
        check_sql("DROP TABLE crypto_hourly_records")
    assert any("guard_reject" in r.message and "NOT_SELECT" in r.message for r in caplog.records)


def test_accepted_queries_are_not_logged_as_rejections(caplog):
    with caplog.at_level(logging.WARNING, logger="sql_guard"):
        check_sql("SELECT * FROM coin_registry")
    assert not caplog.records


def test_max_sql_length_boundary():
    padding = "SELECT 1 FROM run_stats WHERE 1 = 1 " + "AND 1 = 1 " * 100
    assert len(padding) < MAX_SQL_CHARS
    assert check_sql(padding).ok