"""Accuracy test: how many of the 20 questions does the model get right?

For each question in test_questions.json it
  1. asks the model for SQL (exactly like the app does),
  2. runs the model's SQL and the reference SQL (written by hand, known to be right),
  3. checks that every column of the reference answer appears, with the same values, in the model's answer.

Usage (from the project folder, with Ollama running):
  python eval/evaluate.py                       # WITH the business rules in rules.txt
  python eval/evaluate.py --no-rules            # WITHOUT rules, to see what the rules add
  python eval/evaluate.py --model qwen2.5-coder:3b

Run it both ways and compare. That before/after number is the proof that your
business rules improve the answers.
"""
import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

import engine  # noqa: E402
import llm  # noqa: E402


def norm(v):
    """Make values comparable: numbers to 2 decimals, dates to year-month, text lower-case."""
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT:
        return "NULL"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return f"{round(float(v), 2):.2f}"
    if hasattr(v, "year") and hasattr(v, "month"):  # date / datetime / Timestamp
        return str(v)[:7]
    s = str(v).strip()
    if re.match(r"^\d{4}-\d{2}(-\d{2})?", s):
        return s[:7]
    return s.lower()


def signatures(df):
    return [sorted(norm(v) for v in df[c].tolist()) for c in df.columns]


def same_answer(expected, actual):
    """Every expected column must appear in the actual answer, and the row counts must match."""
    if len(expected) != len(actual):
        return False
    pool = signatures(actual)
    for sig in signatures(expected):
        if sig in pool:
            pool.remove(sig)
        else:
            return False
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-rules", action="store_true", help="do not give the model the business rules")
    ap.add_argument("--model", default=None)
    ap.add_argument("--url", default=None)
    args = ap.parse_args()
    llm.configure(args.url or llm.CONFIG["url"], args.model or llm.CONFIG["model"])

    con = engine.connect()
    for f in ["customers.csv", "products.csv", "sales.csv", "returns.csv"]:
        engine.load_file(con, f, (ROOT / "sample_data" / f).read_bytes())
    rules = "" if args.no_rules else (ROOT / "rules.txt").read_text(encoding="utf-8")
    tests = json.loads((ROOT / "eval" / "test_questions.json").read_text(encoding="utf-8"))

    label = "no_rules" if args.no_rules else "with_rules"
    print(f"Model: {llm.CONFIG['model']} | rules: {'off' if args.no_rules else 'on'} | {len(tests)} questions\n")
    rows, passed = [], 0
    for i, t in enumerate(tests, 1):
        expected, _, _ = engine.run_query(con, t["sql"])
        t0 = time.perf_counter()
        sql, ok, note = "", False, ""
        try:
            res = llm.answer(con, t["question"], rules)
            sql = res["sql"]
            ok = same_answer(expected, res["df"])
            note = "fixed after an error" if res["fixed"] else ""
        except Exception as e:  # a failed question counts as wrong
            note = f"error: {str(e)[:80]}"
        secs = time.perf_counter() - t0
        passed += ok
        print(f"{i:2d}. {'PASS' if ok else 'FAIL'}  {secs:5.1f}s  {t['question']}  {note}")
        rows.append({"n": i, "question": t["question"], "passed": ok, "seconds": round(secs, 1),
                     "note": note, "model_sql": sql, "reference_sql": t["sql"]})

    print(f"\nScore: {passed} / {len(tests)}  ({100 * passed / len(tests):.0f}%)")
    out = ROOT / "eval" / f"results_{label}.csv"
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Details saved to {out}. Open it to see each failed query next to the right one.")


if __name__ == "__main__":
    main()
