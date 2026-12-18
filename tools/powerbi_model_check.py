"""Checks the Power BI model in powerbi/ against Power BI's own rules and the live SQL Server marts.

    python tools/powerbi_model_check.py

Power BI Desktop is Windows-only, so nothing in CI can open the model.
Microsoft's Tabular Object Model library parses TMDL, but it accepts
models Desktop then refuses to open: a measure named like a column, for
one. So this reads the TMDL as text and checks two things.

Without a database (lint): names are unique where Power BI requires it,
relationships join existing columns of the same type with no ambiguous
filter paths, the date table has a date key, every column and measure a
DAX expression names exists, measures don't refer to each other in a
cycle, each partition's query returns exactly the model's columns,
model.tmdl lists every table and query, and every measure in the
Formatting folder returns only text literals, which are #RRGGBB colours,
and tests only values the column it tests can hold. Power BI ignores an invalid colour without an
error, and a misspelt status would quietly fall through to the default.

Against SQL Server, as reporter (the login Power BI uses): every
imported column exists with a compatible type, every column on the one
side of a relationship is unique, every value on the many side has a
match, and the date table's key is unique, never null and has no gaps,
which Power BI requires of a marked date table.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SEMANTIC_MODEL = Path(__file__).resolve().parents[1] / "powerbi" / "ScotlandAE.SemanticModel"
DEFINITION = SEMANTIC_MODEL / "definition"
DAX_QUERIES = SEMANTIC_MODEL / "DAXQueries"

# Model data type -> SQL Server types that load into it.
COMPATIBLE = {
    "string": {"nvarchar", "varchar", "nchar", "char"},
    "int64": {"int", "bigint", "smallint", "tinyint", "numeric", "decimal"},
    "double": {"numeric", "decimal", "float", "real"},
    "dateTime": {"date", "datetime2", "datetime", "datetimeoffset"},
    "boolean": {"bit"},
}

NAME = r"'(?:[^']|'')+'|[^\s=']+"

# Measures in this display folder feed "Format style: Field value" in
# conditional formatting, so they must return colours.
FORMATTING_FOLDER = "Formatting"
COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
# The values a text column can hold, where a formatting measure tests them.
# The pipeline's statuses are the ones ingestion/ae_pipeline/audit.py writes,
# and tools/tests/test_powerbi.py fails if the two drift apart.
KNOWN_VALUES = {
    ("mart_pipeline_health", "status"): {"running", "succeeded", "skipped", "failed"},
}


def unquote(name: str) -> str:
    return name[1:-1].replace("''", "'") if name.startswith("'") else name


@dataclass
class Column:
    data_type: str
    source: str  # the column as the partition's query returns it
    mart_column: str  # the column in marts it comes from, before any rename
    is_key: bool = False


@dataclass
class ModelTable:
    name: str
    mart: str
    columns: dict[str, Column] = field(default_factory=dict)
    measures: dict[str, str] = field(default_factory=dict)  # name -> DAX
    measure_folders: dict[str, str] = field(default_factory=dict)  # name -> displayFolder
    query_columns: list[str] = field(default_factory=list)  # what the partition returns
    is_date_table: bool = False


@dataclass
class Relationship:
    name: str
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    both_directions: bool = False
    active: bool = True


@dataclass
class Model:
    tables: list[ModelTable]
    relationships: list[Relationship]
    expressions: list[str]
    ref_tables: list[str]
    query_order: list[str]
    dax_queries: dict[str, str]

    def table(self, name: str) -> ModelTable | None:
        return next((t for t in self.tables if t.name.lower() == name.lower()), None)


def _children(text: str) -> list[list[str]]:
    """Splits a table into its children: blocks starting with exactly one tab."""
    blocks: list[list[str]] = []
    for line in text.splitlines():
        if re.match(r"\t[^\t]", line):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
    return blocks


def _string_list(m_text: str, function: str) -> list[str]:
    match = re.search(function + r"\([^{]*\{(.*?)\}\)", m_text, re.DOTALL)
    return re.findall(r'"([^"]+)"', match.group(1)) if match else []


def parse_table(text: str) -> ModelTable:
    name = re.search(rf"^table ({NAME})", text, re.MULTILINE)
    mart = re.search(r'Schema = "marts", Item = "([^"]+)"', text)
    if not name or not mart:
        raise ValueError("table without a marts source")
    table = ModelTable(unquote(name.group(1)), mart.group(1))
    table.is_date_table = "\n\tdataCategory: Time\n" in text
    # Columns renamed in Power Query: {"mart_name", "model_name"} inside Table.RenameColumns.
    rename_block = re.search(r"Table\.RenameColumns\(.*?\}\)", text, re.DOTALL)
    renames: dict[str, str] = {}
    if rename_block:
        renames = {new: old for old, new in re.findall(r'\{"([^"]+)", "([^"]+)"\}', rename_block.group(0))}
    table.query_columns = _string_list(text, r"Table\.SelectColumns")
    for block in _children(text):
        head = block[0][1:]
        body = "\n".join(block)
        if head.startswith("column "):
            column = unquote(head[len("column ") :].strip())
            data_type = re.search(r"\n\t\tdataType: (\w+)", body)
            source = re.search(r"\n\t\tsourceColumn: (\S+)", body)
            if not data_type or not source:
                raise ValueError(f"{table.name}.{column}: missing dataType or sourceColumn")
            table.columns[column] = Column(
                data_type.group(1),
                source.group(1),
                renames.get(source.group(1), source.group(1)),
                "\n\t\tisKey" in body,
            )
        elif head.startswith("measure "):
            match = re.match(rf"measure ({NAME}) =(.*)", head)
            if not match:
                raise ValueError(f"{table.name}: can't read {head!r}")
            inline = match.group(2).strip()
            # A multi-line expression is indented three tabs; properties are two.
            lines = [line.strip() for line in block[1:] if line.startswith("\t\t\t")]
            table.measures[unquote(match.group(1))] = inline or "\n".join(lines)
            folder = re.search(r"\n\t\tdisplayFolder: (.+)", body)
            if folder:
                table.measure_folders[unquote(match.group(1))] = folder.group(1).strip()
    return table


def parse_relationships(text: str) -> list[Relationship]:
    relationships = []
    for block in re.split(r"\n(?=relationship )", text.strip()):
        name = block.split("\n", 1)[0].split(" ", 1)[1].strip()
        ends = dict(re.findall(r"\t(fromColumn|toColumn): (\w+\.\w+)", block))
        from_table, from_column = ends["fromColumn"].split(".")
        to_table, to_column = ends["toColumn"].split(".")
        relationships.append(
            Relationship(
                name,
                from_table,
                from_column,
                to_table,
                to_column,
                "crossFilteringBehavior: bothDirections" in block,
                "isActive: false" not in block,
            )
        )
    return relationships


def parse_model(definition: Path = DEFINITION, dax_queries: Path = DAX_QUERIES) -> Model:
    model_text = (definition / "model.tmdl").read_text()
    order = re.search(r"annotation PBI_QueryOrder = \[(.*)\]", model_text)
    return Model(
        tables=[parse_table(p.read_text()) for p in sorted((definition / "tables").glob("*.tmdl"))],
        relationships=parse_relationships((definition / "relationships.tmdl").read_text()),
        expressions=re.findall(r"^expression (\w+)", (definition / "expressions.tmdl").read_text(), re.M),
        ref_tables=re.findall(r"^ref table (\S+)", model_text, re.MULTILINE),
        query_order=re.findall(r'"([^"]+)"', order.group(1)) if order else [],
        dax_queries={p.name: p.read_text() for p in sorted(dax_queries.glob("*.dax"))},
    )


# Lint: Power BI's rules that need no data.


def strip_dax(dax: str) -> str:
    """Removes string literals and comments, which can contain brackets."""
    dax = re.sub(r'"(?:[^"]|"")*"', '""', dax)
    dax = re.sub(r"/\*.*?\*/", " ", dax, flags=re.DOTALL)
    return re.sub(r"(//|--).*", "", dax)


def string_literals(dax: str) -> list[str]:
    """The DAX's string literals. Comments are matched too, so a quote inside one is skipped."""
    tokens = re.findall(r'"(?:[^"]|"")*"|//[^\n]*|--[^\n]*|/\*.*?\*/', dax, flags=re.DOTALL)
    return [t[1:-1].replace('""', '"') for t in tokens if t.startswith('"')]


def split_arguments(args: str) -> list[str]:
    """Splits a function's arguments on top-level commas, outside strings and brackets."""
    parts, depth, current, in_string = [], 0, "", False
    for ch in args:
        if ch == '"':
            in_string = not in_string
        elif not in_string and ch in "({[":
            depth += 1
        elif not in_string and ch in ")}]":
            depth -= 1
        elif not in_string and ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
            continue
        current += ch
    return [*parts, current.strip()]


def results_are_text(dax: str) -> bool:
    """True if every value the expression can return is a text literal or an implicit blank.

    Power BI works out a measure's type from its expression, and a measure
    whose results mix text with BLANK() or anything else is a Variant. A
    TMDL dataType on a measure is dropped when the model is saved. Only IF
    and SWITCH whose results are text literals, nested or not, pass, after
    any VAR ... RETURN.
    """
    expr = re.sub(r"(//|--)[^\n]*", "", dax).strip()
    returns = list(re.finditer(r"\bRETURN\b", expr, re.IGNORECASE))
    if re.match(r"VAR\b", expr, re.IGNORECASE):
        if not returns:
            return False
        expr = expr[returns[-1].end() :].strip()
    if re.fullmatch(r'"(?:[^"]|"")*"', expr):
        return True
    call = re.fullmatch(r"(IF|SWITCH)\s*\((.*)\)", expr, re.IGNORECASE | re.DOTALL)
    if not call:
        return False
    args = split_arguments(call.group(2))
    if call.group(1).upper() == "IF":
        results = args[1:]
        if not 1 <= len(results) <= 2:
            return False
    else:
        cases = args[1:]
        results = cases[1::2] + (cases[-1:] if len(cases) % 2 else [])
    return all(results_are_text(r) for r in results)


def _check_formatting(model: Model) -> list[str]:
    problems = []
    for table in model.tables:
        for name, dax in table.measures.items():
            if table.measure_folders.get(name) != FORMATTING_FOLDER:
                continue
            where = f"{table.name}[{name}]"
            if not results_are_text(dax):
                problems.append(
                    f"{where}: every result must be a text literal (an IF or SWITCH with no BLANK() "
                    "result), or Power BI types it Variant and field-value formatting can't use it"
                )
            literals = string_literals(dax)
            colours = [lit for lit in literals if lit.startswith("#")]
            if not colours:
                problems.append(f"{where}: a formatting measure returns no colour")
            for colour in colours:
                if not COLOUR.fullmatch(colour):
                    problems.append(f"{where}: {colour!r} isn't a #RRGGBB colour")
            qualified, _ = references(dax)
            allowed: set[str] = set()
            for t, c in qualified:
                allowed |= KNOWN_VALUES.get((t.lower(), c.lower()), set())
            for value in literals:
                if not value.startswith("#") and value.lower() not in allowed:
                    problems.append(f"{where}: {value!r} isn't a value the columns it tests can hold")
    return problems


def references(dax: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Returns (table, name) for table[name] and 'table'[name], and name for a bare [name]."""
    text = strip_dax(dax)
    qualified = [
        (unquote(t), n.replace("]]", "]"))
        for t, n in re.findall(r"('(?:[^']|'')+'|\b\w+)\[((?:[^\]]|\]\])+)\]", text)
    ]
    bare = [n.replace("]]", "]") for n in re.findall(r"(?<![\w'\]])\[((?:[^\]]|\]\])+)\]", text)]
    return qualified, bare


def _check_references(model: Model, where: str, dax: str, measures: set[str]) -> list[str]:
    problems = []
    qualified, bare = references(dax)
    for table_name, name in qualified:
        table = model.table(table_name)
        if table is None:
            problems.append(f"{where}: {table_name}[{name}] refers to a table that doesn't exist")
        elif name.lower() not in {n.lower() for n in [*table.columns, *table.measures]}:
            problems.append(f"{where}: {table_name}[{name}] doesn't exist")
    for name in bare:
        if name.lower() not in measures:
            problems.append(f"{where}: [{name}] isn't a measure")
    # Names in brackets or quotes can contain anything, so drop them before counting.
    code = re.sub(r"'(?:[^']|'')+'|\[(?:[^\]]|\]\])+\]", "", strip_dax(dax))
    for opening, closing in ("()", "{}"):
        depth = 0
        for char in code:
            depth += (char == opening) - (char == closing)
            if depth < 0:
                break
        if depth:
            problems.append(f"{where}: unbalanced {opening}{closing}")
    return problems


def _cycles(model: Model) -> list[str]:
    graph = {}
    measures = {m.lower(): m for t in model.tables for m in t.measures}

    def is_measure(table_name: str, name: str) -> bool:
        table = model.table(table_name)
        if table is None or name.lower() in {c.lower() for c in table.columns}:
            return False  # a column, or a clash lint reports
        return name.lower() in {m.lower() for m in table.measures}

    for table in model.tables:
        for name, dax in table.measures.items():
            qualified, bare = references(dax)
            used = {n.lower() for n in bare} | {n.lower() for t, n in qualified if is_measure(t, n)}
            graph[name.lower()] = used & measures.keys()
    problems: list[str] = []
    state: dict[str, int] = {}  # 1 visiting, 2 done

    def visit(node: str, path: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            loop = path[path.index(node) :] + [node]
            problems.append(
                "measures refer to each other in a cycle: " + " -> ".join(measures[n] for n in loop)
            )
            return
        state[node] = 1
        for nxt in sorted(graph.get(node, ())):
            visit(nxt, [*path, node])
        state[node] = 2

    for node in sorted(graph):
        visit(node, [])
    return problems


def _ambiguous_paths(model: Model) -> list[str]:
    """Power BI refuses two active filter paths between the same pair of tables."""
    edges: dict[str, list[str]] = {}
    for r in model.relationships:
        if not r.active:
            continue
        edges.setdefault(r.to_table, []).append(r.from_table)  # the one side filters the many side
        if r.both_directions:
            edges.setdefault(r.from_table, []).append(r.to_table)

    def count(node: str, target: str, seen: frozenset[str]) -> int:
        if node == target:
            return 1
        return sum(count(n, target, seen | {n}) for n in edges.get(node, []) if n not in seen)

    names = [t.name for t in model.tables]
    return [
        f"more than one active filter path from {a} to {b}"
        for a in names
        for b in names
        if a != b and count(a, b, frozenset({a})) > 1
    ]


def lint(model: Model) -> list[str]:
    problems = []
    tables = model.tables

    # Names. Power BI compares them case-insensitively.
    for name, n in Counter(t.name.lower() for t in tables).items():
        if n > 1:
            problems.append(f"table name {name!r} is used {n} times")
    for table in tables:
        for name, n in Counter(c.lower() for c in table.columns).items():
            if n > 1:
                problems.append(f"{table.name}: column name {name!r} is used {n} times")
    measure_homes = [(m, t.name) for t in tables for m in t.measures]
    for name, n in Counter(m.lower() for m, _ in measure_homes).items():
        if n > 1:
            problems.append(f"measure name {name!r} is used {n} times")
    columns_by_name: dict[str, list[str]] = {}
    for table in tables:
        for column in table.columns:
            columns_by_name.setdefault(column.lower(), []).append(f"{table.name}[{column}]")
    for measure, home in measure_homes:
        for clash in columns_by_name.get(measure.lower(), []):
            problems.append(f"measure {home}[{measure}] has the same name as the column {clash}")
    for table in tables:
        for name in [table.name, *table.columns, *table.measures]:
            if name != name.strip() or re.search(r"[\x00-\x1f]", name):
                problems.append(
                    f"{table.name}: {name!r} has leading or trailing spaces or a control character"
                )

    # Relationships.
    pairs: Counter[tuple[str, str]] = Counter()
    for r in model.relationships:
        ends: list[Column | None] = []
        for table_name, column_name in ((r.from_table, r.from_column), (r.to_table, r.to_column)):
            end_table = model.table(table_name)
            end = end_table.columns.get(column_name) if end_table else None
            if end is None:
                problems.append(f"relationship {r.name}: {table_name}.{column_name} doesn't exist")
            ends.append(end)
        if ends[0] and ends[1] and ends[0].data_type != ends[1].data_type:
            problems.append(
                f"relationship {r.name}: {ends[0].data_type} to {ends[1].data_type}, the types must match"
            )
        if r.from_table == r.to_table:
            problems.append(f"relationship {r.name} joins {r.from_table} to itself")
        if r.active:
            a, b = sorted((r.from_table, r.to_table))
            pairs[(a, b)] += 1
    for (a, b), n in pairs.items():
        if n > 1:
            problems.append(f"{n} active relationships between {a} and {b}")
    problems += _ambiguous_paths(model)

    # The date table.
    date_tables = [t for t in tables if t.is_date_table]
    if len(date_tables) != 1:
        problems.append(f"{len(date_tables)} tables are marked as the date table, expected 1")
    for table in date_tables:
        keys = [c for c, col in table.columns.items() if col.is_key]
        if len(keys) != 1 or table.columns[keys[0]].data_type != "dateTime":
            problems.append(
                f"{table.name} is the date table but doesn't have exactly one dateTime key column"
            )

    # DAX: every reference resolves, and no measure depends on itself.
    measures = {m.lower() for m, _ in measure_homes}
    for table in tables:
        for name, dax in table.measures.items():
            problems += _check_references(model, f"{table.name}[{name}]", dax, measures)
    for file_name, query in model.dax_queries.items():
        problems += _check_references(model, file_name, query, measures)
    problems += _cycles(model)
    problems += _check_formatting(model)

    # Each partition returns exactly the model's columns.
    for table in tables:
        returned, defined = set(table.query_columns), {c.source for c in table.columns.values()}
        for missing in sorted(defined - returned):
            problems.append(f"{table.name}: sourceColumn {missing} isn't returned by the partition's query")
        for extra in sorted(returned - defined):
            problems.append(f"{table.name}: the partition's query returns {extra}, which has no column")

    # model.tmdl lists every table, and the query order every query.
    if sorted(model.ref_tables) != sorted(t.name for t in tables):
        problems.append("model.tmdl's ref table lines don't match the files in tables/")
    if sorted(model.query_order) != sorted([*model.expressions, *(t.name for t in tables)]):
        problems.append("model.tmdl's PBI_QueryOrder doesn't list exactly the tables and parameters")
    return problems


# Against SQL Server.


def check(
    model: Model,
    mart_columns: dict[tuple[str, str], str],
    duplicates: dict[str, int],
    orphans: dict[str, int],
    date_gaps: dict[str, tuple[int, int, int]],
) -> list[str]:
    """mart_columns: (mart, column) -> SQL type. duplicates and orphans: relationship name -> count.
    date_gaps: date table -> (duplicate dates, null dates, missing days between first and last)."""
    problems = []
    for table in model.tables:
        for name, column in table.columns.items():
            sql_type = mart_columns.get((table.mart, column.mart_column))
            if sql_type is None:
                problems.append(f"{table.name}.{name}: marts.{table.mart}.{column.mart_column} doesn't exist")
            elif sql_type not in COMPATIBLE[column.data_type]:
                problems.append(
                    f"{table.name}.{name}: {column.data_type} in the model, {sql_type} in SQL Server"
                )
    for r in model.relationships:
        if duplicates.get(r.name):
            problems.append(
                f"{r.to_table}.{r.to_column} is the one side of {r.name} "
                f"but has {duplicates[r.name]} duplicates"
            )
        if orphans.get(r.name):
            problems.append(
                f"{r.from_table}.{r.from_column} has {orphans[r.name]} values with no match in "
                f"{r.to_table}.{r.to_column}"
            )
    for table_name, (dupes, nulls, missing) in date_gaps.items():
        if dupes or nulls or missing:
            problems.append(
                f"{table_name} can't be the date table: {dupes} duplicate dates, {nulls} nulls, "
                f"{missing} missing days"
            )
    return problems


def main() -> int:
    from tools.sqlserver_reporter_check import connect

    model = parse_model()
    problems = lint(model)

    def source(table_name: str, column: str) -> tuple[str, str] | None:
        table = model.table(table_name)
        if table is None or column not in table.columns:
            return None  # already reported by lint
        return f"[marts].[{table.mart}]", f"[{table.columns[column].mart_column}]"

    conn = connect("reporter")
    try:
        cur = conn.cursor()
        cur.execute(
            "select table_name, column_name, data_type "
            "from information_schema.columns where table_schema = 'marts'"
        )
        mart_columns = {(str(t), str(c)): str(d) for t, c, d in cur.fetchall()}
        duplicates, orphans = {}, {}
        for r in model.relationships:
            one, many = source(r.to_table, r.to_column), source(r.from_table, r.from_column)
            if one and many:
                (to_table, to_column), (from_table, from_column) = one, many
                cur.execute(f"select count(*) - count(distinct {to_column}) from {to_table}")
                duplicates[r.name] = int(cur.fetchone()[0])
                cur.execute(
                    f"select count(*) from {from_table} f where f.{from_column} is not null "
                    f"and not exists (select 1 from {to_table} t where t.{to_column} = f.{from_column})"
                )
                orphans[r.name] = int(cur.fetchone()[0])
        date_gaps = {}
        for table in model.tables:
            keys = [c for c, col in table.columns.items() if col.is_key]
            if table.is_date_table and len(keys) == 1:
                mart, column = f"[marts].[{table.mart}]", f"[{table.columns[keys[0]].mart_column}]"
                cur.execute(
                    f"select count({column}) - count(distinct {column}), count(*) - count({column}), "
                    f"datediff(day, min({column}), max({column})) + 1 - count(distinct {column}) from {mart}"
                )
                dupes, nulls, missing = cur.fetchone()
                date_gaps[table.name] = (int(dupes), int(nulls), int(missing))
    finally:
        conn.close()

    problems += check(model, mart_columns, duplicates, orphans, date_gaps)
    columns = sum(len(t.columns) for t in model.tables)
    measures = sum(len(t.measures) for t in model.tables)
    print(
        f"Power BI model: {len(model.tables)} tables, {columns} columns, {measures} measures, "
        f"{len(model.relationships)} relationships"
    )
    for line in problems:
        print(f"FAIL {line}")
    if not problems:
        print(
            "names are unique, every DAX reference resolves, relationships and the date table are valid, "
            "and every imported column, key and date matches the marts"
        )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
