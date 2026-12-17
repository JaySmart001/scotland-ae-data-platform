"""Proves, on the live SQL Server, that reporter can read marts and nothing else.

    python tools/sqlserver_reporter_check.py

reporter is the login Power BI uses (ADR 0014), so this is what a report
author in the VM could reach. transformer lists every table and view in
the database; reporter then tries each one. The check fails if reporter
can read anything outside marts, can't read something inside it, can
write to marts, or if marts contains a view: every schema is owned by
dbo, so a view in marts over raw would hand reporter raw through
ownership chaining (see infra/sqlserver/init.sql).
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Sequence
from typing import Any

READABLE_SCHEMA = "marts"
# Schemas that must hold at least one object for the check to mean anything
# (staging's models are views, the rest are tables).
EXPECTED_SCHEMAS = ("raw", "audit", "staging", "marts")
PERMISSION_DENIED = "229"  # SQL Server: "The SELECT permission was denied on the object"


def connect(user: str) -> Any:
    import pyodbc

    # TrustServerCertificate only for the local and CI containers (ADR 0013).
    trust = os.environ.get("SQLSERVER_TRUST_SERVER_CERTIFICATE", "no")
    password = os.environ[f"SQLSERVER_{user.upper()}_PASSWORD"]
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={os.environ.get('SQLSERVER_HOST', 'localhost')},{os.environ.get('SQLSERVER_PORT', '1433')};"
        f"DATABASE={os.environ.get('SQLSERVER_DB', 'scotland_ae')};"
        f"UID={user};PWD={password};"
        f"Encrypt=yes;TrustServerCertificate={trust}",
        autocommit=False,
    )


def list_objects(cur: Any) -> list[tuple[str, str, str]]:
    """(schema, name, 'U' or 'V') for every user table and view the caller can see."""
    cur.execute(
        "select s.name, o.name, rtrim(o.type) from sys.objects as o "
        "join sys.schemas as s on s.schema_id = o.schema_id "
        "where o.type in ('U', 'V') and o.is_ms_shipped = 0 order by s.name, o.name"
    )
    return [(str(s), str(n), str(t)) for s, n, t in cur.fetchall()]


def try_sql(cur: Any, sql: str) -> str | None:
    """None if the statement ran, otherwise the SQL Server error text."""
    try:
        cur.execute(sql)
        return None
    except Exception as exc:  # pyodbc.Error, kept generic so tests need no driver
        return str(exc)


def check(
    all_objects: Sequence[tuple[str, str, str]],
    reporter_visible: Sequence[tuple[str, str, str]],
    probe: Callable[[str], str | None],
) -> list[str]:
    problems = []
    for schema in EXPECTED_SCHEMAS:
        if not any(s == schema for s, _, _ in all_objects):
            problems.append(f"nothing in {schema}: build and copy first, or this check proves nothing")

    for schema, name, kind in all_objects:
        if schema == READABLE_SCHEMA and kind == "V":
            problems.append(f"{schema}.{name} is a view, which could expose other schemas to reporter")
        error = probe(f"select top 0 * from [{schema}].[{name}]")
        if schema == READABLE_SCHEMA and error is not None:
            problems.append(f"reporter can't read {schema}.{name}: {error}")
        if schema != READABLE_SCHEMA and error is None:
            problems.append(f"reporter can read {schema}.{name}")
        if schema != READABLE_SCHEMA and error is not None and PERMISSION_DENIED not in error:
            problems.append(f"unexpected error reading {schema}.{name}: {error}")

    expected_visible = sorted(o for o in all_objects if o[0] == READABLE_SCHEMA)
    if sorted(reporter_visible) != expected_visible:
        extra = sorted(set(reporter_visible) - set(expected_visible))
        missing = sorted(set(expected_visible) - set(reporter_visible))
        problems.append(f"reporter's metadata view differs from marts: extra {extra}, missing {missing}")

    marts_tables = [n for s, n, t in all_objects if s == READABLE_SCHEMA and t == "U"]
    if marts_tables:
        writes = {
            "create a table": "create table [marts].[reporter_write_probe] (x int)",
            f"delete from marts.{marts_tables[0]}": f"delete from [marts].[{marts_tables[0]}] where 1 = 0",
        }
        for action, sql in writes.items():
            if probe(sql) is None:
                problems.append(f"reporter can {action}")
    return problems


def main() -> int:
    admin = connect("transformer")
    reporter = connect("reporter")
    try:
        all_objects = list_objects(admin.cursor())
        cur = reporter.cursor()
        visible = list_objects(cur)
        problems = check(all_objects, visible, lambda sql: try_sql(cur, sql))
        # Nothing reporter ran should persist, whatever happened above.
        reporter.rollback()
    finally:
        reporter.close()
        admin.close()

    marts = sum(1 for s, _, _ in all_objects if s == READABLE_SCHEMA)
    print(f"reporter: checked {len(all_objects)} tables and views, {marts} of them in marts")
    for line in problems:
        print(f"FAIL {line}")
    if not problems:
        print("reporter reads every marts table, nothing outside marts, and can't write")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
