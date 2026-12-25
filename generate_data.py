"""Generate the fictional Contoso Retail migration dataset (legacy warehouse -> lakehouse).

Creates, from a fixed random seed (safe to re-run; data/ is rebuilt every time):
  data/landing/legacy_export/<dataset>/dt=YYYY-MM-DD/part-0000.csv     what the old platform sent
  data/landing/lakehouse_volume/<dataset>/dt=YYYY-MM-DD/part-0000.csv  what arrived in the new platform
  data/legacy_warehouse.db   legacy warehouse (source of truth)
  data/lakehouse.db          bronze_*, silver_*, gold_daily_store_sales, pipeline_runs
  data/reports/*.csv         "Power BI export" of Daily Sales by Store from each platform
  data/SEEDED_DEFECTS.md     answer key for the deliberately seeded defects

Standard library only. All names, people and numbers are fictional.
"""
from __future__ import annotations

import csv
import random
import shutil
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

SEED = 20261206
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LANDING = DATA / "landing"
LEGACY_EXPORT = LANDING / "legacy_export"
LAKEHOUSE_VOLUME = LANDING / "lakehouse_volume"
REPORTS = DATA / "reports"
LEGACY_DB = DATA / "legacy_warehouse.db"
LAKEHOUSE_DB = DATA / "lakehouse.db"
DEFECTS_MD = DATA / "SEEDED_DEFECTS.md"

DATES = [(date(2026, 12, 6) + timedelta(days=i)).isoformat() for i in range(7)]

# ---- seeded defect parameters (documented in data/SEEDED_DEFECTS.md) --------
MISSING_PARTITION = ("sales", "2026-12-12")
EMPTY_PARTITION = ("stores", "2026-12-09")
DUP_STORE, DUP_DATE, DUP_COUNT = "S07", "2026-12-10", 4
CASE_LABEL_STORE = "S03"
TRIM_ROWS = 20
EMAIL_DIFF_ROWS = 3
ROUNDING_OFFSETS = (0.004, -0.003, 0.006)

COLUMNS = {
    "customers": [("customer_id", "TEXT"), ("full_name", "TEXT"), ("email", "TEXT"),
                  ("city", "TEXT"), ("signup_date", "TEXT"), ("loyalty_tier", "TEXT")],
    "products": [("product_id", "TEXT"), ("product_name", "TEXT"), ("category", "TEXT"),
                 ("unit_price", "REAL")],
    "stores": [("store_id", "TEXT"), ("store_name", "TEXT"), ("city", "TEXT"),
               ("region", "TEXT"), ("open_date", "TEXT")],
    "sales": [("txn_id", "TEXT"), ("sales_date", "TEXT"), ("store_id", "TEXT"),
              ("customer_id", "TEXT"), ("product_id", "TEXT"), ("quantity", "INTEGER"),
              ("unit_price", "REAL"), ("amount", "REAL")],
}
SNAPSHOT_DATASETS = ("customers", "products", "stores")  # daily full snapshot files
DATASETS = ("customers", "products", "stores", "sales")

STORES = [
    ("S01", "Northgate Plaza", "Northbridge", "North", "2014-04-12"),
    ("S02", "Market Cross", "Northbridge", "North", "2016-09-03"),
    ("S03", "Riverside Mall", "Eastmoor", "East", "2015-03-14"),
    ("S04", "Canal Wharf", "Eastmoor", "East", "2018-06-21"),
    ("S05", "Station Road", "Westhaven", "West", "2013-11-02"),
    ("S06", "Hilltop Retail Park", "Westhaven", "West", "2019-02-15"),
    ("S07", "Harbour Point", "Southvale", "South", "2017-08-30"),
    ("S08", "Old Town Square", "Southvale", "South", "2012-05-19"),
    ("S09", "Lakeview Centre", "Lakemont", "Central", "2020-10-10"),
    ("S10", "Elm Park", "Lakemont", "Central", "2021-03-27"),
    ("S11", "Maple Street", "Kingsmere", "North", "2016-01-08"),
    ("S12", "Southbank Arcade", "Kingsmere", "South", "2022-07-01"),
]
STORE_DAILY_MEAN = [78, 64, 85, 70, 66, 59, 74, 88, 69, 61, 72, 72]

CATEGORIES = {
    "Grocery": (["Basmati Rice 1kg", "Rolled Oats 500g", "Pasta Fusilli 500g", "Olive Oil 750ml",
                 "Ground Coffee 250g", "Green Tea 40 bags", "Honey 340g", "Peanut Butter 400g",
                 "Granola 750g", "Tomato Passata 500g"], (1.2, 9.5)),
    "Beverages": (["Sparkling Water 6x1L", "Orange Juice 1L", "Cola 2L", "Iced Tea 1.5L",
                   "Oat Drink 1L", "Energy Drink 4x250ml", "Lemonade 1.5L", "Cold Brew 330ml",
                   "Coconut Water 1L", "Apple Juice 1L"], (0.9, 6.5)),
    "Household": (["Laundry Liquid 2L", "Dish Soap 500ml", "Paper Towels 4pk", "Bin Bags 50pk",
                   "Sponge Pack 6", "Glass Cleaner 750ml", "Fabric Softener 1L", "Toilet Tissue 9pk",
                   "Kitchen Foil 30m", "Storage Boxes 3pk"], (1.5, 14.0)),
    "Personal Care": (["Shampoo 400ml", "Conditioner 400ml", "Toothpaste 100ml", "Body Wash 500ml",
                       "Hand Cream 75ml", "Deodorant 150ml", "Sunscreen SPF50", "Razor Pack 4",
                       "Lip Balm", "Face Wash 150ml"], (1.8, 16.0)),
    "Electronics": (["USB-C Cable 1m", "Wireless Earbuds", "Power Bank 10000mAh", "Phone Case",
                     "Bluetooth Speaker", "Smart Plug", "LED Desk Lamp", "HDMI Cable 2m",
                     "Wall Charger 20W", "Wireless Mouse"], (6.0, 89.0)),
    "Apparel": (["Cotton T-Shirt", "Running Socks 3pk", "Fleece Hoodie", "Rain Jacket", "Denim Jeans",
                 "Knit Beanie", "Sports Leggings", "Polo Shirt", "Wool Scarf", "Canvas Sneakers"], (5.0, 69.0)),
    "Home & Garden": (["Plant Pot 20cm", "Garden Gloves", "Scented Candle", "Throw Blanket",
                       "Cushion Cover", "Watering Can 5L", "Seed Starter Kit", "Photo Frame A4",
                       "Wall Clock", "Doormat"], (3.5, 39.0)),
    "Toys": (["Puzzle 500pc", "Building Blocks Set", "Plush Bear", "Card Game", "Remote Car",
              "Art Set", "Board Game Classic", "Bubble Wand", "Toy Kitchen Set", "Kite"], (4.0, 49.0)),
}

FIRST_NAMES = ["Alex", "Sam", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Jamie", "Avery", "Quinn",
               "Harper", "Rowan", "Elliot", "Skyler", "Reese", "Dakota", "Emerson", "Finley", "Hayden",
               "Parker", "Logan", "Cameron", "Drew", "Kendall", "Blake", "Sasha", "Robin", "Noel", "Ari", "Jules"]
LAST_NAMES = ["Smith", "Patel", "Garcia", "Nguyen", "Kim", "Brown", "Lopez", "Wilson", "Clark", "Lewis",
              "Walker", "Young", "Hall", "Allen", "King", "Wright", "Scott", "Green", "Baker", "Adams",
              "Nelson", "Hill", "Ramirez", "Campbell", "Mitchell", "Roberts", "Carter", "Phillips", "Evans", "Turner"]

# nightly batch: (job_name, scheduled start HH:MM, typical minutes)
JOBS = [
    ("bronze_ingest_customers", "22:00", 3.0), ("bronze_ingest_products", "22:02", 1.5),
    ("bronze_ingest_stores", "22:04", 1.0), ("bronze_ingest_sales", "22:06", 6.0),
    ("silver_customers_load", "22:20", 2.5), ("silver_products_load", "22:22", 1.5),
    ("silver_stores_load", "22:24", 1.0), ("silver_sales_load", "22:30", 9.0),
    ("gold_daily_store_sales_build", "23:20", 4.0), ("report_dataset_refresh", "23:40", 5.0),
]
PIPELINE_DAYS = DATES[-3:]


def _log(quiet: bool, msg: str) -> None:
    if not quiet:
        print(msg)


# ---------------------------------------------------------------- legacy data
def build_legacy_rows(rng: random.Random) -> dict:
    stores = [dict(zip([c for c, _ in COLUMNS["stores"]], s)) for s in STORES]

    products, n = [], 0
    for category, (items, (lo, hi)) in CATEGORIES.items():
        for item in items:
            n += 1
            products.append({"product_id": f"P{n:03d}", "product_name": item, "category": category,
                             "unit_price": round(rng.uniform(lo, hi), 2)})

    cities = sorted({s[2] for s in STORES})
    customers = []
    for i in range(1, 501):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        signup = date(2018, 1, 1) + timedelta(days=rng.randint(0, 3255))
        customers.append({
            "customer_id": f"C{i:04d}", "full_name": f"{first} {last}",
            "email": f"{first}.{last}{i}@example.com".lower(), "city": rng.choice(cities),
            "signup_date": signup.isoformat(),
            "loyalty_tier": rng.choices(["Standard", "Plus", "Premium"], [60, 30, 10])[0],
        })
    # legacy quirk: trailing spaces in full_name (CHAR padding) -> handled by the TRIM rule
    for c in rng.sample(customers, TRIM_ROWS):
        c["full_name"] = c["full_name"] + " " * rng.randint(1, 3)

    sales, seq = [], 0
    for d in DATES:
        for (store_id, *_), mean in zip(STORES, STORE_DAILY_MEAN):
            for _ in range(max(30, int(rng.gauss(mean, 9)))):
                seq += 1
                p = rng.choice(products)
                qty = rng.choices([1, 2, 3, 4, 5], [50, 25, 12, 8, 5])[0]
                sales.append({
                    "txn_id": f"T{seq:06d}", "sales_date": d, "store_id": store_id,
                    "customer_id": rng.choice(customers)["customer_id"], "product_id": p["product_id"],
                    "quantity": qty, "unit_price": p["unit_price"], "amount": round(qty * p["unit_price"], 2),
                })
    return {"customers": customers, "products": products, "stores": stores, "sales": sales}


def create_table(con: sqlite3.Connection, name: str, cols: list[tuple[str, str]]) -> None:
    con.execute(f"CREATE TABLE {name} ({', '.join(f'{c} {t}' for c, t in cols)})")


def insert_rows(con: sqlite3.Connection, name: str, cols: list[str], rows: list[dict]) -> None:
    con.executemany(f"INSERT INTO {name} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    [[r.get(c) for c in cols] for r in rows])


def write_legacy_db(legacy: dict) -> None:
    con = sqlite3.connect(LEGACY_DB)
    for ds in DATASETS:
        create_table(con, ds, COLUMNS[ds])
        insert_rows(con, ds, [c for c, _ in COLUMNS[ds]], legacy[ds])
    con.commit()
    con.close()


# --------------------------------------------------------------------- landing
def partition_rows(legacy: dict, ds: str, dt: str) -> list[dict]:
    if ds in SNAPSHOT_DATASETS:
        return legacy[ds]
    return [r for r in legacy[ds] if r["sales_date"] == dt]


def write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def write_landing(legacy: dict) -> None:
    for ds in DATASETS:
        cols = [c for c, _ in COLUMNS[ds]]
        for dt in DATES:
            rel = Path(ds) / f"dt={dt}" / "part-0000.csv"
            write_csv(LEGACY_EXPORT / rel, cols, partition_rows(legacy, ds, dt))
            if (ds, dt) == MISSING_PARTITION:
                continue
            target = LAKEHOUSE_VOLUME / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if (ds, dt) == EMPTY_PARTITION:
                target.write_bytes(b"")
            else:
                shutil.copyfile(LEGACY_EXPORT / rel, target)


# ------------------------------------------------------------------- lakehouse
def ts(dt: str, hhmm: str, plus_minutes: float = 0.0) -> str:
    base = datetime.fromisoformat(f"{dt} {hhmm}:00") + timedelta(minutes=plus_minutes)
    return base.strftime("%Y-%m-%d %H:%M:%S")


def write_lakehouse(rng: random.Random, legacy: dict) -> dict:
    con = sqlite3.connect(LAKEHOUSE_DB)
    facts: dict = {}

    # Bronze: raw as landed, everything TEXT, plus ingestion metadata
    bronze: dict[str, list[dict]] = {}
    for ds in DATASETS:
        cols = [c for c, _ in COLUMNS[ds]]
        create_table(con, f"bronze_{ds}", [(c, "TEXT") for c in cols] + [("_source_file", "TEXT"), ("_load_ts", "TEXT")])
        rows = []
        for part in sorted((LAKEHOUSE_VOLUME / ds).glob("dt=*/*.csv")):
            dt = part.parent.name[3:]
            if part.stat().st_size == 0:
                continue
            with part.open(newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    r["_source_file"] = part.relative_to(LANDING).as_posix()
                    r["_load_ts"] = ts(dt, "22:06", rng.uniform(0.5, 4))
                    r["_dt"] = dt
                    rows.append(r)
        insert_rows(con, f"bronze_{ds}", cols + ["_source_file", "_load_ts"], rows)
        bronze[ds] = rows

    audit = [("_load_ts", "TEXT"), ("_rescued_data", "TEXT")]

    # Silver dimensions: latest non-empty daily snapshot, cleaned
    def latest_snapshot(ds: str) -> list[dict]:
        last_dt = max(r["_dt"] for r in bronze[ds])
        return [dict(r) for r in bronze[ds] if r["_dt"] == last_dt]

    customers = latest_snapshot("customers")
    trimmed = [c["customer_id"] for c in customers if c["full_name"] != c["full_name"].strip()]
    email_changes = []
    candidates = [c for c in customers if c["customer_id"] not in trimmed]
    for c in rng.sample(candidates, EMAIL_DIFF_ROWS):
        first, last = c["full_name"].split()[0], c["full_name"].split()[-1]
        new_email = f"{first[0]}.{last}{rng.randint(10, 99)}@example.net".lower()
        email_changes.append((c["customer_id"], c["email"], new_email))
        c["email"] = new_email
    for c in customers:
        c["full_name"] = c["full_name"].strip()
        c["_load_ts"] = ts(DATES[-1], "22:20", 1.7)
    facts["trimmed"], facts["email_changes"] = sorted(trimmed), sorted(email_changes)
    create_table(con, "silver_customers", COLUMNS["customers"] + audit)
    insert_rows(con, "silver_customers", [c for c, _ in COLUMNS["customers"]] + ["_load_ts"], customers)

    products = latest_snapshot("products")
    for p in products:
        p["_load_ts"] = ts(DATES[-1], "22:22", 1.1)  # unit_price kept as the raw text value (seeded type defect)
    product_cols = [(c, "TEXT" if c == "unit_price" else t) for c, t in COLUMNS["products"]]
    create_table(con, "silver_products", product_cols + audit)
    insert_rows(con, "silver_products", [c for c, _ in COLUMNS["products"]] + ["_load_ts"], products)

    stores = latest_snapshot("stores")
    for s in stores:
        s["_load_ts"] = ts(DATES[-1], "22:24", 0.8)
    create_table(con, "silver_stores", COLUMNS["stores"] + audit)
    insert_rows(con, "silver_stores", [c for c, _ in COLUMNS["stores"]] + ["_load_ts"], stores)

    # Silver sales: typed; the 2026-12-10 retry double-loaded the first committed batch for S07
    sales = []
    for r in bronze["sales"]:
        s = {k: r[k] for k, _ in COLUMNS["sales"]}
        s["quantity"], s["unit_price"], s["amount"] = int(s["quantity"]), float(s["unit_price"]), float(s["amount"])
        s["_load_ts"] = ts(s["sales_date"], "23:04" if s["sales_date"] == DUP_DATE else "22:30", rng.uniform(0, 4) if s["sales_date"] == DUP_DATE else rng.uniform(5, 8))
        sales.append(s)
    dup_src = sorted((s for s in sales if s["store_id"] == DUP_STORE and s["sales_date"] == DUP_DATE),
                     key=lambda s: s["txn_id"])[:DUP_COUNT]
    dups = [dict(s, _load_ts=ts(DUP_DATE, "22:41", 0.6)) for s in dup_src]
    sales.extend(dups)
    sales.sort(key=lambda s: (s["txn_id"], s["_load_ts"]))
    facts["dup_txn_ids"] = [d["txn_id"] for d in dups]
    facts["dup_amount"] = round(sum(d["amount"] for d in dups), 2)
    create_table(con, "silver_sales", COLUMNS["sales"] + audit)
    insert_rows(con, "silver_sales", [c for c, _ in COLUMNS["sales"]] + ["_load_ts"], sales)

    # Gold
    create_table(con, "gold_daily_store_sales", [("store_id", "TEXT"), ("sales_date", "TEXT"),
                                                 ("txn_count", "INTEGER"), ("total_amount", "REAL")])
    con.execute("""INSERT INTO gold_daily_store_sales
                   SELECT store_id, sales_date, COUNT(*), ROUND(SUM(amount), 2)
                   FROM silver_sales GROUP BY store_id, sales_date ORDER BY sales_date, store_id""")

    # Orchestration history: last 3 nightly batches
    create_table(con, "pipeline_runs", [("job_name", "TEXT"), ("run_id", "TEXT"), ("start_ts", "TEXT"),
                                        ("end_ts", "TEXT"), ("status", "TEXT"), ("error_message", "TEXT")])
    runs = []
    for dt in PIPELINE_DAYS:
        for idx, (job, start, typical) in enumerate(JOBS, start=1):
            run_id = f"RUN-{dt.replace('-', '')}-{idx:02d}"
            if job == "silver_sales_load" and dt == DUP_DATE:
                runs.append((job, f"{run_id}-1", ts(dt, start), ts(dt, start, 11.9), "FAILED",
                             "Write interrupted after batch 1 of 3 was committed (executor lost). Auto-retry scheduled."))
                runs.append((job, f"{run_id}-2", ts(dt, "22:55"), ts(dt, "22:55", 13.5), "SUCCEEDED", None))
                continue
            dur = round(typical * rng.uniform(0.8, 1.3), 2)
            runs.append((job, f"{run_id}-1", ts(dt, start), ts(dt, start, dur), "SUCCEEDED", None))
    con.executemany("INSERT INTO pipeline_runs VALUES (?, ?, ?, ?, ?, ?)", runs)
    con.commit()
    con.close()
    return facts


# --------------------------------------------------------------------- reports
def write_reports(rng: random.Random) -> dict:
    REPORTS.mkdir(parents=True, exist_ok=True)
    cols = ["store_name", "sales_date", "total_sales", "txn_count"]

    con = sqlite3.connect(LEGACY_DB)
    legacy = con.execute("""SELECT st.store_name, s.sales_date, ROUND(SUM(s.amount), 2), COUNT(*)
                            FROM sales s JOIN stores st ON st.store_id = s.store_id
                            GROUP BY st.store_name, s.sales_date ORDER BY s.sales_date, st.store_name""").fetchall()
    con.close()
    write_csv(REPORTS / "legacy_report_export.csv", cols,
              [dict(zip(cols, (n, d, f"{t:.2f}", c))) for n, d, t, c in legacy])

    con = sqlite3.connect(LAKEHOUSE_DB)
    lake = con.execute("""SELECT st.store_id, st.store_name, g.sales_date, g.total_amount, g.txn_count
                          FROM gold_daily_store_sales g JOIN silver_stores st ON st.store_id = g.store_id
                          ORDER BY g.sales_date, st.store_name""").fetchall()
    con.close()
    eligible = [i for i, r in enumerate(lake) if r[0] not in (DUP_STORE, CASE_LABEL_STORE)]
    rounding = dict(zip(sorted(rng.sample(eligible, len(ROUNDING_OFFSETS))), ROUNDING_OFFSETS))
    out, facts = [], {"rounding_rows": [], "case_label": None}
    for i, (sid, name, d, total, cnt) in enumerate(lake):
        label = name.upper() if sid == CASE_LABEL_STORE else name
        if sid == CASE_LABEL_STORE:
            facts["case_label"] = (name, label)
        value = f"{total:.2f}"
        if i in rounding:
            value = f"{total + rounding[i]:.3f}"
            facts["rounding_rows"].append((name, d, f"{total:.2f}", value))
        out.append(dict(zip(cols, (label, d, value, cnt))))
    write_csv(REPORTS / "lakehouse_report_export.csv", cols, out)
    return facts


# ----------------------------------------------------------------- answer key
def write_answer_key(legacy: dict, facts: dict) -> None:
    legacy_s07 = [s for s in legacy["sales"] if s["store_id"] == DUP_STORE and s["sales_date"] == DUP_DATE]
    legacy_total = round(sum(s["amount"] for s in legacy_s07), 2)
    missing_rows = len([s for s in legacy["sales"] if s["sales_date"] == MISSING_PARTITION[1]])
    store_name = {s[0]: s[1] for s in STORES}
    em = "\n".join(f"  - {cid}: legacy `{old}` vs silver `{new}`" for cid, old, new in facts["email_changes"])
    rr = "\n".join(f"  - {n} / {d}: legacy {a} vs lakehouse {b}" for n, d, a, b in facts["rounding_rows"])
    text = f"""# SEEDED DEFECTS - ANSWER KEY (fictional data)

> This file is the **answer key** for the demo. The validation agents never read it;
> it exists so you (and the tests) can confirm every seeded defect is detected.
> Generated by `generate_data.py` (seed {SEED}). Business dates {DATES[0]} .. {DATES[-1]}.

## Data sizes (legacy warehouse = source of truth)
- customers {len(legacy['customers'])}, products {len(legacy['products'])}, stores {len(legacy['stores'])}, sales {len(legacy['sales'])}
- Landing: dimensions arrive as **daily full snapshots**; sales arrive as **one partition per business date**.
- Silver dimensions are built from the **latest non-empty snapshot**.

## 1. Landing / Bronze (arrival-validator)
| Item | Expected result |
|---|---|
| `sales/dt={MISSING_PARTITION[1]}` missing in `lakehouse_volume` ({missing_rows} legacy rows) | **MISSING** |
| `stores/dt={EMPTY_PARTITION[1]}/part-0000.csv` arrived as a 0-byte file | **EMPTY_FILE** (FAIL) |
| every other partition | ARRIVED, row counts match |

Downstream consequence (by design): {MISSING_PARTITION[1]} sales never reached Silver/Gold/report, so the
checks for that date report **BLOCKED** (cannot validate) instead of hundreds of row-level FAILs.
The `bronze_ingest_sales` job still shows SUCCEEDED for that night (0 new files) - job status is not proof of data.
The empty stores snapshot does not affect Silver (it uses the latest non-empty snapshot) but is still a landing defect.

## 2. Silver - schema (schema-validator)
- `silver_products.unit_price` is **TEXT**; legacy `products.unit_price` is **REAL** -> **FAIL** (type mismatch).
- `_load_ts`, `_rescued_data` exist only in the lakehouse -> **APPROVED** difference (audit columns, not a defect).
- Gold `gold_daily_store_sales` matches its data contract -> PASS.

## 3. Silver - data fidelity (data-fidelity-validator)
- {len(facts['trimmed'])} legacy `customers.full_name` values have trailing spaces; Silver is trimmed.
  With the **TRIM rule** these are **not** defects (reported as PASS / whitespace-only).
  Examples: {', '.join(facts['trimmed'][:5])} ...
- {len(facts['email_changes'])} customers have a genuinely different email in Silver -> **FAIL**:
{em}
- products values match once `unit_price` is cast to the legacy type (the type itself is the schema defect).

## 4. Silver - keys (key-duplicate-validator)
- `silver_sales` has **{len(facts['dup_txn_ids'])} duplicate txn_id rows** (each loaded twice) for store {DUP_STORE}
  ({store_name[DUP_STORE]}) on {DUP_DATE}: {', '.join(facts['dup_txn_ids'])}. The two copies carry different `_load_ts`
  (failed run 22:41 and retry ~23:05). Row-level EXCEPT does **not** show them (set-based) - counts and PK checks do.

## 5. Gold
- `gold_daily_store_sales` {DUP_STORE} / {DUP_DATE} is inflated: legacy {len(legacy_s07)} txns / {legacy_total:.2f}
  vs gold {len(legacy_s07) + len(facts['dup_txn_ids'])} txns / {legacy_total + facts['dup_amount']:.2f}
  (+{len(facts['dup_txn_ids'])} txns, +{facts['dup_amount']:.2f}). All other compared gold rows reconcile.

## 6. Power BI report (report-compare)
- {store_name[DUP_STORE]} / {DUP_DATE}: lakehouse total differs from legacy by +{facts['dup_amount']:.2f} -> **FAIL** (same root cause).
- Label `{facts['case_label'][0]}` vs `{facts['case_label'][1]}` differs only by case -> **WARN**.
- Totals that differ by <= 0.01 (rounding) are ignored by design:
{rr}
- Lakehouse report vs Gold reconciles -> PASS (the report is faithful; the problem is upstream).

## 7. Pipelines (pipeline-status)
- `silver_sales_load` on {DUP_DATE}: one **FAILED** run (partial commit) then a **SUCCEEDED** retry -> WARN.
  This retry is what double-loaded the {DUP_COUNT} rows. All other jobs SUCCEEDED. Durations are info only (no SLA verdict).

## Expected sign-off
**Fail**. Headline root-cause chain:
`silver_sales_load retry (Pipelines) -> {DUP_COUNT} duplicate rows in silver_sales (Silver, origin) -> gold {DUP_STORE}/{DUP_DATE} inflated (Gold) -> report number wrong (Power BI)`.
"""
    DEFECTS_MD.write_text(text, encoding="utf-8")


def main(quiet: bool = False) -> dict:
    rng = random.Random(SEED)
    DATA.mkdir(parents=True, exist_ok=True)
    for p in (LANDING, REPORTS):
        if p.exists():
            shutil.rmtree(p)
    for p in (LEGACY_DB, LAKEHOUSE_DB):
        try:
            p.unlink(missing_ok=True)
        except PermissionError:
            sys.exit(f"Cannot replace {p.name}: it is open in another process (stop server.py first).")

    legacy = build_legacy_rows(rng)
    write_legacy_db(legacy)
    write_landing(legacy)
    facts = write_lakehouse(rng, legacy)
    facts.update(write_reports(rng))
    write_answer_key(legacy, facts)
    summary = {ds: len(legacy[ds]) for ds in DATASETS}
    _log(quiet, "Generated fictional Contoso Retail data in " + str(DATA))
    _log(quiet, "  legacy rows: " + ", ".join(f"{k}={v}" for k, v in summary.items()))
    _log(quiet, f"  seeded duplicates: {facts['dup_txn_ids']}  email diffs: {len(facts['email_changes'])}  "
                f"trim-only names: {len(facts['trimmed'])}")
    _log(quiet, "  answer key: data/SEEDED_DEFECTS.md")
    return summary


if __name__ == "__main__":
    main()
