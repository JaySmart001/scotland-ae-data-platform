"""Checks the Power BI model in powerbi/ against the live SQL Server marts.

    python tools/powerbi_model_check.py

Power BI Desktop is Windows-only, so nothing in CI can open the model.
This reads the TMDL as text instead and asks SQL Server, as reporter
(the login Power BI uses), whether every table and column the model
imports exists with a compatible type, and whether every column on the
one side of a relationship is unique. A mart column renamed or retyped
in dbt then fails CI, rather than failing the next refresh in the VM.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFINITION = Path(__file__).resolve().parents[1] / "powerbi" / "ScotlandAE.SemanticModel" / "definition"

# Model data type -> SQL Server types that load into it.
COMPATIBLE = {
    "string": {"nvarchar", "varchar", "nchar", "char"},
    "int64": {"int", "bigint", "smallint", "tinyint", "numeric", "decimal"},
    "double": {"numeric", "decimal", "float", "real"},
    "dateTime": {"date", "datetime2", "datetime", "datetimeoffset"},
    "boolean": {"bit"},
}


@dataclass
class ModelTable:
    name: str
    mart: str
    # model column -> (data type, the mart column it comes from)
    columns: dict[str, tuple[str, str]] = field(default_factory=dict)


def parse_table(text: str) -> ModelTable:
    name = re.search(r"^table (\S+)", text, re.MULTILINE)
    mart = re.search(r'Schema = "marts", Item = "([^"]+)"', text)
    if not name or not mart:
        raise ValueError("table without a marts source")
    # Columns renamed in Power Query: {"mart_name", "model_name"} inside Table.RenameColumns.
    renames: dict[str, str] = {}
    rename_block = re.search(r"Table\.RenameColumns\(.*?\}\)", text, re.DOTALL)
    if rename_block:
        for old, new in re.findall(r'\{"([^"]+)", "([^"]+)"\}', rename_block.group(0)):
            renames[new] = old
    table = ModelTable(name.group(1), mart.group(1))
    for block in re.split(r"\n\tcolumn ", text)[1:]:
        column = block.split("\n", 1)[0].strip()
        data_type = re.search(r"dataType: (\w+)", block)
        source = re.search(r"sourceColumn: (\S+)", block)
        if not data_type or not source:
            raise ValueError(f"{table.name}.{column}: missing dataType or sourceColumn")
        table.columns[column] = (data_type.group(1), renames.get(source.group(1), source.group(1)))
    return table


def parse_model(definition: Path = DEFINITION) -> tuple[list[ModelTable], list[tuple[str, str]]]:
    tables = [parse_table(p.read_text()) for p in sorted((definition / "tables").glob("*.tmdl"))]
    one_sides = re.findall(r"toColumn: (\w+)\.(\w+)", (definition / "relationships.tmdl").read_text())
    return tables, one_sides


def check(
    tables: list[ModelTable],
    one_sides: list[tuple[str, str]],
    mart_columns: dict[tuple[str, str], str],
    duplicates: dict[tuple[str, str], int],
) -> list[str]:
    problems = []
    for table in tables:
        for column, (data_type, source) in table.columns.items():
            sql_type = mart_columns.get((table.mart, source))
            if sql_type is None:
                problems.append(f"{table.name}.{column}: marts.{table.mart}.{source} doesn't exist")
            elif sql_type not in COMPATIBLE[data_type]:
                problems.append(f"{table.name}.{column}: {data_type} in the model, {sql_type} in SQL Server")
    for table_name, column in one_sides:
        count = duplicates.get((table_name, column), 0)
        if count:
            problems.append(
                f"{table_name}.{column} is the one side of a relationship but has {count} duplicates"
            )
    return problems


def main() -> int:
    from tools.sqlserver_reporter_check import connect

    tables, one_sides = parse_model()
    by_name = {t.name: t for t in tables}
    conn = connect("reporter")
    try:
        cur = conn.cursor()
        cur.execute(
            "select table_name, column_name, data_type "
            "from information_schema.columns where table_schema = 'marts'"
        )
        mart_columns = {(str(t), str(c)): str(d) for t, c, d in cur.fetchall()}
        duplicates = {}
        for table_name, column in one_sides:
            table = by_name[table_name]
            source = table.columns[column][1]
            cur.execute(f"select count(*) - count(distinct [{source}]) from [marts].[{table.mart}]")
            row = cur.fetchone()
            duplicates[(table_name, column)] = int(row[0]) if row else 0
    finally:
        conn.close()

    problems = check(tables, one_sides, mart_columns, duplicates)
    columns = sum(len(t.columns) for t in tables)
    print(f"Power BI model: {len(tables)} tables, {columns} columns, {len(one_sides)} relationships")
    for line in problems:
        print(f"FAIL {line}")
    if not problems:
        print("every imported column exists in marts with a compatible type, and every one side is unique")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
