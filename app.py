"""app.py - the screen of Querysity. It only handles buttons and layout; the real work is in
engine.py (data and SQL), llm.py (the AI model) and charts.py (visuals).

The screen is four cards, top to bottom:
  1 Your data  - what was loaded; click a table to preview it on the right.
                 Three buttons open (one at a time): About this data, Data dictionary, Change data type
  2 Explore    - the data's main categories, and suggested questions for the one you pick
  3 Ask        - type a question, or click a suggestion; then add optional conditions (or skip)
  4 Answer     - the newest result: table, SQL (editable), and buttons for Explain / Insights / Visual
and a History button at the bottom: earlier questions as one-line rows. Click a row to open its SQL and result.

Business rules come in two kinds (sidebar):
  - "Every dataset": saved in the file saved_rules.txt, so they come back every time you start the app.
  - "This dataset only": kept in memory, and removed when you press Start over or close the page.
Conditions for one question are asked after you choose the question, and apply to that question only.

Run it with:  streamlit run app.py
"""
import hashlib
import html
import os
import uuid
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd
import requests
import streamlit as st

import charts
import engine
import llm

HERE = Path(__file__).parent
SAMPLE_DIR = HERE / "sample_data"
RULES_FILE = HERE / "rules.txt"              # example rules for the sample finance data
SAVED_RULES_FILE = HERE / "saved_rules.txt"  # your rules that apply to every dataset
UPLOAD_TYPES = ["csv", "tsv", "txt", "xlsx", "xlsm", "xls", "json"]
SAMPLE_FILES = ["customers.csv", "products.csv", "sales.csv", "returns.csv"]
APP_NAME = "Querysity"
AUTHOR = "Soban"

st.set_page_config(page_title=APP_NAME, layout="wide")

# ---- look and feel: soft blue-lavender background, white cards, indigo-to-teal accent ----
st.markdown(
    """
<style>
.stApp {
  background:
    radial-gradient(1100px 380px at 50% -8%, #D9E6FF 0%, rgba(217, 230, 255, 0) 72%),
    linear-gradient(180deg, #EEF3FF 0%, #F5F8FF 38%, #FCFDFF 100%);
}
.brand-title {
  text-align: center; font-size: 3.2rem; font-weight: 800; letter-spacing: -0.02em; line-height: 1.1;
  background: linear-gradient(90deg, #4F46E5 0%, #0EA5E9 55%, #14B8A6 100%);
  -webkit-background-clip: text; background-clip: text; color: transparent; margin-top: 0.4rem;
}
.brand-sub { text-align: center; color: #64748B; font-size: 0.95rem; letter-spacing: 0.14em;
  text-transform: uppercase; margin: 0.3rem 0 1.4rem; }
.hello { text-align: center; font-size: 1.6rem; font-weight: 600; color: #1E293B; margin: 0.6rem 0 0.2rem; }
.hello-sub { text-align: center; color: #64748B; margin-bottom: 1.2rem; }
.greet-line { text-align: center; color: #64748B; margin: -0.6rem 0 1.4rem; }
/* the name: bold, with a highlighter-pen underline */
.who { font-weight: 800; color: #3730A3; padding: 0 0.04em;
  background: linear-gradient(transparent 58%, #C7D2FE 58%); border-radius: 2px; }

/* cards */
[data-testid="stVerticalBlockBorderWrapper"] {
  border-radius: 16px; background: #FFFFFF; border: 1px solid #DCE5F8 !important;
  box-shadow: 0 2px 10px rgba(30, 41, 99, 0.07);
}
/* card headings: a numbered step, a title, and a short hint */
.sec { display: flex; align-items: center; gap: 0.6rem; margin: 0.1rem 0 0.7rem; flex-wrap: wrap; }
.sec .num { width: 1.7rem; height: 1.7rem; border-radius: 50%; color: #fff; font-weight: 700; font-size: 0.85rem;
  display: inline-flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, #4F46E5, #0EA5E9); }
.sec .title { font-weight: 700; font-size: 1.1rem; color: #1E293B; }
.sec .hint { color: #64748B; font-size: 0.85rem; }
.pending-q { border-left: 4px solid #4F46E5; background: #EEF2FF; border-radius: 8px;
  padding: 0.55rem 0.8rem; margin: 0.4rem 0 0.6rem; color: #1E293B; }
.pending-label { font-size: 0.78rem; letter-spacing: 0.08em; text-transform: uppercase; color: #64748B; margin-top: 0.8rem; }

.stButton > button { border-radius: 10px; font-weight: 500; }
.stButton > button[kind="secondary"]:hover { border-color: #4F46E5; color: #4F46E5; }
/* selected (primary) buttons keep white text, also when the mouse is over them */
.stButton > button[kind="primary"], .stButton > button[kind="primary"] p { color: #FFFFFF; }
.stButton > button[kind="primary"]:hover, .stButton > button[kind="primary"]:focus { background: #4338CA; border-color: #4338CA; color: #FFFFFF; }
[data-testid="stSidebar"] { background: #EAF0FF; border-right: 1px solid #D5E0FA; }

/* history rows: one line each, left aligned, full width */
[class*="st-key-hist_"] button { justify-content: flex-start; text-align: left; font-weight: 400; }
[class*="st-key-hist_"] button[kind="secondary"] { background: #FFFFFF; }
[class*="st-key-hist_"] button > div, [class*="st-key-hist_"] button > div > span { justify-content: flex-start; width: 100%; }
[class*="st-key-hist_"] button div[data-testid="stMarkdownContainer"] { width: 100%; text-align: left; }
[class*="st-key-hist_"] button p { text-align: left; }
</style>
""",
    unsafe_allow_html=True,
)


def brand_header():
    st.markdown(f'<div class="brand-title">{APP_NAME}</div><div class="brand-sub">Built by {AUTHOR}</div>',
                unsafe_allow_html=True)


def section(num, title, hint=""):
    """A numbered heading for a card."""
    hint_html = f'<span class="hint">{html.escape(hint)}</span>' if hint else ""
    st.markdown(f'<div class="sec"><span class="num">{num}</span><span class="title">{html.escape(title)}</span>{hint_html}</div>',
                unsafe_allow_html=True)


def who(name):
    return f'<span class="who">{html.escape(name)}</span>'


# ---- optional password: set APP_PASSWORD before starting to turn it on ----
PASSWORD = os.environ.get("APP_PASSWORD", "")
if PASSWORD and st.session_state.get("ok") is not True:
    brand_header()
    entered = st.text_input("Password", type="password")
    if entered == PASSWORD:
        st.session_state["ok"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    st.stop()


# ---- business rules: saved ones (every dataset) and temporary ones (this dataset only) ----
def read_saved_rules():
    try:
        return SAVED_RULES_FILE.read_text(encoding="utf-8")
    except OSError:
        return ""


def save_rules():
    """Write the 'every dataset' box to saved_rules.txt so it survives restarts."""
    try:
        SAVED_RULES_FILE.write_text(st.session_state.rules_saved.strip() + "\n", encoding="utf-8")
        st.session_state.rules_msg = "Saved. These rules will apply to every dataset from now on."
    except OSError as e:
        st.session_state.rules_msg = f"Could not save the rules: {e}"


def all_rules():
    """The rules the AI gets: the saved ones first, then the ones for this dataset only."""
    parts = [st.session_state.rules_saved.strip(), st.session_state.rules_dataset.strip()]
    return "\n".join(p for p in parts if p)


# ---- state: every browser tab gets its own private database ----
def reset_data():
    st.session_state.con = engine.connect()
    st.session_state.loaded = set()      # files already read
    st.session_state.profile = None      # what kind of data + categories
    st.session_state.schema = None
    st.session_state.category = None     # category the user picked
    st.session_state.questions = {}      # cached suggested questions
    st.session_state.history = []        # every answer, newest first
    st.session_state.show_history = False
    st.session_state.open_hist = None    # which history row is open
    st.session_state.pending_q = None    # a question chosen but not yet asked (waiting for conditions)
    st.session_state.pending_n = 0
    st.session_state.data_version = 0
    st.session_state.flash = None
    st.session_state.preview_table = None
    st.session_state.rules_dataset = ""  # "this dataset only" rules are removed here, and never saved
    st.session_state.panel = None        # which card-1 panel is open: "about", "dict", "types" or None
    st.session_state.overview = {}       # cached "about this data" text
    st.session_state.dict_cache = {}     # cached column meanings, one entry per table
    st.session_state.types_msg = ""      # message after a data type change
    st.session_state.rules_msg = ""


if "con" not in st.session_state:
    st.session_state.name = ""
    st.session_state.rules_saved = read_saved_rules()
    reset_data()
    llm.warm_up()  # start loading the AI model now, while the user types their name and uploads files


# ---- helpers ----
def greeting():
    hour = datetime.now().hour
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


def short(text, n=90):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def friendly(e):
    """Turn a technical error into a message a person can act on."""
    model = llm.CONFIG["model"]
    if isinstance(e, requests.exceptions.ConnectionError):
        return "I cannot reach Ollama. Open the Ollama app (or run `ollama serve` in a terminal) and try again."
    if isinstance(e, requests.exceptions.Timeout):
        return "The model took too long. Try a smaller model, or a shorter question."
    if isinstance(e, requests.exceptions.HTTPError):
        if e.response is not None and e.response.status_code == 404:
            return f"The model '{model}' is not installed. Run this in a terminal: ollama pull {model}"
        return f"Ollama returned an error: {e}"
    if isinstance(e, (duckdb.Error, ValueError)):
        return f"That did not work. {engine.explain_error(e, st.session_state.con)} Try rephrasing the question, or add a condition."
    return f"Something went wrong: {e}"


def ingest(files):
    """Read uploaded files into the database (CSV, Excel, JSON are all converted automatically)."""
    added = []
    for f in files or []:
        key = (f.name, f.size)
        if key in st.session_state.loaded:
            continue
        st.session_state.loaded.add(key)
        try:
            added += engine.load_file(st.session_state.con, f.name, f.getvalue())
        except Exception as e:
            st.error(f"Could not read {f.name}: {e}")
    if added:  # new data means the AI should look again
        st.session_state.profile = None
        st.session_state.category = None
        st.session_state.preview_table = None
        st.session_state.data_version += 1


def use_sample():
    """Load the built-in finance example. Its example rules go into the 'this dataset only' box."""
    reset_data()
    try:
        for fname in SAMPLE_FILES:
            engine.load_file(st.session_state.con, fname, (SAMPLE_DIR / fname).read_bytes())
        if RULES_FILE.exists():
            st.session_state.rules_dataset = RULES_FILE.read_text(encoding="utf-8")
    except Exception as e:
        st.session_state.flash = f"Could not load the sample data: {e}"


def choose_question(question):
    """A question was picked or typed. Do not run it yet: first ask for optional conditions."""
    st.session_state.pending_q = question
    st.session_state.pending_n += 1


def run(question, q_rules=""):
    """Question -> SQL -> result, stored at the top of the history. Returns True on success.
    Conditions for this question are added last, so they win over the other rules."""
    rules_now = all_rules()
    if q_rules:
        rules_now = (rules_now + "\n" if rules_now else "") + "For this question only (highest priority): " + q_rules
    try:
        with st.spinner("Writing and running the SQL..."):
            res = llm.answer(st.session_state.con, question, rules_now)
    except Exception as e:
        st.error(friendly(e))
        return False
    res.update(id=uuid.uuid4().hex[:10], question=question, explain=None, insights=None,
               show_visual=False, editing=False, edited=False, rev=0, query_rules=q_rules,
               asked_at=datetime.now().strftime("%H:%M"))
    st.session_state.history.insert(0, res)
    return True


def rerun_edited_sql(res, sql):
    """Run SQL the user typed. Only a single SELECT is allowed (same safety check as the AI's SQL)."""
    df, total, ms = engine.run_query(st.session_state.con, sql.strip().rstrip(";"))
    res.update(sql=sql.strip().rstrip(";"), df=df, total=total, ms=ms, fixed=False, edited=True,
               note=None, warning=None, editing=False, explain=None, insights=None, rev=res["rev"] + 1)
    res.pop("diag", None)  # the old "why no rows" explanation belongs to the old SQL


def is_hollow(df):
    """No rows, or one row that only holds 0 or empty values (for example SUM() of nothing)."""
    if df.empty:
        return True
    if len(df) == 1:
        row = df.iloc[0]
        return all(pd.isna(v) or (isinstance(v, (int, float)) and not isinstance(v, str) and v == 0) for v in row)
    return False


def show_why_empty(res):
    """Explain, in plain English, why a result is empty (computed when needed, no AI involved)."""
    if "diag" not in res:
        try:
            res["diag"] = engine.diagnose_empty(st.session_state.con, res["sql"])
        except Exception as e:
            res["diag"] = {"title": "Why there are no rows", "points": [f"Could not check the reason: {e}"], "hint": ""}
    diag = res["diag"]
    title = "Why is there no result?" if res["df"].empty else "Why is the answer 0 or empty?"
    with st.expander(title, expanded=True):
        for p in diag["points"]:
            st.markdown(f"- {p}")
        if diag["hint"]:
            st.caption("I can ask again and tell the AI these facts about your data.")
            if st.button("Try again with these facts", key=f"retry_{res['id']}"):
                q_rules = (res.get("query_rules", "") + " " + diag["hint"]).strip()
                if run(res["question"], q_rules):
                    st.rerun()
        else:
            st.caption("You can also change the question, add a condition, or open Edit SQL.")


def show_visual(res):
    """Draw the chart for one result. The type is chosen by rules (see charts.py); the user can switch it."""
    plan = charts.chart_plan(res["df"])
    if plan is None:
        st.info("This result has no natural chart. A chart needs at least 2 rows, one label or date column and one number column.")
        return
    c1, c2 = st.columns(2)
    measures = plan["measures"]
    k = f"{res['id']}_{res['rev']}"  # a new key after every SQL edit, so old chart choices do not clash
    y = c1.selectbox("Measure", measures, key=f"y_{k}") if len(measures) > 1 else measures[0]
    kinds = plan["kinds"]
    kind = c2.radio("Chart type", kinds, horizontal=True, key=f"ct_{k}") if len(kinds) > 1 else kinds[0]
    chart, note = charts.build_chart(res["df"], plan["x"], y, kind, plan["is_time"])
    st.altair_chart(chart)
    if note:
        st.caption(note)


def answer_view(res, show_title=True):
    """One answer: result table, SQL (editable), and the Explain / Insights / Visual buttons.
    Each answer is drawn once per run, so its widget keys never clash."""
    rules = all_rules()
    if show_title:
        st.subheader(res["question"])
    if res.get("query_rules"):
        st.caption(f"Conditions used for this question: {res['query_rules']}")
    if res["df"].empty:
        st.info("The query ran and returned no rows.")
    else:
        st.dataframe(res["df"], hide_index=True)
    hollow = is_hollow(res["df"])
    if hollow:
        show_why_empty(res)
    shown = len(res["df"])
    st.caption(f"Asked at {res['asked_at']} | {res['total']:,} rows | {res['ms']:.0f} ms"
               + (f" | first {shown:,} shown" if shown < res["total"] else ""))

    # the SQL: read-only by default, editable after clicking "Edit SQL"
    if res["editing"]:
        new_sql = st.text_area("Edit the SQL", value=res["sql"], key=f"sqltxt_{res['id']}", height=200)
        e1, e2, _ = st.columns([1, 1, 4])
        if e1.button("Run this SQL", key=f"run_{res['id']}", type="primary"):
            try:
                rerun_edited_sql(res, new_sql)
                st.rerun()
            except Exception as e:
                st.error(f"That SQL did not run: {e}")
        if e2.button("Cancel", key=f"cancel_{res['id']}"):
            res["editing"] = False
            st.rerun()
    else:
        st.code(res["sql"], language="sql")
        if res["edited"]:
            st.caption("You edited this SQL.")
        elif res["fixed"]:
            st.caption("The first query failed, so the model corrected it.")
        if res.get("note"):
            st.caption(res["note"])
        if res.get("warning"):
            st.warning(res["warning"])

    b1, b2, b3, b4 = st.columns(4)
    if b1.button("Edit SQL", key=f"ed_{res['id']}", disabled=res["editing"]):
        res["editing"] = True
        st.rerun()
    if b2.button("Explain what the SQL did", key=f"ex_{res['id']}"):
        try:
            with st.spinner("Explaining..."):
                res["explain"] = llm.explain_sql(res["question"], res["sql"])
        except Exception as e:
            st.error(friendly(e))
    if b3.button("Decision insights", key=f"di_{res['id']}", disabled=res["df"].empty):
        try:
            with st.spinner("Thinking about decisions..."):
                res["insights"] = llm.decision_insights(res["question"], res["sql"], res["df"], res["total"], rules)
        except Exception as e:
            st.error(friendly(e))
    if b4.button("Hide visual" if res["show_visual"] else "Visual", key=f"vz_{res['id']}", disabled=res["df"].empty):
        res["show_visual"] = not res["show_visual"]

    if res["explain"]:
        with st.expander("What the SQL did", expanded=True):
            st.markdown(res["explain"])
    if res["insights"]:
        with st.expander("Decision insights", expanded=True):
            for i, d in enumerate(res["insights"]["decisions"], 1):
                st.markdown(f"**{i}. {d.get('action', '')}**")
                st.markdown(f"- **Why:** {d.get('why', '')}")
                st.markdown(f"- **Impact:** {d.get('impact', '')}")
                st.markdown(f"- **Check first:** {d.get('check', '')}")
            if res["insights"]["best_first_step"]:
                st.success(f"Best first step: {res['insights']['best_first_step']}")
            st.caption("These are AI suggestions based only on the result above. Check them before acting.")
    if res["show_visual"]:
        with st.expander("Visual", expanded=True):
            show_visual(res)


# ---- screen 1: ask for the name ----
if not st.session_state.name:
    brand_header()
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        st.markdown('<div class="hello-sub">Upload your files, ask questions in plain English, and get the SQL, the answer and a chart. Everything runs on this computer.</div>',
                    unsafe_allow_html=True)
        with st.form("name_form"):
            typed = st.text_input("What is your good name?")
            go = st.form_submit_button("Continue", type="primary")
    if go and typed.strip():
        st.session_state.name = typed.strip()
        st.rerun()
    st.stop()

name = st.session_state.name
con = st.session_state.con

# ---- sidebar: model, business rules, extra files ----
with st.sidebar:
    st.subheader("Model")
    url = st.text_input("Ollama address", llm.CONFIG["url"])
    model = st.text_input("Model name", llm.CONFIG["model"])
    llm.configure(url, model)

    st.subheader("Business rules")
    st.caption("Tell the AI what your terms mean. Example: Total revenue means SUM(price_inr). Never divide it.")
    st.markdown("**Every dataset**")
    st.text_area("Rules for every dataset", key="rules_saved", height=110, label_visibility="collapsed",
                 placeholder="Rules that always apply")
    st.button("Save for every dataset", on_click=save_rules)
    if st.session_state.rules_msg:
        st.caption(st.session_state.rules_msg)
    st.markdown("**This dataset only**")
    st.text_area("Rules for this dataset only", key="rules_dataset", height=110, label_visibility="collapsed",
                 placeholder="Rules for the data you uploaded now. Removed on Start over.")
    st.caption("Rules for this dataset only are never saved.")

    if engine.describe_tables(con):
        st.subheader("Add more files")
        more = st.file_uploader("Add files", type=UPLOAD_TYPES, accept_multiple_files=True,
                                key="up_side", label_visibility="collapsed")
        ingest(more)
        st.button("Start over", on_click=reset_data)

rules = all_rules()
tables = engine.describe_tables(con)

# ---- screen 2: greeting and upload ----
if not tables:
    brand_header()
    st.markdown(f'<div class="hello">{greeting()}, {who(name)}! Good to see you.</div>', unsafe_allow_html=True)
    st.markdown('<div class="hello-sub">Upload your files to begin. CSV, Excel (.xlsx, .xls) and JSON all work, '
                'so there is nothing to convert first. You can add several files together.</div>', unsafe_allow_html=True)
    if st.session_state.flash:
        st.error(st.session_state.flash)
    _, mid, _ = st.columns([1, 3, 1])
    with mid:
        files = st.file_uploader("Upload files", type=UPLOAD_TYPES, accept_multiple_files=True,
                                 key="up_main", label_visibility="collapsed")
        if files:
            ingest(files)
            if engine.describe_tables(con):
                st.rerun()
        st.button("Or try the sample finance data", on_click=use_sample)
        st.caption("Your files are read on this computer only. The AI model also runs here, so nothing is sent to the internet.")
    st.stop()

# ---- screen 3: explore ----
brand_header()
st.markdown(f'<div class="greet-line">{greeting()}, {who(name)}. Everything here runs on this computer. Nothing is sent to the internet.</div>',
            unsafe_allow_html=True)

# let the AI read the data once and say what it is (it gets a short summary of the tables, so this is quick)
if st.session_state.profile is None:
    try:
        with st.spinner("Reading your data and working out what it is..."):
            st.session_state.schema = engine.schema_text(con)  # the full description, used later for questions
            st.session_state.profile = llm.profile(llm.compact_schema(con), rules, [t for t, _, _ in tables])
    except Exception as e:
        st.error(friendly(e))
        st.stop()
profile = st.session_state.profile
schema = st.session_state.schema

# ---- card 1: your data (tables on the left, preview on the right, three buttons that open panels) ----
PANELS = [("about", "About this data"), ("dict", "Data dictionary"), ("types", "Change data type")]


def panel_about():
    """A short, simple description of the data, and how the tables connect."""
    links = engine.link_sentences(engine.find_links(con))
    ckey = st.session_state.data_version
    if ckey not in st.session_state.overview:
        try:
            with st.spinner("Writing a short description of your data..."):
                st.session_state.overview[ckey] = llm.overview(llm.compact_schema(con), profile["domain"], profile["summary"], links, rules)
        except Exception as e:
            st.error(friendly(e))
            return
    ov = st.session_state.overview[ckey]
    st.markdown("**What this data is about**")
    st.write(ov["about"])
    if links:
        st.markdown("**How the tables connect**")
        for line in links:
            st.markdown(f"- {line}")
    if ov["you_can"]:
        st.markdown("**What you can find out**")
        for line in ov["you_can"]:
            st.markdown(f"- {line}")


def panel_dictionary():
    """Every column of a table, in plain English: what it is, its type, and what values it holds."""
    names = [t for t, _, _ in tables]
    pick = st.radio("Table", names, horizontal=True, key="dict_table") if len(names) > 1 else names[0]
    ckey = (pick, st.session_state.data_version)
    if ckey not in st.session_state.dict_cache:
        try:
            with st.spinner(f"Describing the columns of {pick}..."):
                st.session_state.dict_cache[ckey] = llm.describe_table(
                    con, pick, profile["domain"], engine.link_sentences(engine.find_links(con)), rules)
        except Exception as e:
            st.error(friendly(e))
            return
    d = st.session_state.dict_cache[ckey]
    if d["row_meaning"]:
        st.markdown(f"Each row in **{pick}** is {d['row_meaning']}.")
    rows = []
    for f in engine.dictionary_facts(con, pick):  # type and range are read live, so they update after a type change
        meaning = d["columns"].get(f["column"], "")
        if f["column"] in d["guessed"]:
            meaning += " (guessed from the name)"
        rows.append({"Column": f["column"], "Type": f["type"], "What it means": meaning, "Values in the data": f["range"]})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if d["guessed"]:
        st.caption("Meanings marked 'guessed from the name' were not written by the AI. Check them against the data.")


def panel_types():
    """Pick a column, see its type, choose a new type, check what would happen, then confirm."""
    if st.session_state.types_msg:
        st.success(st.session_state.types_msg)
        st.session_state.types_msg = ""
    names = [t for t, _, _ in tables]
    t = st.selectbox("Table", names, key="ty_table") if len(names) > 1 else names[0]
    cols = [(r[0], r[1]) for r in con.execute(f'DESCRIBE "{t}"').fetchall()]
    types = dict(cols)
    left_c, right_c = st.columns([2, 3], gap="large")
    with left_c:
        st.caption("Click a column")
        with st.container(height=320, border=False):
            column = st.radio("Column", [c for c, _ in cols], key=f"ty_col_{t}", label_visibility="collapsed",
                              format_func=lambda c: f"{c}  ·  {engine.friendly_type(types[c])}")
    with right_c:
        st.markdown(f"**{column}**")
        st.write(f"Current type: **{engine.friendly_type(types[column])}**  ({types[column]})")
        labels = [lab for _, lab in engine.TYPE_OPTIONS]
        choice = st.selectbox("Change to", labels, key=f"ty_new_{t}_{column}")
        key = engine.TYPE_OPTIONS[labels.index(choice)][0]
        pv = engine.preview_type_change(con, t, column, key)
        if "error" in pv:
            st.error(f"This change is not possible: {pv['error']}")
            return
        st.caption(f"Checked all {pv['non_null']:,} values in this column. Nothing has changed yet.")
        sample = pv["sample"].rename(columns={"before": "Now", "after": "After the change"})
        if len(sample):
            st.dataframe(sample, hide_index=True)
        ok = True
        if pv["cannot_convert"]:
            examples = ", ".join(f"'{v}'" for v in pv["bad_values"])
            st.warning(f"{pv['cannot_convert']:,} values cannot be converted (for example {examples}). They would become empty.")
            ok = st.checkbox("I understand. Change it anyway.", key=f"ty_ok_{t}_{column}")
        else:
            st.success("Every value can be converted.")
        if st.button("Change data type", key=f"ty_apply_{t}_{column}", type="primary", disabled=not ok):
            try:
                engine.apply_type_change(con, t, column, key)
            except Exception as e:
                st.error(f"Could not change the type: {e}")
                return
            st.session_state.schema = engine.schema_text(con)  # the AI must see the new type from now on
            st.session_state.types_msg = (f"Done. {t}.{column} is now {choice}."
                                          + (f" {pv['cannot_convert']:,} values became empty." if pv["cannot_convert"] else ""))
            st.rerun()


with st.container(border=True):
    section("1", "Your data", f"{len(tables)} table{'s' if len(tables) != 1 else ''} read")
    st.markdown(f"**{profile['domain']}**")
    st.caption("Open a button to learn about the data. Click a table to preview it.")
    for col, (pkey, label) in zip(st.columns(len(PANELS)), PANELS):
        is_open = st.session_state.panel == pkey
        if col.button(label, key=f"panel_{pkey}", type="primary" if is_open else "secondary", width="stretch"):
            st.session_state.panel = None if is_open else pkey
            st.rerun()
    left, right = st.columns([5, 6], gap="large")
    with left:
        st.caption("Tables. Click one to preview it on the right.")
        for t, n, _cols in tables:
            chosen = st.session_state.preview_table == t
            if st.button(f"{t}  ·  {n:,} rows", key=f"pv_{t}", type="primary" if chosen else "secondary"):
                st.session_state.preview_table = t
                st.rerun()
    with right:
        st.markdown("**Preview**")
        pt = st.session_state.preview_table
        if pt and pt in [t for t, _, _ in tables]:
            ncols = len(next(c for tt, _, c in tables if tt == pt))
            st.caption(f"{pt}: {ncols} columns, first 3 rows")
            st.dataframe(con.execute(f'SELECT * FROM "{pt}" LIMIT 3').fetchdf(), hide_index=True)
        else:
            st.caption("Nothing to show yet. Click a table on the left to see its column names and first 3 rows.")
    if st.session_state.panel:
        st.divider()
        {"about": panel_about, "dict": panel_dictionary, "types": panel_types}[st.session_state.panel]()

# ---- card 2: explore (categories and suggested questions) ----
cats = profile["categories"][:4]
with st.container(border=True):
    section("2", "Explore", "Pick a category to get question ideas")
    if cats:
        st.caption("Based on your data, I found these categories:")
        for col, c in zip(st.columns(len(cats)), cats):
            chosen = st.session_state.category == c["name"]
            if col.button(c["name"], key=f"cat_{c['name']}", type="primary" if chosen else "secondary"):
                st.session_state.category = c["name"]
                st.rerun()
            col.caption(c["description"])

    sel = next((c for c in cats if c["name"] == st.session_state.category), None)
    if sel:
        cache_key = (sel["name"], hashlib.md5(rules.encode()).hexdigest(), st.session_state.data_version)
        if cache_key not in st.session_state.questions:
            try:
                with st.spinner(f"Thinking of good questions about {sel['name']}..."):
                    st.session_state.questions[cache_key] = llm.suggest_questions(schema, sel["name"], sel["description"], rules)
            except Exception as e:
                st.error(friendly(e))
        suggestions = st.session_state.questions.get(cache_key, [])
        if suggestions:
            st.markdown(f"**Questions you could ask about {sel['name']}** (click one)")
            tag = abs(hash(cache_key))
            for i, q in enumerate(suggestions):
                if st.button(q, key=f"sq_{tag}_{i}"):
                    choose_question(q)

# ---- card 3: ask (own question, then optional conditions) ----
with st.container(border=True):
    section("3", "Ask", "Click a suggestion above, or type your own question")
    own = st.text_area("Your question", key="own_q", height=80, label_visibility="collapsed",
                       placeholder="For example: top 3 products by revenue in each city")
    if st.button("Ask", type="primary", key="ask_btn") and own.strip():
        choose_question(own.strip())

    pending = st.session_state.pending_q
    if pending:
        st.markdown('<div class="pending-label">Your question</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="pending-q">{html.escape(pending)}</div>', unsafe_allow_html=True)
        n = st.session_state.pending_n
        with st.form(f"cond_form_{n}", clear_on_submit=True):
            cond = st.text_area("Any conditions for this question?", key=f"cond_text_{n}", height=80,
                                placeholder="Optional. Tell the AI how to think about this question. "
                                            "Example: Revenue means SUM(price_inr). Group by category. Sort highest first.")
            c1, c2, c3 = st.columns([2, 3, 2])
            skip = c1.form_submit_button("Skip, ask now", key="cond_skip")
            go = c2.form_submit_button("Ask with these conditions", key="cond_go", type="primary")
            cancel = c3.form_submit_button("Cancel", key="cond_cancel")
        if cancel:
            st.session_state.pending_q = None
            st.rerun()
        if skip or go:
            if run(pending, cond.strip() if go else ""):
                st.session_state.pending_q = None
                st.rerun()

# ---- card 4: the newest answer ----
history = st.session_state.history
if history:
    with st.container(border=True):
        section("4", "Answer", f"Asked at {history[0]['asked_at']}")
        answer_view(history[0])

# ---- history: earlier questions behind one button, one line each ----
older = history[1:]
if older:
    st.write("")
    label = "Hide history" if st.session_state.show_history else f"History ({len(older)} earlier question{'s' if len(older) != 1 else ''})"
    if st.button(label, key="toggle_history"):
        st.session_state.show_history = not st.session_state.show_history
        st.rerun()
    if st.session_state.show_history:
        st.caption("Click a question to open its SQL and result.")
        for r in older:
            is_open = st.session_state.open_hist == r["id"]
            row = f"{r['asked_at']}  ·  {short(r['question'])}  ·  {r['total']:,} rows"
            if st.button(row, key=f"hist_{r['id']}", width="stretch", type="primary" if is_open else "secondary"):
                st.session_state.open_hist = None if is_open else r["id"]
                st.rerun()
            if is_open:
                with st.container(border=True):
                    answer_view(r, show_title=False)
