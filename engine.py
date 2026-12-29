"""engine.py - everything about the DATA. There is no AI in this file.

What it does:
  1. Turns any uploaded file (CSV, Excel, JSON) into tables inside DuckDB.
  2. Describes those tables (columns, types, value ranges) so the AI can read them.
  3. Runs a SQL query, but only if it is a safe, single SELECT.

DuckDB is a small database that lives inside Python (in memory). It needs no
server, it is very fast, and it supports window functions and WITH queries.
"""
import io
import json
import re
import time
import warnings

import duckdb
import pandas as pd

# Words that must never appear in a generated query (we only allow reading data).
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|copy|pragma|install|"
    r"load|export|import|call|set|truncate|grant|vacuum|checkpoint)\b",
    re.I,
)

ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")          # 2026-01-31
DAY_FIRST_DATE = re.compile(r"^\d{1,2}[/-]\d{1,2}[/-]\d{4}")  # 31/01/2026 (common in India)


# ----------------------------------------------------------------------------
# 1. Loading files
# ----------------------------------------------------------------------------
def clean_name(name, fallback="col"):
    """'Order Date (IST)' -> 'order_date_ist'. SQL-friendly names for tables and columns."""
    n = re.sub(r"[^a-z0-9_]+", "_", str(name).strip().lower()).strip("_")
    if not n:
        n = fallback
    if n[0].isdigit():
        n = "t_" + n
    return n


def connect():
    """A new, empty, private database. Generated SQL can never touch files on this computer."""
    con = duckdb.connect(":memory:")
    con.execute("SET enable_external_access=false")
    return con


def _convert_dates(series):
    """If a text column holds dates, convert it to real dates (so date maths and windows work)."""
    sample = series.dropna().astype(str).str.strip().head(50).tolist()
    if not sample:
        return series
    if all(ISO_DATE.match(s) for s in sample):
        dayfirst = False
    elif all(DAY_FIRST_DATE.match(s) for s in sample):
        dayfirst = True
    else:
        return series
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        parsed = pd.to_datetime(series, errors="coerce", dayfirst=dayfirst)
    # Keep the conversion only if almost every value really was a date.
    if parsed.notna().sum() >= 0.8 * series.notna().sum():
        return parsed
    return series


def _prepare(df):
    """Clean a table: drop empty rows/columns, tidy column names, detect dates."""
    df = df.dropna(how="all").dropna(axis=1, how="all")
    seen, cols = set(), []
    for i, c in enumerate(df.columns):
        base = clean_name(c, f"col_{i + 1}")
        name, k = base, 2
        while name in seen:
            name, k = f"{base}_{k}", k + 1
        seen.add(name)
        cols.append(name)
    df = df.copy()
    df.columns = cols
    for c in df.columns:
        if pd.api.types.is_object_dtype(df[c]) or pd.api.types.is_string_dtype(df[c]):
            df[c] = _convert_dates(df[c])
    return df


def _normalize_datetimes(df):
    """Store every date/time column with microsecond precision (DuckDB's normal TIMESTAMP).
    Newer pandas can hand over seconds, milliseconds or nanoseconds. DuckDB then keeps them as
    TIMESTAMP_S / TIMESTAMP_MS / TIMESTAMP_NS, and some filters such as
    EXTRACT(YEAR FROM col) BETWEEN 2025 AND 2026 silently return no rows."""
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            try:
                s = df[c]
                if getattr(s.dt, "tz", None) is not None:
                    s = s.dt.tz_localize(None)
                df[c] = s.astype("datetime64[us]")
            except (TypeError, ValueError, OverflowError):
                pass
    return df


def _register(con, base_name, df):
    """Create a DuckDB table from a DataFrame. Returns the final table name."""
    df = _normalize_datetimes(df)
    base = clean_name(base_name, "table")
    name, k = base, 2
    existing = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
    while name in existing:
        name, k = f"{base}_{k}", k + 1
    con.register("_upload_df", df)
    con.execute(f'CREATE TABLE "{name}" AS SELECT * FROM _upload_df')
    con.unregister("_upload_df")
    return name


def _read_csv(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    df = pd.read_csv(io.StringIO(text))
    if df.shape[1] == 1:  # probably ; or tab separated
        df = pd.read_csv(io.StringIO(text), sep=None, engine="python")
    return df


def load_file(con, filename, data):
    """Load an uploaded file (as bytes). CSV, TSV, TXT, Excel (.xlsx .xlsm .xls) and JSON.
    Excel and JSON are converted in memory, so nobody has to save a CSV first.
    Each Excel sheet becomes its own table. Returns the list of table names created."""
    stem = re.sub(r"\.[^.]+$", "", filename)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "csv"
    tables = []

    if ext in ("xlsx", "xlsm", "xls"):
        engine_name = "xlrd" if ext == "xls" else "openpyxl"
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, engine=engine_name)
        sheets = {s: _prepare(d) for s, d in sheets.items()}
        sheets = {s: d for s, d in sheets.items() if len(d) and d.shape[1]}
        for sheet, df in sheets.items():
            label = stem if len(sheets) == 1 else f"{stem}_{sheet}"
            tables.append(_register(con, label, df))
    elif ext == "json":
        try:
            df = pd.read_json(io.BytesIO(data))
        except ValueError:
            df = pd.json_normalize(json.loads(data.decode("utf-8-sig")))
        tables.append(_register(con, stem, _prepare(df)))
    else:  # csv, tsv, txt and anything else is read as delimited text
        tables.append(_register(con, stem, _prepare(_read_csv(data))))

    if not tables:
        raise ValueError("The file has no usable data.")
    return tables


# ----------------------------------------------------------------------------
# 2. Describing the data (this is what the AI gets to read, never the full data)
# ----------------------------------------------------------------------------
def describe_tables(con):
    """[(table, row_count, [(column, type), ...]), ...]"""
    out = []
    for (t,) in con.execute("SHOW TABLES").fetchall():
        cols = [(r[0], r[1]) for r in con.execute(f'DESCRIBE "{t}"').fetchall()]
        n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        out.append((t, n, cols))
    return out


def _fmt(v):
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(round(v, 2))
    return str(v)


def _column_note(con, table, col, dtype):
    """A short hint about a column: its date/number range, or its few distinct values."""
    t = dtype.upper()
    n, lo, hi = con.execute(
        f'SELECT COUNT(DISTINCT "{col}"), MIN("{col}"), MAX("{col}") FROM "{table}"'
    ).fetchone()
    if lo is None:
        return ""
    if t.startswith(("DATE", "TIMESTAMP")):
        return f"dates from {str(lo)[:10]} to {str(hi)[:10]}"
    if t.startswith(("BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT", "UBIGINT", "UINTEGER", "DOUBLE", "FLOAT", "DECIMAL")):
        return f"from {_fmt(lo)} to {_fmt(hi)}"
    if t == "VARCHAR" and n <= 12:
        vals = [r[0] for r in con.execute(f'SELECT DISTINCT "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL LIMIT 12').fetchall()]
        return "values: " + ", ".join(str(v) for v in vals)
    return ""


def table_schema_text(con, t):
    """Plain-text description of ONE table: columns, types, ranges, 3 sample rows."""
    n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
    cols = [(r[0], r[1]) for r in con.execute(f'DESCRIBE "{t}"').fetchall()]
    lines = [f"TABLE {t} ({n} rows)"]
    for c, ty in cols[:60]:
        note = _column_note(con, t, c, ty)
        lines.append(f"  - {c}: {ty}" + (f"  ({note})" if note else ""))
    sample = con.execute(f'SELECT * FROM "{t}" LIMIT 3').fetchdf()
    lines.append("  sample rows:")
    lines += ["  " + line for line in sample.to_csv(index=False).strip().splitlines()]
    return "\n".join(lines)


def schema_text(con):
    """Plain-text description of every table: columns, types, ranges, 3 sample rows."""
    return "\n\n".join(table_schema_text(con, t) for t, _n, _c in describe_tables(con))


# ----------------------------------------------------------------------------
# 3. Running SQL safely
# ----------------------------------------------------------------------------
def extract_sql(text):
    """Pull the SQL out of the model's reply (it is usually inside a ```sql block)."""
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
    sql = (m.group(1) if m else text).strip()
    return sql.rstrip(";").strip()


def check_safe(sql):
    """Only a single SELECT (or WITH ... SELECT) is allowed. Raises ValueError otherwise."""
    if not sql:
        raise ValueError("The model returned no SQL.")
    # Ignore text inside quotes and comments when looking for forbidden words.
    stripped = re.sub(r"'(?:[^']|'')*'", "''", sql)
    stripped = re.sub(r"--[^\n]*", " ", stripped)
    stripped = re.sub(r"/\*.*?\*/", " ", stripped, flags=re.S)
    if ";" in stripped:
        raise ValueError("Only a single query is allowed.")
    if not re.match(r"^\s*(select|with)\b", stripped, re.I):
        raise ValueError("Only SELECT queries are allowed.")
    bad = FORBIDDEN.search(stripped)
    if bad:
        raise ValueError(f"The keyword '{bad.group(0)}' is not allowed.")


def run_query(con, sql, max_rows=20000):
    """Run a safe query. Returns (table_to_show, total_rows, milliseconds)."""
    check_safe(sql)
    t0 = time.perf_counter()
    df = con.execute(sql).fetchdf()
    ms = (time.perf_counter() - t0) * 1000
    return df.head(max_rows), len(df), ms


# ----------------------------------------------------------------------------
# 4. Understanding the data: how tables connect, and a column dictionary
# ----------------------------------------------------------------------------
def friendly_type(t):
    """DuckDB's type name in everyday words."""
    u = str(t).upper()
    if u.startswith("TIMESTAMP"):
        return "Date and time"
    if u == "DATE":
        return "Date"
    if u.startswith(("BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT", "UBIGINT", "UINTEGER", "USMALLINT", "UTINYINT")):
        return "Whole number"
    if u.startswith(("DOUBLE", "FLOAT", "DECIMAL", "REAL")):
        return "Decimal number"
    if u == "BOOLEAN":
        return "Yes / No"
    if u == "VARCHAR":
        return "Text"
    return str(t).title()


def _example_values(con, table, col, k=3):
    rows = con.execute(f'SELECT DISTINCT CAST("{col}" AS VARCHAR) FROM "{table}" WHERE "{col}" IS NOT NULL LIMIT {k}').fetchall()
    return ", ".join(str(r[0]) for r in rows)


def dictionary_facts(con, table):
    """For the data dictionary: [{column, type, range}] taken straight from the data (no AI)."""
    out = []
    for c, ty in [(r[0], r[1]) for r in con.execute(f'DESCRIBE "{table}"').fetchall()]:
        note = _column_note(con, table, c, ty)
        if not note:
            ex = _example_values(con, table, c)
            note = f"e.g. {ex}" if ex else ""
        out.append({"column": c, "type": friendly_type(ty), "range": note})
    return out


def _singular(name):
    return name[:-1] if name.endswith("s") and len(name) > 3 else name


def find_links(con):
    """Find the columns that connect two tables: the same column name in both, and unique in at least one.
    The table where it is unique is the 'parent' (one row per key); the other is the 'child'."""
    info = describe_tables(con)
    links = []
    for i, (ta, na, ca) in enumerate(info):
        for tb, nb, cb in info[i + 1:]:
            shared = sorted({c for c, _ in ca} & {c for c, _ in cb})
            for col in shared:
                ua = con.execute(f'SELECT COUNT("{col}"), COUNT(DISTINCT "{col}") FROM "{ta}"').fetchone()
                ub = con.execute(f'SELECT COUNT("{col}"), COUNT(DISTINCT "{col}") FROM "{tb}"').fetchone()
                a_unique = ua[0] > 0 and ua[0] == ua[1]
                b_unique = ub[0] > 0 and ub[0] == ub[1]
                if not (a_unique or b_unique):
                    continue  # a shared label such as 'city' is not a key
                if a_unique and b_unique:
                    parent, child, one_to_one = ta, tb, True
                else:
                    parent, child, one_to_one = (ta, tb, False) if a_unique else (tb, ta, False)
                try:
                    no_child = con.execute(
                        f'SELECT COUNT(*) FROM "{parent}" WHERE "{col}" NOT IN (SELECT "{col}" FROM "{child}" WHERE "{col}" IS NOT NULL)'
                    ).fetchone()[0]
                    orphans = con.execute(
                        f'SELECT COUNT(*) FROM "{child}" WHERE "{col}" IS NOT NULL AND "{col}" NOT IN (SELECT "{col}" FROM "{parent}")'
                    ).fetchone()[0]
                except duckdb.Error:
                    continue  # the two columns have different types, so they are not a real link
                n_parent = next(n for t, n, _ in info if t == parent)
                links.append({"parent": parent, "child": child, "column": col, "one_to_one": one_to_one,
                              "parent_rows": n_parent, "parents_without_child": no_child, "orphan_child_rows": orphans})
    return links


def link_sentences(links):
    """The links in plain English."""
    out = []
    for L in links:
        p, c, col = L["parent"], L["child"], L["column"]
        if L["one_to_one"]:
            out.append(f"{p} and {c} have one row each for every {col}. Use {col} to combine them.")
        else:
            out.append(f"Each row in {c} belongs to one row in {p}, linked by {col}. "
                       f"One {_singular(p)} can have many rows in {c}.")
        if L["parents_without_child"]:
            out.append(f"{L['parents_without_child']} of the {L['parent_rows']} rows in {p} have no row in {c}. "
                       f"If you combine the two tables, these {_singular(p)} rows disappear.")
        if L["orphan_child_rows"]:
            out.append(f"{L['orphan_child_rows']} rows in {c} have a {col} that is not in {p}.")
    return out


# ----------------------------------------------------------------------------
# 5. Changing a column's data type (the user chooses; nothing changes without a click)
# ----------------------------------------------------------------------------
TYPE_OPTIONS = [
    ("text", "Text"),
    ("whole", "Whole number"),
    ("decimal", "Decimal number"),
    ("clean_number", "Number, from text with symbols (removes ₹ , % and letters)"),
    ("date", "Date"),
    ("date_dmy", "Date, from text written day first (31/01/2026)"),
    ("datetime", "Date and time"),
    ("bool", "Yes / No"),
]
TYPE_LABELS = dict(TYPE_OPTIONS)


def _type_expr(key, c):
    """SQL that converts column c to the chosen type. A value that cannot be converted becomes empty (NULL)."""
    v = f"CAST({c} AS VARCHAR)"
    if key == "text":
        return f"CAST({c} AS VARCHAR)"
    if key == "whole":
        return f"CASE WHEN TRY_CAST({c} AS DOUBLE) = FLOOR(TRY_CAST({c} AS DOUBLE)) THEN CAST(TRY_CAST({c} AS DOUBLE) AS BIGINT) END"
    if key == "decimal":
        return f"TRY_CAST({c} AS DOUBLE)"
    if key == "clean_number":
        return f"TRY_CAST(REGEXP_REPLACE({v}, '[^0-9.\\-]', '', 'g') AS DOUBLE)"
    if key == "date":
        return f"TRY_CAST({c} AS DATE)"
    if key == "date_dmy":
        return (f"CAST(COALESCE(TRY_STRPTIME(TRIM({v}), '%d/%m/%Y'), TRY_STRPTIME(TRIM({v}), '%d-%m-%Y')) AS DATE)")
    if key == "datetime":
        return f"TRY_CAST({c} AS TIMESTAMP)"
    if key == "bool":
        return (f"CASE WHEN LOWER(TRIM({v})) IN ('yes','y','true','t','1') THEN TRUE "
                f"WHEN LOWER(TRIM({v})) IN ('no','n','false','f','0') THEN FALSE END")
    raise ValueError(f"Unknown data type choice: {key}")


def _check_column(con, table, column):
    cols = {r[0]: r[1] for r in con.execute(f'DESCRIBE "{table}"').fetchall()}
    if column not in cols:
        raise ValueError(f"The table {table} has no column {column}.")
    return cols[column]


def preview_type_change(con, table, column, key):
    """What would happen if the column were converted? Nothing is changed yet."""
    _check_column(con, table, column)
    expr = _type_expr(key, f'"{column}"')
    try:
        non_null = con.execute(f'SELECT COUNT(*) FROM "{table}" WHERE "{column}" IS NOT NULL').fetchone()[0]
        bad = con.execute(f'SELECT COUNT(*) FROM "{table}" WHERE "{column}" IS NOT NULL AND ({expr}) IS NULL').fetchone()[0]
        bad_values = [str(r[0]) for r in con.execute(
            f'SELECT DISTINCT CAST("{column}" AS VARCHAR) FROM "{table}" WHERE "{column}" IS NOT NULL AND ({expr}) IS NULL LIMIT 5').fetchall()]
        sample = con.execute(
            f'SELECT CAST("{column}" AS VARCHAR) AS before, CAST(({expr}) AS VARCHAR) AS after '
            f'FROM "{table}" WHERE "{column}" IS NOT NULL LIMIT 3').fetchdf()
    except duckdb.Error as e:
        return {"error": str(e)}
    return {"non_null": non_null, "cannot_convert": bad, "bad_values": bad_values, "sample": sample}


def apply_type_change(con, table, column, key):
    """Convert the column. Values that cannot be converted become empty."""
    _check_column(con, table, column)
    expr = _type_expr(key, f'"{column}"')
    tmp = f"_tmp_{table}"
    con.execute(f'DROP TABLE IF EXISTS "{tmp}"')
    con.execute(f'CREATE TABLE "{tmp}" AS SELECT * REPLACE (({expr}) AS "{column}") FROM "{table}"')
    con.execute(f'DROP TABLE "{table}"')
    con.execute(f'ALTER TABLE "{tmp}" RENAME TO "{table}"')


# ----------------------------------------------------------------------------
# 6. Why did a query return no rows? (or fail?) Plain-English answers, no AI involved
# ----------------------------------------------------------------------------
def _arg(node, name):
    """sqlglot renamed some arguments ('from' -> 'from_', 'with' -> 'with_'); accept both."""
    v = node.args.get(name + "_")
    return v if v is not None else node.args.get(name)


def _set_arg(node, name, value):
    key = name + "_" if (name + "_") in type(node).arg_types else name
    node.set(key, value)


def _conjuncts(node):
    """a AND b AND c  ->  [a, b, c]"""
    from sqlglot import exp
    if node is None:
        return []
    if isinstance(node, exp.Paren) and isinstance(node.this, exp.And):
        return _conjuncts(node.this)
    if isinstance(node, exp.And):
        return _conjuncts(node.left) + _conjuncts(node.right)
    return [node]


def _count(con, select, root, conds, with_root):
    """How many rows does this SELECT's FROM + JOINs give, when only the given conditions are applied?"""
    from sqlglot import exp
    q = select.copy()
    q.set("expressions", [exp.Count(this=exp.Star())])
    for k in ("group", "having", "order", "limit", "offset", "qualify", "distinct", "windows"):
        if k in type(q).arg_types:
            q.set(k, None)
    q.set("where", exp.Where(this=exp.and_(*[c.copy() for c in conds])) if conds else None)
    if with_root is not None and select is not root:
        _set_arg(q, "with", with_root.copy())
    return con.execute(q.sql(dialect="duckdb")).fetchone()[0]


def _table_of_column(col, alias_map, con):
    """Which real table does this column belong to?"""
    if col.table:
        return alias_map.get(col.table)
    for t in dict.fromkeys(alias_map.values()):
        try:
            if col.name in {r[0] for r in con.execute(f'DESCRIBE "{t}"').fetchall()}:
                return t
        except duckdb.Error:
            continue
    return None


def _column_hint(con, cond, alias_map, hints):
    """Say what the data really looks like for the column(s) used in a condition."""
    from sqlglot import exp
    lines = []
    literals = [l.name for l in cond.find_all(exp.Literal) if l.is_string]
    seen = set()
    for col in cond.find_all(exp.Column):
        t = _table_of_column(col, alias_map, con)
        if not t or (t, col.name) in seen:
            continue
        seen.add((t, col.name))
        try:
            ty = _check_column(con, t, col.name)
            ft = friendly_type(ty)
            if ty.upper() in ("TIMESTAMP_S", "TIMESTAMP_MS", "TIMESTAMP_NS"):
                lines.append(f"The column {col.name} uses a rarely used date format ({ty}) that filters can mishandle. "
                             "Use Change data type, choose Date and time, and ask again.")
            if ty == "VARCHAR":
                vals = [r[0] for r in con.execute(f'SELECT DISTINCT "{col.name}" FROM "{t}" WHERE "{col.name}" IS NOT NULL ORDER BY 1 LIMIT 15').fetchall()]
                n_distinct = con.execute(f'SELECT COUNT(DISTINCT "{col.name}") FROM "{t}"').fetchone()[0]
                shown = ", ".join(f"'{v}'" for v in vals[:12])
                if literals:
                    for lit in literals:
                        close = [v for v in vals if str(v).strip().lower() == lit.strip().lower() and v != lit]
                        if close:
                            lines.append(f"The condition looks for '{lit}', but the column {col.name} stores '{close[0]}'. Capital letters or spaces make a difference.")
                            hints.append(f"In {t}.{col.name} the exact value is '{close[0]}' (not '{lit}').")
                            break
                    else:
                        if n_distinct <= 15:
                            lines.append(f"The column {col.name} (text) only contains: {shown}.")
                            hints.append(f"The column {t}.{col.name} contains exactly these values: {shown}. Use them exactly as written.")
                        else:
                            lines.append(f"None of the values in {col.name} match {', '.join(repr(l) for l in literals)}. Example values: {shown}.")
                else:
                    lines.append(f"The column {col.name} is stored as text (not as a date or a number). Use Change data type if it should be one.")
                    hints.append(f"The column {t}.{col.name} is stored as text.")
            else:
                lo, hi = con.execute(f'SELECT MIN("{col.name}"), MAX("{col.name}") FROM "{t}"').fetchone()
                if lo is not None:
                    if ft.startswith("Date"):
                        lo, hi = str(lo)[:10], str(hi)[:10]
                        lines.append(f"The column {col.name} ({ft.lower()}) holds values from {lo} to {hi}.")
                        hints.append(f"The column {t}.{col.name} holds dates from {lo} to {hi}.")
                    else:
                        lines.append(f"The column {col.name} ({ft.lower()}) holds values from {_fmt(lo)} to {_fmt(hi)}.")
                        hints.append(f"The column {t}.{col.name} holds values from {_fmt(lo)} to {_fmt(hi)}.")
        except (duckdb.Error, ValueError):
            continue
    return lines


def diagnose_empty(con, sql):
    """The query ran fine but gave no rows. Find out why, and say it in plain English.
    Returns {"title": str, "points": [str], "hint": str}. The hint can be sent back to the AI for a second try."""
    result = {"title": "Why there are no rows", "points": [], "hint": ""}
    try:
        import sqlglot
        from sqlglot import exp
        root = sqlglot.parse_one(sql, read="duckdb")
        if not isinstance(root, exp.Select):
            raise ValueError("not a plain select")
    except Exception:
        result["points"] = ["The query is correct, but no row in your data meets all of its conditions.",
                            "Open the SQL below and check the WHERE part against the real values in the data dictionary."]
        return result

    with_root = _arg(root, "with")
    selects = []
    if with_root is not None:
        selects += [c.this for c in with_root.expressions if isinstance(c.this, exp.Select)]
    selects.append(root)

    hints = []
    try:
        for sel in selects:
            from_ = _arg(sel, "from")
            if from_ is None:
                continue
            conds_node = sel.args.get("where")
            conds = _conjuncts(conds_node.this) if conds_node is not None else []
            if _count(con, sel, root, conds, with_root) > 0:
                continue  # this step still has rows, so the problem is later

            # alias -> real table name for this select
            alias_map = {}
            for t in list(sel.find_all(exp.Table)):
                if t.name:
                    alias_map[t.alias_or_name] = t.name
            base = _count(con, sel, root, [], with_root)
            names = list(dict.fromkeys(alias_map.values()))
            if base == 0:
                empty = []
                for t in names:
                    try:
                        if con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] == 0:
                            empty.append(t)
                    except duckdb.Error:
                        pass
                if empty:
                    result["points"].append(f"The table {', '.join(empty)} has no rows at all.")
                else:
                    for j in sel.args.get("joins") or []:
                        on = j.args.get("on")
                        if isinstance(on, exp.EQ) and isinstance(on.left, exp.Column) and isinstance(on.right, exp.Column):
                            lt, rt = _table_of_column(on.left, alias_map, con), _table_of_column(on.right, alias_map, con)
                            if lt and rt:
                                lv, rv = _example_values(con, lt, on.left.name, 4), _example_values(con, rt, on.right.name, 4)
                                result["points"].append(
                                    f"Combining {lt} and {rt} on {on.left.name} = {on.right.name} finds no matching pairs. "
                                    f"Example values: {lt}.{on.left.name}: {lv}  |  {rt}.{on.right.name}: {rv}.")
                                break
                    else:
                        result["points"].append("Combining the tables gives no rows, so there is nothing to filter.")
                    if not result["points"]:
                        result["points"].append("Combining the tables gives no rows, so there is nothing to filter.")
                break

            result["points"].append(f"Before any filter, the data has {base:,} rows to look at.")
            singles = []
            for c in conds:
                n = _count(con, sel, root, [c], with_root)
                singles.append((c, n))
            zero = [(c, n) for c, n in singles if n == 0]
            if zero:
                for c, _n in zero:
                    result["points"].append(f"This condition alone matches 0 rows: `{c.sql(dialect='duckdb')}`")
                    result["points"] += _column_hint(con, c, alias_map, hints)
            elif conds:
                result["points"].append("Each condition matches some rows on its own, but no row meets all of them together:")
                for c, n in singles:
                    result["points"].append(f"`{c.sql(dialect='duckdb')}` matches {n:,} rows")
                for c, _n in singles:
                    result["points"] += _column_hint(con, c, alias_map, hints)
            break
        else:
            having = root.args.get("having")
            if having is not None:
                result["points"].append(f"Rows were found, but the group filter removed every group: `{having.this.sql(dialect='duckdb')}`")
            else:
                result["points"].append("The query ran correctly, but nothing in your data fits what was asked.")
    except Exception as e:  # never let the explanation itself break the screen
        result["points"].append("The query ran correctly, but no row meets all of its conditions.")
        result["points"].append(f"(Could not check the details: {e})")

    # keep each fact once, in order
    result["points"] = list(dict.fromkeys(result["points"]))
    result["hint"] = " ".join(dict.fromkeys(hints))
    return result


def explain_error(e, con=None):
    """A DuckDB error in plain words, with the real tables or columns to look at."""
    msg = str(e)
    first = msg.splitlines()[0] if msg else ""
    tables = []
    if con is not None:
        try:
            tables = [t for t, _n, _c in describe_tables(con)]
        except duckdb.Error:
            pass
    m = re.search(r'Table with name (\S+) does not exist', msg)
    if m:
        return f"The SQL uses a table called {m.group(1)}, which is not in your data. The tables are: {', '.join(tables) or 'none loaded'}."
    m = re.search(r'Referenced column "([^"]+)" not found', msg) or re.search(r'column "([^"]+)" not found', msg, re.I)
    if m:
        cand = re.search(r"Candidate bindings: (.+)", msg)
        extra = f" Columns that look similar: {cand.group(1).strip()}." if cand else ""
        return f'The SQL uses a column called "{m.group(1)}", which does not exist.{extra} Check the names in the data dictionary.'
    if "must appear in the GROUP BY" in msg:
        return ("The SQL shows a column that is neither grouped nor added up. "
                "Every plain column in the result must also be in GROUP BY, or be inside SUM, COUNT or AVG.")
    if "Conversion Error" in msg:
        return ("A value could not be converted, for example text into a number or a date. "
                "Use Change data type on that column, then ask again.")
    if "Parser Error" in msg or "syntax error" in msg.lower():
        return "The SQL has a typing mistake and could not be read. Try again, or fix it with Edit SQL."
    if "Binder Error" in msg and "No function matches" in msg:
        return ("The SQL uses a function on the wrong kind of column, for example a date function on text. "
                "Check the column types in the data dictionary, or use Change data type.")
    return first
