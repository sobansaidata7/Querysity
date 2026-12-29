"""charts.py - turns a query result into a chart. No AI involved.

The chart is chosen by simple rules, so it is instant, private, and easy to explain:
  - A result needs at least 2 rows, one label column (text or date) and one number column.
  - Dates or months on the x-axis  -> Line chart (shows a trend over time).
  - Text categories                -> Bar chart (compares categories, biggest first).
  - 8 or fewer categories, no negatives -> a Pie chart is also offered (shows shares of a whole).
"""
import re

import altair as alt
import pandas as pd

PALETTE = ["#4F46E5", "#0EA5E9", "#14B8A6", "#F59E0B", "#EF4444", "#8B5CF6", "#EC4899", "#64748B"]
MAX_BARS = 20
TIME_TEXT = re.compile(r"^\d{4}-\d{2}(-\d{2})?")  # 2026-04 or 2026-04-15


def _is_number(series):
    return pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series)


def chart_plan(df):
    """Decide what can be drawn. Returns None when a chart makes no sense."""
    if len(df) < 2 or df.shape[1] < 2:
        return None
    numeric = [c for c in df.columns if _is_number(df[c])]
    labels = [c for c in df.columns if c not in numeric]
    if not numeric or not labels:
        return None
    x = labels[0]
    # Skip id and rank columns as the thing to measure, unless nothing else is numeric.
    measures = [c for c in numeric if not re.search(r"(^|_)(id|rank)$", str(c), re.I)] or numeric
    xs = df[x]
    is_time = pd.api.types.is_datetime64_any_dtype(xs) or bool(xs.dropna().astype(str).str.match(TIME_TEXT).all())
    kinds = ["Line", "Bar"] if is_time else ["Bar"]
    first = pd.to_numeric(df[measures[0]], errors="coerce").dropna()
    if not is_time and xs.nunique() <= 8 and (first >= 0).all():
        kinds.append("Pie")
    return {"x": x, "measures": measures, "is_time": is_time, "kinds": kinds}


def _labels(xs):
    if pd.api.types.is_datetime64_any_dtype(xs):
        lab = xs.dt.strftime("%Y-%m-%d")
        return lab.str[:7] if lab.dropna().str.endswith("-01").all() else lab
    return xs.astype(str)


def build_chart(df, x, y, kind, is_time):
    """Returns (altair_chart, note). `note` explains when the data was shortened."""
    d = pd.DataFrame({"x": _labels(df[x]), "y": pd.to_numeric(df[y], errors="coerce")}).dropna()
    note = ""
    if is_time:
        d = d.sort_values("x")
    else:
        d = d.sort_values("y", ascending=False)
        limit = 8 if kind == "Pie" else MAX_BARS
        if len(d) > limit:
            note = f"Showing the top {limit} of {len(d)} rows."
            d = d.head(limit)
    order = list(d["x"])
    tip = [alt.Tooltip("x:N", title=str(x)), alt.Tooltip("y:Q", title=str(y), format=",.2f")]

    if kind == "Pie":
        chart = alt.Chart(d).mark_arc(innerRadius=55).encode(
            theta=alt.Theta("y:Q"),
            color=alt.Color("x:N", sort=order, scale=alt.Scale(domain=order, range=PALETTE), title=str(x)),
            tooltip=tip,
        )
    elif kind == "Line":
        chart = alt.Chart(d).mark_line(point=alt.OverlayMarkDef(size=60), strokeWidth=3, color="#4F46E5").encode(
            x=alt.X("x:N", sort=order, title=str(x), axis=alt.Axis(labelAngle=-40)),
            y=alt.Y("y:Q", title=str(y)),
            tooltip=tip,
        )
    else:
        chart = alt.Chart(d).mark_bar(cornerRadiusTopLeft=5, cornerRadiusTopRight=5, color="#4F46E5").encode(
            x=alt.X("x:N", sort=order, title=str(x), axis=alt.Axis(labelAngle=-40)),
            y=alt.Y("y:Q", title=str(y)),
            tooltip=tip,
        )
    return chart.properties(height=340, width="container"), note
