"""Creates the sample finance dataset in sample_data/ (4 CSV files and 1 Excel file).
Run:  python make_sample_data.py
The data is made up. A fixed seed means you get the same data every time."""
import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

OUT = Path(__file__).parent / "sample_data"
OUT.mkdir(exist_ok=True)
random.seed(42)

cities = ["Hyderabad", "Bengaluru", "Chennai", "Mumbai", "Pune", "Delhi"]
segments = ["Retail", "Wholesale", "Corporate"]
first = ["Asha", "Ravi", "Meera", "Kiran", "Divya", "Arjun", "Neha", "Suresh", "Lakshmi", "Vikram",
         "Anita", "Rahul", "Pooja", "Sanjay", "Deepa", "Manoj"]
last = ["Reddy", "Sharma", "Iyer", "Nair", "Patel", "Rao", "Gupta", "Menon", "Das", "Khan"]

customers = []
names = set()
while len(customers) < 40:
    nm = f"{random.choice(first)} {random.choice(last)}"
    if nm in names:
        continue
    names.add(nm)
    joined = date(2023, 1, 1) + timedelta(days=random.randint(0, 1000))
    customers.append([len(customers) + 1, nm, random.choice(cities), random.choice(segments), joined.isoformat()])
customers = pd.DataFrame(customers, columns=["customer_id", "customer_name", "city", "segment", "joined_on"])

products = pd.DataFrame(
    [
        [1, "Office chair", "Furniture", 6500, 18],
        [2, "Standing desk", "Furniture", 18500, 18],
        [3, "Laser printer", "Electronics", 12500, 18],
        [4, "Toner cartridge", "Electronics", 3200, 18],
        [5, "Business laptop", "Electronics", 58000, 18],
        [6, "27 inch monitor", "Electronics", 14500, 18],
        [7, "Wireless keyboard", "Accessories", 1800, 18],
        [8, "Wireless mouse", "Accessories", 900, 18],
        [9, "Notebook pack", "Stationery", 450, 12],
        [10, "Pen box", "Stationery", 250, 12],
        [11, "Laptop backpack", "Accessories", 2400, 18],
        [12, "Wi-Fi router", "Electronics", 3800, 18],
    ],
    columns=["product_id", "product_name", "category", "unit_price", "gst_percent"],
)

start = date(2025, 4, 1)
rows = []
for i in range(1, 601):
    d = start + timedelta(days=random.randint(0, 364))
    status = random.choices(["Paid", "Pending", "Overdue", "Cancelled"], weights=[70, 12, 12, 6])[0]
    rows.append([
        f"INV-{i:04d}", d.isoformat(), (d + timedelta(days=30)).isoformat(),
        random.randint(1, 40), random.randint(1, 12), random.randint(1, 10),
        random.choice([0, 0, 5, 10]), status,
    ])
sales = pd.DataFrame(rows, columns=["invoice_id", "invoice_date", "due_date", "customer_id",
                                    "product_id", "quantity", "discount_percent", "payment_status"])

price = products.set_index("product_id")["unit_price"]
returns = []
reasons = ["Damaged", "Wrong item", "Quality issue", "Changed mind"]
for _, r in sales[sales.payment_status != "Cancelled"].iterrows():
    if random.random() < 0.08:
        net = r.quantity * price[r.product_id] * (1 - r.discount_percent / 100)
        rd = date.fromisoformat(r.invoice_date) + timedelta(days=random.randint(3, 25))
        returns.append([f"RET-{len(returns) + 1:03d}", r.invoice_id, rd.isoformat(),
                        random.choice(reasons), round(net * random.choice([1.0, 0.5]), 2)])
returns = pd.DataFrame(returns, columns=["return_id", "invoice_id", "return_date", "reason", "refund_amount"])

tables = {"customers": customers, "products": products, "sales": sales, "returns": returns}
for name, df in tables.items():
    df.to_csv(OUT / f"{name}.csv", index=False)
try:
    with pd.ExcelWriter(OUT / "finance_sample.xlsx") as xl:
        for name, df in tables.items():
            df.to_excel(xl, sheet_name=name, index=False)
except ImportError:
    print("openpyxl is not installed, so the Excel sample was skipped (pip install openpyxl).")
print({k: len(v) for k, v in tables.items()})
