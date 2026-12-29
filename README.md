<div align="center">

# Querysity

**Ask your data questions in plain English. Everything runs on your own computer.**

Built by **Soban Sai**

`Streamlit` · `DuckDB` · `Ollama` · `qwen2.5-coder 3B`

<img src="screenshots/app/04-data-panel.png" width="900">

</div>

---

## What is Querysity?

Querysity is a small private tool for understanding and questioning data. You upload files (Excel, CSV or JSON), ask a question in plain English, and the app shows the answer as a table together with the SQL that produced it.

The AI model runs locally through Ollama, and the data stays in memory on your computer. Nothing is sent to the internet.

## Why I built it

- A new dataset takes hours to understand. What does each column mean? How do the tables connect?
- While building, I found more repeated steps that could be automated.
- Even though I know SQL, I want to spend my time **making decisions, not debugging**.

## How it works

**Upload** → **Understand** (description and data dictionary) → **Ask** in plain English → **Check** (single SELECT only) → **Answer** (table plus SQL)

The AI model only writes the SQL text. DuckDB does all the calculation.

## Privacy

| | |
|---|---|
| Local model | Ollama runs on your machine. No cloud models, no sign-in. |
| In-memory data | DuckDB keeps the data in memory. Nothing is stored on a server. |
| SELECT only | Any SQL that is not a single SELECT is blocked. |
| No tracking | Streamlit usage statistics are off. DuckDB external access is off. |

## Features

- Upload Excel, CSV and JSON together. Each file becomes a table.
- **About this data**: a plain-language description of the tables and how they connect.
- **Data dictionary**: type, meaning and real values for every column.
- **Change data type**: fix a column that was read wrongly, with a warning before any lossy change.
- **Why is there no result?**: when a query returns nothing, the app explains why and offers a retry.
- **Rules** on three levels: saved, this dataset only, and per question.
- Explain the SQL, decision insights, and charts on every answer.

---

## Getting started

Do these once on your computer.

1. **Install Python** (version 3.10 or newer).
2. **Install VS Code** and open this project folder in it.
3. **Install Ollama** from ollama.com and keep it running.
4. **Download the model** `qwen2.5-coder:3b` in Ollama (about 2 GB). It runs on modest computers.
5. **Install the Python packages** listed in `requirements.txt`: in the VS Code terminal run `pip install -r requirements.txt`
6. **Start the app**: in the same terminal run `streamlit run app.py`. It opens in your browser at http://localhost:8501.
7. **Try it**: upload `test_data/borrowers.xlsx` and `test_data/loans.json`, or use the sample finance data button, then ask a question.

---

## Screenshots: the app

| | |
|---|---|
| **Start screen**<br><img src="screenshots/app/01-start.png" width="440"> | **Adding data**<br><img src="screenshots/app/02-upload.png" width="440"> |
| **Two files, two formats**<br><img src="screenshots/app/03-two-files.png" width="440"> | **Data panel**<br><img src="screenshots/app/04-data-panel.png" width="440"> |
| **Table preview: borrowers**<br><img src="screenshots/app/12-preview-borrowers.png" width="440"> | **Table preview: loans**<br><img src="screenshots/app/13-preview-loans.png" width="440"> |
| **About this data**<br><img src="screenshots/app/05-about-data.png" width="440"> | **Data dictionary: borrowers**<br><img src="screenshots/app/06-dictionary-borrowers.png" width="440"> |
| **Data dictionary: loans**<br><img src="screenshots/app/07-dictionary-loans.png" width="440"> | **Change data type**<br><img src="screenshots/app/08-change-data-type.png" width="440"> |
| **Question suggestions**<br><img src="screenshots/app/09-suggestions.png" width="440"> | **Ask box**<br><img src="screenshots/app/10-ask-box.png" width="440"> |

**Conditions for a single question**

<img src="screenshots/app/11-conditions.png" width="700">

---

## Accuracy test

To measure accuracy I used one dataset in two linked tables and 15 questions. Each answer was checked twice, with SQL and pandas, and again in Excel.

| | |
|---|---|
| Data | `borrowers.xlsx` (150 borrowers) and `loans.json` (400 loans). 15 borrowers have no loans. |
| Questions | 15: 5 easy, 6 medium, 4 hard |
| Round 1 | Questions asked exactly as written, with no rules |
| Round 2 | The failed ones asked again with clearer wording |

| | Report 1 (plain questions) | Final (clearer wording) |
|---|:---:|:---:|
| Easy (5) | 5 / 5 | 5 / 5 |
| Medium (6) | 5 / 6 | 6 / 6 |
| Hard (4) | 1 / 4 | 3 / 4 |
| **Total** | **11 / 15 (73%)** | **14 / 15 (93%)** |

| Question | Report 1 | Final |
|---|:---:|:---:|
| Q1 to Q7 | ✅ | ✅ |
| Q8 | ❌ | ✅ |
| Q9 to Q11 | ✅ | ✅ |
| Q12 | ❌ | ✅ |
| Q13 | ✅ | ✅ |
| Q14 | ❌ | ❌ |
| Q15 | ❌ | ✅ |

### What I learned

- **Q8:** "open loans" was not defined. Naming the statuses in the question fixed it.
- **Q12 and Q15:** a date-type problem hid the rows. It is fixed in the app. Q12 also needed April to March stated clearly.
- **Q14:** the 3B model adds `LIMIT 1` when asked for the top item in each group. This is a limit of the small model.

---

## Every question and answer

### Q1 · Easy · ✅

**How many borrowers are there?**

<img src="screenshots/questions/q01.png" width="850">

**Answer:** 150  
**What the app did:** Counted the rows of the borrowers table.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q01.png" width="360">

---

### Q2 · Easy · ✅

**How many loans are there?**

<img src="screenshots/questions/q02.png" width="850">

**Answer:** 400  
**What the app did:** Counted the rows of the loans table.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q02.png" width="360">

---

### Q3 · Easy · ✅

**What is the total loan amount?**

<img src="screenshots/questions/q03.png" width="850">

**Answer:** 799,620,000  
**What the app did:** Added up the loan amount column.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q03.png" width="360">

---

### Q4 · Easy · ✅

**How many loans are there in each status?**

<img src="screenshots/questions/q04.png" width="850">

**Answer:** Active 218 · Closed 104 · Overdue 52 · Written off 26  
**What the app did:** Grouped loans by status and counted.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q04.png" width="360">

---

### Q5 · Easy · ✅

**What is the total loan amount for each loan type, highest first?**

<img src="screenshots/questions/q05.png" width="850">

**Answer:** Home 386.46M, Business 174.22M, Education 105.91M, Vehicle 98.19M, Personal 34.84M  
**What the app did:** Grouped by loan type, summed, sorted high to low.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q05.png" width="360">

---

### Q6 · Medium · ✅

**Which borrower city has the highest total loan amount?**

<img src="screenshots/questions/q06.png" width="850">

**Answer:** Delhi, 177,330,000  
**What the app did:** Joined loans to borrowers, summed by city, kept the top one.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q06.png" width="360">

---

### Q7 · Medium · ✅

**Which borrowers have never taken a loan?**

<img src="screenshots/questions/q07.png" width="850">

**Answer:** 15 borrowers  
**What the app did:** Found borrowers with no matching loan.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q07.png" width="360">

---

### Q8 · Medium · ✅

**What is the total outstanding amount (loan amount minus amount repaid) on active and overdue status as a single amount?**

<img src="screenshots/questions/q08.png" width="850">

**Answer:** 346,892,000  
**What the app did:** Loan amount minus amount repaid, Active and Overdue only. The first try counted Active only because "open" was not defined, so the question was reworded.  
**Result:** Round 1 ❌ → Final ✅

Excel check:  
<img src="screenshots/excel/q08.png" width="360">

---

### Q9 · Medium · ✅

**What percentage of all loans are overdue? Round to 2 decimals.**

<img src="screenshots/questions/q09.png" width="850">

**Answer:** 13.00 %  
**What the app did:** Overdue loans divided by all loans, times 100.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q09.png" width="360">

---

### Q10 · Hard · ✅

**Who are the top 5 borrowers by total loan amount? Show name and total.**

<img src="screenshots/questions/q10.png" width="850">

**Answer:** Kavya Singh 33.99M, Ramesh Patel 20.07M, Meera Gupta 19.45M, Suresh Nair 17.58M, Nikhil Gupta 17.50M  
**What the app did:** Joined, grouped by borrower, sorted, kept five.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q10.png" width="360">

---

### Q11 · Medium · ✅

**What is the average interest rate for each loan type? Round to 2 decimals.**

<img src="screenshots/questions/q11.png" width="850">

**Answer:** Home 8.99 · Vehicle 10.39 · Education 10.67 · Business 12.63 · Personal 14.22  
**What the app did:** Grouped by loan type and averaged the rate.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q11.png" width="360">

---

### Q12 · Hard · ✅

**What is the total loan amount disbursed in financial year April 2025 to March 2026, by loan type?**

<img src="screenshots/questions/q12.png" width="850">

**Answer:** Total 305,640,000 (Home 152.41M largest)  
**What the app did:** Used April to March instead of the calendar year. The first try failed because of a date-type bug, since fixed in the app, and the wording needed to be clearer.  
**Result:** Round 1 ❌ → Final ✅

Excel check:  
<img src="screenshots/excel/q12.png" width="360">

---

### Q13 · Hard · ✅

**Which borrowers have more than 7 loans? Show name and number of loans.**

<img src="screenshots/questions/q13.png" width="850">

**Answer:** Kavya Singh 14 · Tanvi Singh 8 · Meera Gupta 8 · Nikhil Gupta 8  
**What the app did:** Counted loans per borrower and kept those above 7.  
**Result:** Round 1 ✅

Excel check:  
<img src="screenshots/excel/q13.png" width="360">

---

### Q14 · Hard · ❌

**For each borrower city, which loan type has the most loans?**

**Answer:** Not answered correctly  
**What the app did:** The 3B model keeps adding LIMIT 1, so it returns one row for all cities instead of one per city. Expected answer is the Excel result below.  
**Result:** Round 1 ❌ → Final ❌

Excel check:  
<img src="screenshots/excel/q14.png" width="360">

---

### Q15 · Hard · ✅

**Show the total amount disbursed in each month of 2025 with a running total.**

<img src="screenshots/questions/q15.png" width="850">

**Answer:** 12 months, total 296,340,000  
**What the app did:** Needed one condition: use DATE_TRUNC('month', disbursed_date). The first try failed because of the same date-type bug, since fixed.  
**Result:** Round 1 ❌ → Final ✅

Excel check:  
<img src="screenshots/excel/q15.png" width="360">

---


## Limits and next steps

- A 3B model needs clear wording for harder questions.
- Top item per group (Q14) is not reliable yet. Next: try a larger local model, or add a built-in helper.
- Tested on one dataset with 15 questions.

## Project files

| File | What it is |
|---|---|
| `app.py` | The screen: buttons and layout. |
| `engine.py` | Data: turns files into DuckDB tables, describes them, runs SELECT-only SQL. No AI. |
| `llm.py` | The AI: every prompt and the call to Ollama. |
| `charts.py` | Chooses and draws the chart by simple rules. |
| `rules.txt` | Example business rules. |
| `eval/` | Script and questions for measuring accuracy. |
| `sample_data/` | Made-up finance data for a quick demo. |
| `test_data/` | The loan data used in the accuracy test, plus the Excel check sheets. |
| `docs/` | Project presentation (PDF). |
| `screenshots/` | Images used in this README. |

---

<div align="center">Built by <b>Soban Sai</b></div>
