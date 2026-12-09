"""SQL guard for the text-to-SQL layer.

The model proposes SQL; this module decides whether it may run. It never
repairs a query: a query is either accepted (optionally with a LIMIT added)
or rejected with a reason code, and every rejection is logged.

What the guard enforces:
  * exactly one statement, and it is a SELECT (CTEs and set operations allowed)
  * every real table is on the allow-list (see ALLOWED_RELATIONS)
  * no hidden Hive columns such as "$path", which expose S3 locations
  * no table functions, placeholders, SELECT ... INTO or recursive CTEs
  * CTEs only at the top of the query, so name resolution is unambiguous
  * a LIMIT: added if missing, rejected if above MAX_LIMIT

What it does NOT enforce (IAM and the Athena workgroup do that): read-only
access, no access to raw/, and the per-query scan limit. The allow-list is a
guard rail, not a security boundary.

The SQL that is returned for execution is regenerated from the parsed tree,
so what was validated is exactly what runs.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

logger = logging.getLogger("sql_guard")

DIALECT = "trino"  # Athena engine v3 is Trino-based
CATALOG = "awsdatacatalog"
SCHEMA = "crypto_pipeline"
ALLOWED_RELATIONS = frozenset(
    {
        "coin_registry",
        "crypto_hourly_records",
        "latest_snapshot",
        "prices_core",
        "run_stats",
        "top_gainers",
        "top_losers",
    }
)
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
MAX_SQL_CHARS = 5000

_FORBIDDEN_NODES = tuple(
    getattr(exp, name)
    for name in ("Into", "Placeholder", "Parameter", "SessionParameter", "Command")
    if hasattr(exp, name)
)
_SET_OPERATIONS = (exp.Union, exp.Intersect, exp.Except)


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    sql: str | None = None  # SQL to execute; only set when ok
    code: str | None = None  # reject reason code; only set when not ok
    reason: str | None = None  # human-readable reason
    added_limit: bool = False
    relations: tuple[str, ...] = ()  # allow-listed relations the query reads


def _reject(original: object, code: str, reason: str) -> GuardResult:
    text = original if isinstance(original, str) else repr(original)
    logger.warning(
        "guard_reject code=%s reason=%s sql=%s", code, reason, " ".join(text.split())[:300]
    )
    return GuardResult(ok=False, code=code, reason=reason)


def _with_node(node: exp.Expression) -> exp.Expression | None:
    return node.args.get("with_") or node.args.get("with")


def _check_tables(
    scope_root: exp.Expression, visible_ctes: set[str], found: list[str]
) -> tuple[str, str] | None:
    """Check every real table under scope_root. Return (code, reason) or None."""
    for table in scope_root.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            return "TABLE_FUNCTION", f"table functions are not allowed: {table.sql(DIALECT)}"
        name = table.name.lower()
        db = table.db.lower()
        catalog = table.catalog.lower()
        if not db and not catalog and name in visible_ctes:
            continue  # reference to a CTE defined earlier in the same WITH
        if name in ALLOWED_RELATIONS and db in ("", SCHEMA) and catalog in ("", CATALOG):
            found.append(f"{SCHEMA}.{name}")
            continue
        shown = ".".join(p for p in (table.catalog, table.db, table.name) if p)
        return "DISALLOWED_RELATION", f"relation not allowed: {shown}"
    return None


def check_sql(sql: object) -> GuardResult:
    """Validate model-written SQL. Returns a GuardResult; never raises."""
    if not isinstance(sql, str) or not sql.strip():
        return _reject(sql, "EMPTY", "no SQL provided")
    if len(sql) > MAX_SQL_CHARS:
        return _reject(sql, "TOO_LONG", f"SQL is longer than {MAX_SQL_CHARS} characters")

    try:
        parsed = sqlglot.parse(sql, read=DIALECT)
    except Exception as exc:  # fail closed on any parser problem, incl. recursion limits
        return _reject(sql, "PARSE_ERROR", f"could not parse SQL: {type(exc).__name__}")

    statements = [s for s in parsed if s is not None]
    if not statements:
        return _reject(sql, "EMPTY", "no SQL statement found")
    if len(statements) > 1:
        return _reject(sql, "MULTIPLE_STATEMENTS", "only one statement is allowed")

    root = statements[0]
    if isinstance(root, exp.Subquery):  # a bare parenthesised query
        extra = {k for k, v in root.args.items() if k != "this" and v}
        if extra:
            return _reject(sql, "NOT_SELECT", "unsupported parenthesised query")
        root = root.this
    if not isinstance(root, (exp.Select, *_SET_OPERATIONS)):
        return _reject(sql, "NOT_SELECT", f"only SELECT is allowed, got {type(root).__name__}")

    for node in root.find_all(*_FORBIDDEN_NODES):
        return _reject(sql, "FORBIDDEN_NODE", f"{type(node).__name__} is not allowed")

    for column in root.find_all(exp.Column):
        if column.name.startswith("$"):
            return _reject(sql, "HIDDEN_COLUMN", f"hidden column not allowed: {column.name}")

    # CTEs: only one WITH, at the top, not recursive.
    root_with = _with_node(root)
    for with_node in root.find_all(exp.With):
        if with_node is not root_with:
            return _reject(sql, "NESTED_CTE", "WITH is only allowed at the top of the query")
    if root_with is not None and root_with.args.get("recursive"):
        return _reject(sql, "RECURSIVE_CTE", "recursive CTEs are not allowed")

    # Relations. A CTE name is only visible to later CTEs and to the main query,
    # so an earlier CTE that names a not-yet-defined CTE is checked as a real table.
    found: list[str] = []
    visible: set[str] = set()
    if root_with is not None:
        for cte in root_with.expressions:
            problem = _check_tables(cte.this, visible, found)
            if problem:
                return _reject(sql, *problem)
            visible.add(cte.alias.lower())
    for table in root.find_all(exp.Table):
        if table.find_ancestor(exp.With) is not None:
            continue  # already checked inside its CTE body
        problem = _check_tables(table, visible, found)
        if problem:
            return _reject(sql, *problem)

    # LIMIT on the outermost query.
    limit = root.args.get("limit")
    added = False
    if limit is None:
        root.limit(DEFAULT_LIMIT, copy=False)
        added = True
    elif isinstance(limit, exp.Limit) and isinstance(limit.expression, exp.Literal) \
            and limit.expression.is_int:
        if int(limit.expression.name) > MAX_LIMIT:
            return _reject(sql, "LIMIT_TOO_LARGE", f"LIMIT above {MAX_LIMIT} is not allowed")
    else:
        return _reject(sql, "UNSUPPORTED_LIMIT", "LIMIT must be a plain integer")

    return GuardResult(
        ok=True,
        sql=root.sql(dialect=DIALECT, comments=False),
        added_limit=added,
        relations=tuple(sorted(set(found))),
    )
