"""llm.py - everything about the AI model. Every prompt lives in this file,
so you can read them, change them, and see how the answers change.

The model runs locally through Ollama (http://localhost:11434), so no data
leaves this computer. The model only ever writes TEXT (SQL, questions,
explanations). DuckDB (engine.py) does the real calculation on your data.

Jobs:
  warm_up()            load the model into memory in the background (faster first answer)
  profile()            what kind of data is this, and what topics can I explore?
  suggest_questions()  5 good questions for the topic the user picked
  answer()             question -> SQL -> run it (one fix if it errors, one fix if it averages by mistake)
  explain_sql()        the SQL in plain English (only when the user asks)
  decision_insights()  2-3 decisions with why / impact / what to check
  describe_table()     what each column of one table means (the data dictionary)
  overview()           a short "what is this data about" text
"""
import json
import os
import re
import threading

import duckdb
import requests

import engine

CONFIG = {
    "url": os.environ.get("OLLAMA_URL", "http://localhost:11434"),
    "model": os.environ.get("OLLAMA_MODEL", "qwen2.5-coder:3b"),
    # Context window. 8192 fits a few tables. Use 4096 on a computer with little RAM.
    "ctx": int(os.environ.get("OLLAMA_CTX", "8192")),
}


def configure(url, model):
    CONFIG["url"] = url.strip() or CONFIG["url"]
    CONFIG["model"] = model.strip() or CONFIG["model"]


# ----------------------------------------------------------------------------
# Talking to Ollama
# ----------------------------------------------------------------------------
def chat(system, user, as_json=False, max_tokens=None):
    options = {"temperature": 0, "num_ctx": CONFIG["ctx"]}
    if max_tokens:
        options["num_predict"] = max_tokens  # stop the model from rambling: shorter replies are faster
    body = {
        "model": CONFIG["model"],
        "stream": False,
        "keep_alive": "30m",  # keep the model in memory so later questions are fast
        "options": options,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if as_json:
        body["format"] = "json"  # Ollama forces valid JSON
    r = requests.post(CONFIG["url"].rstrip("/") + "/api/chat", json=body, timeout=300)
    r.raise_for_status()
    return r.json()["message"]["content"]


def warm_up():
    """Load the model into memory in the background, so the first real question is not slow.
    The first request after starting Ollama has to read ~2 GB from disk; doing it early hides that wait.
    Uses the same num_ctx as chat(), otherwise Ollama would reload the model for the real request."""
    def _load():
        try:
            requests.post(
                CONFIG["url"].rstrip("/") + "/api/generate",
                json={"model": CONFIG["model"], "keep_alive": "30m", "options": {"num_ctx": CONFIG["ctx"]}},
                timeout=300,
            )
        except Exception:
            pass  # Ollama not running yet: nothing to do, the real request will show a clear message

    threading.Thread(target=_load, daemon=True).start()


def parse_json(text):
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise ValueError("The model's reply was not valid JSON.")
        return json.loads(m.group(0))


def _rules_block(rules):
    rules = (rules or "").strip()
    return f"BUSINESS RULES (always follow these exactly):\n{rules}\n\n" if rules else ""


def compact_schema(con):
    """Table and column names only (no sample rows). Short, so profiling the data is fast."""
    lines = []
    for t, n, cols in engine.describe_tables(con):
        lines.append(f"TABLE {t} ({n} rows): " + ", ".join(f"{c} {ty}" for c, ty in cols[:60]))
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# 1. What is this data? Which topics can the user explore?
# ----------------------------------------------------------------------------
PROFILE_SYSTEM = "You are a data profiler. You look at table descriptions and say what kind of data they are. Reply with JSON only."


def profile(schema, rules="", table_names=()):
    user = (
        f"A person uploaded these tables:\n\n{schema}\n\n{_rules_block(rules)}"
        "Return a JSON object with exactly these keys:\n"
        '"domain": a short label for the kind of data, for example "Retail sales and finance", "Hospital patient records" or "HR and payroll".\n'
        '"summary": two plain sentences saying what this data contains, written for a non-technical reader.\n'
        '"categories": a list of 3 or 4 objects like {"name": "...", "description": "..."}. '
        "Keep them broad and simple, in everyday words, like the groups a shopkeeper would use (for example People, Products, Money, Returns, Time). "
        "Do not go deep: no sub-categories, and never more than 4 in total. "
        '"name" is 1 or 2 words. "description" is one short sentence saying which tables or columns it covers. Base them on the real columns.'
    )
    try:
        data = parse_json(chat(PROFILE_SYSTEM, user, as_json=True, max_tokens=600))
        cats = [
            {"name": str(c.get("name", "")).strip(), "description": str(c.get("description", "")).strip()}
            for c in data.get("categories", []) if isinstance(c, dict) and str(c.get("name", "")).strip()
        ][:4]
        if not cats:
            raise ValueError("no categories")
        return {"domain": str(data.get("domain", "Your data")), "summary": str(data.get("summary", "")), "categories": cats}
    except ValueError:
        # Fallback: one topic per table, so the screen still works.
        cats = [{"name": t.replace("_", " ").title(), "description": f"Questions about the {t} table."}
                for t in table_names][:4]
        return {"domain": "Your data", "summary": "", "categories": cats}


# ----------------------------------------------------------------------------
# 2. Suggested questions for one topic
# ----------------------------------------------------------------------------
SUGGEST_SYSTEM = "You suggest useful questions that a person could ask about their data. Reply with JSON only."


def suggest_questions(schema, category, description, rules=""):
    user = (
        f"Tables:\n\n{schema}\n\n{_rules_block(rules)}"
        f'The person wants to explore the topic "{category}" ({description}).\n'
        "Write 5 questions in plain English that can be answered using ONLY the tables and columns above.\n"
        "- Each question is short, specific, and useful for a business decision.\n"
        "- Mix simple questions (totals, counts) with richer ones (comparisons, top N, trends over time).\n"
        "- Use real column meanings and real dates inside the ranges shown. Never use words like today, last month or this year.\n"
        'Return JSON: {"questions": ["...", "...", "...", "...", "..."]}'
    )
    data = parse_json(chat(SUGGEST_SYSTEM, user, as_json=True, max_tokens=400))
    qs = [str(q).strip() for q in data.get("questions", []) if str(q).strip()]
    return qs[:5]


# ----------------------------------------------------------------------------
# 3. Question -> SQL -> result
# ----------------------------------------------------------------------------
SQL_SYSTEM = (
    "You are an expert data analyst who writes DuckDB SQL. "
    "Reply with exactly one SQL query inside a ```sql code block and nothing else."
)

# Words that mean the person wants an average or a ratio. Without them, "revenue" or "total" means SUM.
AVERAGE_WORDS = re.compile(r"\b(avg|average|averages|mean|ratio|percent|percentage|share|rate|proportion|per cent)\b", re.I)
TOTAL_WORDS = re.compile(r"\b(total|totals|sum|revenue|sales|amount|cost|spend|spent|income|profit|expense|expenses)\b", re.I)


def sql_prompt(schema, question, rules="", failed_sql=None, error=None):
    p = (
        "Write one DuckDB SQL query that answers the question using the tables below.\n"
        "Rules:\n"
        "- A single SELECT statement. Window functions and WITH (CTEs) are allowed when they make the query simpler.\n"
        "- Join tables on matching key columns. Qualify columns with table aliases when joining.\n"
        "- 'Total', 'sum', 'revenue', 'sales' and 'amount' mean SUM(). Use AVG() or divide by a COUNT only if the question asks for an average, a ratio, a percentage or a share.\n"
        "- 'For each X' or 'by X' means GROUP BY X. It does not mean an average.\n"
        "- Use short readable aliases and ROUND money to 2 decimals.\n"
        "- Keep it simple enough for a beginner to read.\n\n"
        f"{_rules_block(rules)}TABLES\n{schema}\n\nQUESTION: {question}\n"
    )
    if failed_sql:
        p += f"\nYour previous query had a problem.\nQuery:\n{failed_sql}\nProblem: {error}\nWrite a corrected query.\n"
    return p


def suspicious_math(sql):
    """True if the SQL averages or divides by a count (the usual mistake of small models)."""
    s = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return bool(re.search(r"\bavg\s*\(", s, re.I) or re.search(r"/\s*(?:nullif\s*\(\s*)?count\s*\(", s, re.I))


def wants_total(question):
    """The question talks about totals or money, and does not ask for an average or ratio."""
    return bool(TOTAL_WORDS.search(question)) and not AVERAGE_WORDS.search(question)


def answer(con, question, rules=""):
    """Ask the model for SQL and run it.
    - If the SQL errors, the error is sent back to the model once.
    - If the question asked for a total but the SQL averages or divides by a count, the model is told once and rewrites it."""
    schema = engine.schema_text(con)
    sql = engine.extract_sql(chat(SQL_SYSTEM, sql_prompt(schema, question, rules), max_tokens=600))
    fixed = False
    try:
        df, total, ms = engine.run_query(con, sql)
    except (duckdb.Error, ValueError) as e:
        retry = sql_prompt(schema, question, rules, failed_sql=sql, error=str(e))
        sql = engine.extract_sql(chat(SQL_SYSTEM, retry, max_tokens=600))
        df, total, ms = engine.run_query(con, sql)  # if this fails too, the caller shows the error
        fixed = True
    res = {"sql": sql, "df": df, "total": total, "ms": ms, "fixed": fixed, "note": None, "warning": None}

    if wants_total(question) and suspicious_math(res["sql"]):
        problem = ("It uses AVG() or divides by a count, but the question asks for a total, not an average. "
                   "Use SUM() and do not divide by a count.")
        try:
            sql2 = engine.extract_sql(chat(SQL_SYSTEM, sql_prompt(schema, question, rules, res["sql"], problem), max_tokens=600))
            df2, total2, ms2 = engine.run_query(con, sql2)
            if not suspicious_math(sql2):
                res.update(sql=sql2, df=df2, total=total2, ms=ms2,
                           note="The first query averaged or divided by a count, so the model rewrote it as a total.")
        except (duckdb.Error, ValueError):
            pass  # keep the first result and show the warning below
        if suspicious_math(res["sql"]):
            res["warning"] = ("This query uses an average or divides by a count, but the question did not ask for one. "
                              "Check it, and use Edit SQL or a rule for this question if it is wrong.")
    return res


# ----------------------------------------------------------------------------
# 4. Explain the SQL (only when the user clicks the button)
# ----------------------------------------------------------------------------
EXPLAIN_SYSTEM = "You explain SQL queries to non-technical business people in plain English."


def explain_sql(question, sql):
    user = (
        f"Question that was asked: {question}\n\nSQL query that answered it:\n{sql}\n\n"
        "Explain in 3 to 6 short numbered steps what this query does. "
        "Say which tables are combined, what is filtered out, how any numbers are calculated, "
        "and how the result is sorted or limited. Avoid SQL jargon (say 'combine' instead of 'join'). "
        "Do not repeat the SQL."
    )
    return chat(EXPLAIN_SYSTEM, user, max_tokens=500).strip()


# ----------------------------------------------------------------------------
# 5. Decision insights (only when the user clicks the button)
# ----------------------------------------------------------------------------
ADVISE_SYSTEM = (
    "You are a careful business advisor. You only use the numbers you are given and you never invent figures. "
    "Reply with JSON only."
)


def decision_insights(question, sql, df, total_rows, rules=""):
    preview = df.head(25).to_csv(index=False)
    user = (
        f"{_rules_block(rules)}Question: {question}\n\nSQL used:\n{sql}\n\n"
        f"Result ({total_rows} rows in total, first {min(25, len(df))} shown):\n{preview}\n"
        "Based ONLY on this result, give 2 to 3 decisions the person could consider. For each decision give:\n"
        '"action": what to do, in one sentence.\n'
        '"why": the evidence, quoting numbers from the result.\n'
        '"impact": what is likely to change if they do it. Do not invent figures.\n'
        '"check": one thing to verify before acting.\n'
        'Also give "best_first_step": the single best decision to start with and why, in one sentence.\n'
        'Return JSON: {"decisions": [{"action": "", "why": "", "impact": "", "check": ""}], "best_first_step": ""}'
    )
    data = parse_json(chat(ADVISE_SYSTEM, user, as_json=True, max_tokens=900))
    decisions = [d for d in data.get("decisions", []) if isinstance(d, dict) and d.get("action")][:3]
    if not decisions:
        raise ValueError("The model gave no decisions.")
    return {"decisions": decisions, "best_first_step": str(data.get("best_first_step", ""))}


# ----------------------------------------------------------------------------
# 6. Understanding the data: data dictionary and overview (only when the user clicks)
# ----------------------------------------------------------------------------
def guess_meaning(column):
    """A meaning guessed from the column NAME alone. Used when the model is not available or skipped a column."""
    words = column.replace("_", " ").strip()
    c = column.lower()
    if c in ("id",) or c.endswith("_id") or c.endswith("_code") or c.endswith("_no"):
        return f"Code that identifies the {words.rsplit(' ', 1)[0] or 'row'}."
    if c.endswith(("_date", "_on", "_at")) or c in ("date", "month", "year"):
        return f"The date: {words}."
    if c.endswith("_name") or c == "name":
        return f"The name: {words}."
    if c.endswith(("_pct", "_percent", "_rate")):
        return f"A percentage or rate: {words}."
    if c.endswith(("_amount", "_price", "_cost", "_income", "_salary", "_inr", "_total")):
        return f"An amount of money: {words}."
    return words.capitalize() + "."


DICT_SYSTEM = "You explain the columns of a data table to a beginner, in very simple English. Reply with JSON only."


def describe_table(con, table, domain="", links=(), rules=""):
    """What does each column of one table mean? Returns {"row_meaning": str, "columns": {name: meaning}, "guessed": [names]}.
    The model sees this table's description and sample rows, and the facts about how the tables connect."""
    schema = engine.table_schema_text(con, table)
    names = [c for c, _ in [(r[0], r[1]) for r in con.execute(f'DESCRIBE "{table}"').fetchall()]]
    user = (
        f"{_rules_block(rules)}Kind of data: {domain or 'unknown'}\n"
        f"{schema}\n\n"
        + ("Facts about how the tables connect:\n" + "\n".join(links) + "\n\n" if links else "")
        + "Explain this table to a beginner who has never seen the data.\n"
        '- "row_meaning": finish the sentence "Each row in this table is ..." in one short line (for example "one loan taken by a borrower").\n'
        '- "columns": an object with EVERY column name above as a key. Each value is one short sentence saying what the column means in this data. '
        "Say what the numbers or codes stand for (for example the currency, or what a status value means). "
        "Use only what the table shows. If you are not sure, say so briefly instead of guessing.\n"
        'Return JSON: {"row_meaning": "...", "columns": {"column_name": "meaning"}}'
    )
    row_meaning, cols, guessed = "", {}, []
    try:
        data = parse_json(chat(DICT_SYSTEM, user, as_json=True, max_tokens=120 + 60 * len(names)))
        row_meaning = str(data.get("row_meaning", "")).strip().rstrip(".")
        got = data.get("columns", {})
        if isinstance(got, dict):
            cols = {str(k): str(v).strip() for k, v in got.items() if str(v).strip()}
    except (ValueError, requests.exceptions.RequestException):
        pass  # fall back to guesses from the names, so the dictionary always shows something
    out = {}
    for n in names:
        if n in cols:
            out[n] = cols[n]
        else:
            out[n] = guess_meaning(n)
            guessed.append(n)
    return {"row_meaning": row_meaning, "columns": out, "guessed": guessed}


OVERVIEW_SYSTEM = "You describe a dataset to a beginner in very simple English. You only use the facts you are given. Reply with JSON only."


def overview(schema_compact, domain, summary, links, rules=""):
    """A short, simple 'what is this data about' text. Returns {"about": str, "you_can": [str]}."""
    user = (
        f"{_rules_block(rules)}Kind of data: {domain}\nShort summary: {summary}\n\n"
        f"Tables and columns:\n{schema_compact}\n\n"
        + ("Facts about how the tables connect:\n" + "\n".join(links) + "\n\n" if links else "")
        + "Write for a beginner who has never seen this data.\n"
        '- "about": 3 short sentences. Say what the data is about, what one row in each table stands for, and how the tables connect (use the facts above).\n'
        '- "you_can": 4 short examples of what a person can find out from this data. Each starts with a verb, for example "See which city has the most loans".\n'
        'Return JSON: {"about": "...", "you_can": ["...", "...", "...", "..."]}'
    )
    try:
        data = parse_json(chat(OVERVIEW_SYSTEM, user, as_json=True, max_tokens=450))
        about = str(data.get("about", "")).strip()
        you = [str(x).strip() for x in data.get("you_can", []) if str(x).strip()][:4]
        if about:
            return {"about": about, "you_can": you}
    except (ValueError, requests.exceptions.RequestException):
        pass
    return {"about": summary or "The AI could not describe this data right now. The data dictionary below still lists every column.",
            "you_can": []}
