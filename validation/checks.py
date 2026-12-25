"""Deterministic, read-only validation checks for the Contoso Retail migration demo (fictional data).

Every check returns a dict with exactly these keys:
    agent, layer, check, status, summary, sql, evidence (<= 10 row dicts), rows_checked
Status vocabulary: PASS / FAIL / WARN / MISSING / BLOCKED / APPROVED

Both databases are attached READ-ONLY (SQLite URI mode=ro + PRAGMA query_only). Nothing here writes data.
The AI layer (Copilot / Claude via MCP) only chooses which of these functions to call and summarises the
returned evidence - it never produces a result on its own.
"""
from __future__ import annotations

import contextlib
import csv
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LANDING = DATA / "landing"
LEGACY_EXPORT = LANDING / "legacy_export"
LAKEHOUSE_VOLUME = LANDING / "lakehouse_volume"
LEGACY_DB = DATA / "legacy_warehouse.db"
LAKEHOUSE_DB = DATA / "lakehouse.db"
REPORTS = DATA / "reports"
LEGACY_REPORT = REPORTS / "legacy_report_export.csv"
LAKEHOUSE_REPORT = REPORTS / "lakehouse_report_export.csv"

DATASETS = ("customers", "products", "stores", "sales")
PRIMARY_KEYS = {"customers": ["customer_id"], "products": ["product_id"], "stores": ["store_id"], "sales": ["txn_id"]}
DATE_PARTITIONED = {"sales": "sales_date"}  # other datasets land as daily full snapshots
APPROVED_COLUMNS = {
    "_load_ts": "lakehouse audit column (load timestamp)",
    "_rescued_data": "lakehouse audit column (rows/fields the loader could not parse)",
}
ROUNDING_TOLERANCE = 0.01
GOLD_TABLE = "gold_daily_store_sales"
GOLD_CONTRACT = [("store_id", "TEXT"), ("sales_date", "TEXT"), ("txn_count", "INTEGER"), ("total_amount", "REAL")]
GOLD_KEYS = ["store_id", "sales_date"]
PIPELINE_WINDOW_DAYS = 3
MAX_EVIDENCE = 10
STATUS_ORDER = ["PASS", "APPROVED", "WARN", "BLOCKED", "MISSING", "FAIL"]

LAYERS = [
    {"id": "Bronze", "label": "Landing / Bronze", "question": "Did every file arrive, complete and loadable?"},
    {"id": "Silver", "label": "Silver", "question": "Same schema, same rows, unique keys as legacy?"},
    {"id": "Gold", "label": "Gold", "question": "Do aggregates reconcile to legacy?"},
    {"id": "Power BI", "label": "Power BI", "question": "Does the business report show the same numbers?"},
    {"id": "Pipelines", "label": "Pipelines", "question": "Did the jobs run, fail or retry?"},
]

AGENTS = {
    "arrival-validator": {
        "title": "Arrival validator", "layers": ["Bronze"], "mcp_tool": "check_file_arrival",
        "description": "Compares partitions sent by the legacy platform with what landed in the lakehouse "
                       "volume: ARRIVED / MISSING / EMPTY_FILE / COUNT_MISMATCH, .csv extension, file size, row counts.",
    },
    "schema-validator": {
        "title": "Schema validator", "layers": ["Silver", "Gold"], "mcp_tool": "compare_schema",
        "description": "Column names and types, legacy vs Silver (PRAGMA table_info) and Gold vs its data contract. "
                       "Audit columns _load_ts/_rescued_data are APPROVED differences.",
    },
    "data-fidelity-validator": {
        "title": "Data fidelity validator", "layers": ["Silver", "Gold"], "mcp_tool": "compare_data_except",
        "description": "Row counts + row-level EXCEPT in both directions across the two databases (TRIM on text), "
                       "plus Gold vs legacy aggregate reconciliation.",
    },
    "key-duplicate-validator": {
        "title": "Key & duplicate validator", "layers": ["Silver", "Gold"], "mcp_tool": "check_duplicates_and_keys",
        "description": "Primary-key uniqueness (GROUP BY key HAVING COUNT(*) > 1), null/blank keys, referential integrity.",
    },
    "report-compare": {
        "title": "Report compare", "layers": ["Power BI"], "mcp_tool": "compare_report",
        "description": "Keyed compare of the two Power BI exports on (store_name case-insensitive, sales_date): "
                       "numbers > 0.01 FAIL, case-only labels WARN, rounding <= 0.01 ignored; plus report vs Gold.",
    },
    "pipeline-status": {
        "title": "Pipeline status", "layers": ["Pipelines"], "mcp_tool": "get_pipeline_status",
        "description": "Runs in the last 3 days: SUCCEEDED vs FAILED, retries, durations (information only - no SLA verdict).",
    },
}

ATTACH_PREAMBLE = ("-- ATTACH DATABASE 'data/legacy_warehouse.db' AS legacy;    -- opened read-only\n"
                   "-- ATTACH DATABASE 'data/lakehouse.db'        AS lakehouse; -- opened read-only\n")
REPORT_PREAMBLE = ("-- legacy_report / lakehouse_report = the two Power BI CSV exports, loaded into in-memory SQLite\n"
                   "-- ATTACH DATABASE 'data/lakehouse.db' AS lakehouse; -- opened read-only\n")


# ------------------------------------------------------------------ helpers
def worst(statuses) -> str:
    statuses = list(statuses)
    return max(statuses, key=STATUS_ORDER.index) if statuses else "PASS"


def result(agent, layer, check, status, summary, sql=None, evidence=None, rows_checked=0) -> dict:
    return {"agent": agent, "layer": layer, "check": check, "status": status, "summary": summary,
            "sql": sql, "evidence": list(evidence or [])[:MAX_EVIDENCE], "rows_checked": int(rows_checked or 0)}


def data_ready() -> bool:
    return all(p.exists() for p in (LEGACY_DB, LAKEHOUSE_DB, LEGACY_REPORT, LAKEHOUSE_REPORT, LEGACY_EXPORT))


def ensure_data() -> None:
    """Generate the fictional dataset if it is missing (stdout redirected so MCP stdio stays clean)."""
    if data_ready():
        return
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import generate_data  # noqa: PLC0415
    with contextlib.redirect_stdout(sys.stderr):
        generate_data.main(quiet=True)


def _ro_uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def connect() -> sqlite3.Connection:
    """In-memory connection with legacy + lakehouse attached read-only."""
    con = sqlite3.connect(":memory:", uri=True)
    con.row_factory = sqlite3.Row
    con.execute(f"ATTACH DATABASE '{_ro_uri(LEGACY_DB)}' AS legacy")
    con.execute(f"ATTACH DATABASE '{_ro_uri(LAKEHOUSE_DB)}' AS lakehouse")
    con.execute("PRAGMA query_only = ON")
    return con


def q(con: sqlite3.Connection, sql: str) -> list[dict]:
    return [dict(r) for r in con.execute(sql).fetchall()]


def _table_info(con, schema: str, table: str) -> list[tuple[str, str]]:
    return [(r["name"], (r["type"] or "").upper()) for r in con.execute(f"PRAGMA {schema}.table_info({table})")]


def _prioritise(rows: list[dict], is_bad) -> list[dict]:
    return [r for r in rows if is_bad(r)] + [r for r in rows if not is_bad(r)]


def _not_in(col: str, values: list[str]) -> str:
    return f"{col} NOT IN ({', '.join(repr(v) for v in values)})"


def _fmt_money(v) -> str:
    return f"{v:+.2f}" if v is not None else "n/a"


def _normalise(selection, allowed, label) -> list[str]:
    if selection in (None, "", "all", ["all"]):
        return list(allowed)
    items = [selection] if isinstance(selection, str) else list(selection)
    items = [i.strip().lower().removeprefix("silver_").removeprefix("bronze_") for i in items]
    items = ["gold" if i == GOLD_TABLE else i for i in items]
    bad = [i for i in items if i not in allowed]
    if bad:
        raise ValueError(f"Unknown {label}: {bad}. Allowed: {list(allowed)} or 'all'.")
    return items


# ======================================================= 1. arrival-validator
ARRIVAL_STATUS = {"ARRIVED": "PASS", "MISSING": "MISSING", "EMPTY_FILE": "FAIL", "COUNT_MISMATCH": "FAIL",
                  "BAD_EXTENSION": "FAIL", "UNEXPECTED_PARTITION": "WARN"}


def _csv_row_count(path: Path) -> int:
    if path.stat().st_size == 0:
        return 0
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        next(reader, None)
        return sum(1 for _ in reader)


def _partitions(base: Path, dataset: str) -> dict[str, list[Path]]:
    root = base / dataset
    if not root.exists():
        return {}
    return {p.name[3:]: sorted(f for f in p.iterdir() if f.is_file())
            for p in sorted(root.glob("dt=*")) if p.is_dir()}


def arrival_states(dataset: str) -> list[dict]:
    """One row per partition: what legacy sent vs what landed in the lakehouse volume."""
    sent, landed = _partitions(LEGACY_EXPORT, dataset), _partitions(LAKEHOUSE_VOLUME, dataset)
    rows = []
    for dt in sorted(set(sent) | set(landed)):
        lf, kf = sent.get(dt, []), landed.get(dt, [])
        row = {"partition": f"dt={dt}", "arrival_state": None,
               "legacy_rows": sum(_csv_row_count(f) for f in lf), "lakehouse_rows": None,
               "lakehouse_bytes": sum(f.stat().st_size for f in kf),
               "lakehouse_file": kf[0].relative_to(LANDING).as_posix() if kf else None}
        if dt not in sent:
            state = "UNEXPECTED_PARTITION"
        elif not kf:
            state = "MISSING"
        elif any(f.suffix.lower() != ".csv" for f in kf):
            state = "BAD_EXTENSION"
        elif any(f.stat().st_size == 0 for f in kf):
            state = "EMPTY_FILE"
            row["lakehouse_rows"] = 0
        else:
            row["lakehouse_rows"] = sum(_csv_row_count(f) for f in kf)
            state = "ARRIVED" if row["lakehouse_rows"] == row["legacy_rows"] else "COUNT_MISMATCH"
        row["arrival_state"] = state
        rows.append(row)
    return rows


def blocked_dates() -> dict[str, list[str]]:
    """Business dates that cannot be validated downstream because the partition never (fully) landed."""
    out = {}
    for ds in DATE_PARTITIONED:
        bad = [r["partition"][3:] for r in arrival_states(ds) if r["arrival_state"] in ("MISSING", "EMPTY_FILE")]
        if bad:
            out[ds] = bad
    return out


def run_arrival(datasets=None) -> list[dict]:
    agent, out = "arrival-validator", []
    for ds in _normalise(datasets, DATASETS, "dataset"):
        states = arrival_states(ds)
        status = worst(ARRIVAL_STATUS[s["arrival_state"]] for s in states) if states else "MISSING"
        counts: dict[str, list[str]] = {}
        for s in states:
            counts.setdefault(s["arrival_state"], []).append(s["partition"])
        parts = [f"{len(counts.get('ARRIVED', []))} ARRIVED"]
        parts += [f"{k}: {', '.join(v)}" for k, v in counts.items() if k != "ARRIVED"]
        kind = "daily full snapshot" if ds not in DATE_PARTITIONED else "one partition per business date"
        summary = f"{len(states)} partitions expected ({kind}); " + "; ".join(parts) + "."
        if status == "PASS":
            summary += " Files non-empty, .csv, row counts match."
        evidence = _prioritise(states, lambda r: r["arrival_state"] != "ARRIVED")
        out.append(result(agent, "Bronze", f"{ds}: legacy_export vs lakehouse_volume partitions", status, summary,
                          None, evidence, sum(s["legacy_rows"] for s in states)))

    # Bronze tables vs the files that actually landed
    con = connect()
    try:
        ev, sql_parts, total = [], [], 0
        for ds in _normalise(datasets, DATASETS, "dataset"):
            sql = f"SELECT _source_file, COUNT(*) AS rows_loaded FROM lakehouse.bronze_{ds} GROUP BY _source_file;"
            sql_parts.append(sql)
            loaded = {r["_source_file"]: r["rows_loaded"] for r in q(con, sql)}
            files = [f for fs in _partitions(LAKEHOUSE_VOLUME, ds).values() for f in fs if f.stat().st_size > 0]
            landed_rows = sum(_csv_row_count(f) for f in files)
            mismatched = [f.relative_to(LANDING).as_posix() for f in files
                          if loaded.get(f.relative_to(LANDING).as_posix()) != _csv_row_count(f)]
            total += sum(loaded.values())
            ev.append({"table": f"bronze_{ds}", "landed_files": len(files), "landed_rows": landed_rows,
                       "files_in_bronze": len(loaded), "bronze_rows": sum(loaded.values()),
                       "result": "MATCH" if not mismatched else f"MISMATCH ({len(mismatched)} files)"})
        bad = [e for e in ev if e["result"] != "MATCH"]
        status = "FAIL" if bad else "PASS"
        summary = (f"Bronze row counts equal the rows in every non-empty landed file ({len(ev)} tables)."
                   if not bad else f"{len(bad)} bronze table(s) do not match the landed files.")
        out.append(result(agent, "Bronze", "Bronze tables vs landed files", status, summary,
                          ATTACH_PREAMBLE + "\n".join(sql_parts), ev, total))
    finally:
        con.close()
    return out


# ========================================================= 2. schema-validator
def _compare_columns(expected, actual, expected_label) -> list[dict]:
    act, exp = dict(actual), dict(expected)
    rows = []
    for col, typ in expected:
        if col not in act:
            res = "MISSING_IN_LAKEHOUSE"
        elif act[col] != typ:
            res = "TYPE_MISMATCH"
        else:
            res = "MATCH"
        rows.append({"column": col, expected_label: typ, "lakehouse_type": act.get(col), "result": res})
    for col, typ in actual:
        if col not in exp:
            rows.append({"column": col, expected_label: None, "lakehouse_type": typ,
                         "result": "APPROVED" if col in APPROVED_COLUMNS else "UNEXPECTED_COLUMN"})
    return rows


def _schema_status(rows) -> tuple[str, str]:
    by = {}
    for r in rows:
        by.setdefault(r["result"], []).append(r)
    parts = []
    if "TYPE_MISMATCH" in by:
        parts.append(f"{len(by['TYPE_MISMATCH'])} type mismatch: " + ", ".join(
            f"{r['column']} expected {r.get('legacy_type') or r.get('contract_type')} but lakehouse has {r['lakehouse_type']}"
            for r in by["TYPE_MISMATCH"]))
    if "MISSING_IN_LAKEHOUSE" in by:
        parts.append("missing in lakehouse: " + ", ".join(r["column"] for r in by["MISSING_IN_LAKEHOUSE"]))
    if "UNEXPECTED_COLUMN" in by:
        parts.append("unexpected extra columns: " + ", ".join(r["column"] for r in by["UNEXPECTED_COLUMN"]))
    matched = len(by.get("MATCH", []))
    expected_n = sum(1 for r in rows if r["result"] != "APPROVED" and r["result"] != "UNEXPECTED_COLUMN")
    parts.append(f"{matched}/{expected_n} columns match name and type")
    if "APPROVED" in by:
        parts.append(f"{len(by['APPROVED'])} extra lakehouse columns are APPROVED audit columns ("
                     + ", ".join(r["column"] for r in by["APPROVED"]) + ")")
    if "TYPE_MISMATCH" in by or "MISSING_IN_LAKEHOUSE" in by:
        status = "FAIL"
    elif "UNEXPECTED_COLUMN" in by:
        status = "WARN"
    elif "APPROVED" in by:
        status = "APPROVED"
    else:
        status = "PASS"
    return status, "; ".join(parts) + "."


def run_schema(tables=None) -> list[dict]:
    agent, out = "schema-validator", []
    con = connect()
    try:
        for t in _normalise(tables, DATASETS + ("gold",), "table"):
            if t == "gold":
                sql = f"PRAGMA lakehouse.table_info({GOLD_TABLE});\n-- expected: data contract " + \
                      ", ".join(f"{c} {ty}" for c, ty in GOLD_CONTRACT)
                actual = _table_info(con, "lakehouse", GOLD_TABLE)
                if not actual:
                    out.append(result(agent, "Gold", f"{GOLD_TABLE}: schema vs data contract", "FAIL",
                                      f"{GOLD_TABLE} not found in lakehouse.", sql))
                    continue
                rows = _compare_columns(GOLD_CONTRACT, actual, "contract_type")
                status, summary = _schema_status(rows)
                out.append(result(agent, "Gold", f"{GOLD_TABLE}: schema vs data contract", status, summary, sql,
                                  _prioritise(rows, lambda r: r["result"] != "MATCH"), len(rows)))
                continue
            sql = f"{ATTACH_PREAMBLE}PRAGMA legacy.table_info({t});\nPRAGMA lakehouse.table_info(silver_{t});"
            legacy, silver = _table_info(con, "legacy", t), _table_info(con, "lakehouse", f"silver_{t}")
            if not silver:
                out.append(result(agent, "Silver", f"silver_{t}: columns & types vs legacy {t}", "FAIL",
                                  f"silver_{t} not found in lakehouse.", sql))
                continue
            rows = _compare_columns(legacy, silver, "legacy_type")
            status, summary = _schema_status(rows)
            out.append(result(agent, "Silver", f"silver_{t}: columns & types vs legacy {t}", status, summary, sql,
                              _prioritise(rows, lambda r: r["result"] not in ("MATCH",)), len(rows)))
    finally:
        con.close()
    return out


# ================================================== 3. data-fidelity-validator
def _select_lists(con, ds: str, trim: bool):
    legacy_cols = _table_info(con, "legacy", ds)
    silver = dict(_table_info(con, "lakehouse", f"silver_{ds}"))
    left, right, casts = [], [], []
    for col, typ in legacy_cols:
        if typ == "TEXT":
            expr = f"TRIM({col}) AS {col}" if trim else col
            left.append(expr)
            right.append(expr)
        else:
            left.append(col)
            if silver.get(col) == typ:
                right.append(col)
            else:
                right.append(f"CAST({col} AS {typ}) AS {col}")
                casts.append(col)
    missing = [c for c, _ in legacy_cols if c not in silver]
    return [c for c, _ in legacy_cols], left, right, casts, missing


def _except_sql(ds: str, left, right, where: str) -> tuple[str, str]:
    sep = ",\n       "
    lsel = f"SELECT {sep.join(left)}\nFROM legacy.{ds}{where}"
    rsel = f"SELECT {sep.join(right)}\nFROM lakehouse.silver_{ds}{where}"
    return f"{lsel}\nEXCEPT\n{rsel}", f"{rsel}\nEXCEPT\n{lsel}"


def _column_diffs(pk: list[str], cols: list[str], legacy_only: list[dict], lake_only: list[dict]) -> list[dict]:
    key = lambda r: tuple(r[k] for k in pk)  # noqa: E731
    lmap, kmap = {key(r): r for r in legacy_only}, {key(r): r for r in lake_only}
    out = []
    for k in sorted(set(lmap) | set(kmap)):
        lrow, krow = lmap.get(k), kmap.get(k)
        base = dict(zip(pk, k))
        if lrow and krow:
            for c in cols:
                if lrow[c] != krow[c]:
                    out.append({**base, "column": c, "legacy_value": lrow[c], "lakehouse_value": krow[c]})
        else:
            out.append({**base, "column": "(whole row)", "legacy_value": "present" if lrow else "absent",
                        "lakehouse_value": "present" if krow else "absent"})
    return out


def run_fidelity(datasets=None) -> list[dict]:
    agent, out = "data-fidelity-validator", []
    selection = _normalise(datasets, DATASETS + ("gold",), "dataset")
    blocked = blocked_dates()
    con = connect()
    try:
        for ds in [d for d in selection if d != "gold"]:
            pk = PRIMARY_KEYS[ds]
            skip = blocked.get(ds, [])
            date_col = DATE_PARTITIONED.get(ds)
            where = ""
            if skip and date_col:
                where = (f"\n-- scope excludes {', '.join(skip)}: partition not landed (BLOCKED, see arrival-validator)"
                         f"\nWHERE {_not_in(date_col, skip)}")
            cols, left, right, casts, missing = _select_lists(con, ds, trim=True)
            check = f"{ds}: row counts + EXCEPT both ways (legacy vs silver_{ds})"
            if missing:
                out.append(result(agent, "Silver", check, "BLOCKED",
                                  f"Cannot compare rows: silver_{ds} lacks legacy columns {missing} (schema defect).",
                                  None))
                continue
            scope = f" WHERE {_not_in(date_col, skip)}" if where else ""
            count_sql = (f"SELECT (SELECT COUNT(*) FROM legacy.{ds}{scope}) AS legacy_rows,\n"
                         f"       (SELECT COUNT(*) FROM lakehouse.silver_{ds}{scope}) AS lakehouse_rows")
            counts = q(con, count_sql)[0]
            lo_sql, ko_sql = _except_sql(ds, left, right, where)
            legacy_only, lake_only = q(con, lo_sql), q(con, ko_sql)
            diffs = _column_diffs(pk, cols, legacy_only, lake_only)
            gap = counts["lakehouse_rows"] - counts["legacy_rows"]

            summary = (f"Rows in scope: legacy {counts['legacy_rows']:,} vs silver {counts['lakehouse_rows']:,}"
                       f" ({gap:+d}). EXCEPT with TRIM on text: {len(legacy_only)} legacy-only, "
                       f"{len(lake_only)} lakehouse-only.")
            by_col: dict[str, int] = {}
            for d in diffs:
                by_col[d["column"]] = by_col.get(d["column"], 0) + 1
            if by_col:
                summary += " Differences by column: " + ", ".join(f"{c} x{n}" for c, n in by_col.items()) + "."
            if gap and not legacy_only and not lake_only:
                summary += (" A count gap with zero EXCEPT rows means exact duplicate rows "
                            "(EXCEPT is set-based and hides duplicates) - see key-duplicate-validator.")
            if casts:
                summary += (f" {', '.join(casts)} compared after CAST to the legacy type "
                            f"(the type mismatch itself is reported by schema-validator).")
            if skip and date_col:
                summary += f" Excluded (BLOCKED): {', '.join(skip)}."
            status = "FAIL" if (legacy_only or lake_only or gap) else "PASS"

            evidence = diffs
            sql_text = f"{ATTACH_PREAMBLE}{count_sql};\n\n-- legacy-only rows\n{lo_sql};\n\n-- lakehouse-only rows\n{ko_sql};"
            if date_col:
                per_date_sql = (f"SELECT l.{date_col}, l.legacy_rows, COALESCE(s.silver_rows, 0) AS silver_rows,\n"
                                f"       COALESCE(s.silver_rows, 0) - l.legacy_rows AS diff\n"
                                f"FROM (SELECT {date_col}, COUNT(*) AS legacy_rows FROM legacy.{ds} GROUP BY {date_col}) l\n"
                                f"LEFT JOIN (SELECT {date_col}, COUNT(*) AS silver_rows FROM lakehouse.silver_{ds} "
                                f"GROUP BY {date_col}) s USING ({date_col})\nORDER BY l.{date_col}")
                per_date = q(con, per_date_sql)
                for r in per_date:
                    r["result"] = ("BLOCKED" if r[date_col] in skip else
                                   "MATCH" if r["diff"] == 0 else "DIFF")
                if not diffs:
                    evidence = _prioritise(per_date, lambda r: r["result"] != "MATCH")
                sql_text += f"\n\n-- per-date row counts\n{per_date_sql};"
            out.append(result(agent, "Silver", check, status, summary, sql_text, evidence, counts["legacy_rows"]))

            # TRIM rule: whitespace-only differences are normalised, not defects
            _, raw_left, raw_right, _, _ = _select_lists(con, ds, trim=False)
            raw_lo_sql, _ = _except_sql(ds, raw_left, raw_right, where)
            raw_lo = q(con, raw_lo_sql)
            if len(raw_lo) > len(legacy_only):
                real_keys = {tuple(r[k] for k in pk) for r in legacy_only}
                ws_rows = [r for r in raw_lo if tuple(r[k] for k in pk) not in real_keys]
                silver_rows = {tuple(r[k] for k in pk): r for r in
                               q(con, f"SELECT * FROM lakehouse.silver_{ds}{where}")}
                ev, ws_cols = [], set()
                for r in ws_rows:
                    s = silver_rows.get(tuple(r[k] for k in pk), {})
                    for c in cols:
                        lv, sv = r[c], s.get(c)
                        if isinstance(lv, str) and lv != sv and isinstance(sv, str) and lv.strip() == sv.strip():
                            ws_cols.add(c)
                            ev.append({**{k: r[k] for k in pk}, "column": c, "legacy_value": f'"{lv}"',
                                       "lakehouse_value": f'"{sv}"',
                                       "note": f"{len(lv) - len(lv.rstrip())} trailing / {len(lv) - len(lv.lstrip())} leading spaces"})
                out.append(result(
                    agent, "Silver", f"{ds}: whitespace-only differences (TRIM rule)", "PASS",
                    f"{len(ws_rows)} legacy rows differ from silver only by leading/trailing spaces in "
                    f"{', '.join(sorted(ws_cols))}. TRIM rule applied -> not a defect.",
                    f"{ATTACH_PREAMBLE}-- same EXCEPT without TRIM; rows that disappear once TRIM is applied are whitespace-only\n{raw_lo_sql};",
                    ev, counts["legacy_rows"]))

            for d in (skip if date_col else []):
                bsql = (f"SELECT (SELECT COUNT(*) FROM legacy.{ds} WHERE {date_col} = '{d}') AS legacy_rows,\n"
                        f"       (SELECT COUNT(*) FROM lakehouse.silver_{ds} WHERE {date_col} = '{d}') AS lakehouse_rows")
                c = q(con, bsql)[0]
                out.append(result(agent, "Silver", f"{ds}: {d} not compared (partition not landed)", "BLOCKED",
                                  f"Cannot validate {ds} for {d}: the partition never landed in the lakehouse volume "
                                  f"(arrival MISSING). Legacy has {c['legacy_rows']:,} rows, silver has "
                                  f"{c['lakehouse_rows']:,}. Re-run after re-delivery; no result inferred.",
                                  f"{ATTACH_PREAMBLE}{bsql};", [{"sales_date": d, **c}], c["legacy_rows"]))

        if "gold" in selection:
            out.extend(_gold_vs_legacy(con, blocked.get("sales", [])))
    finally:
        con.close()
    return out


def _gold_vs_legacy(con, skip: list[str]) -> list[dict]:
    agent = "data-fidelity-validator"
    lw = f"\n  WHERE {_not_in('sales_date', skip)}  -- BLOCKED dates excluded" if skip else ""
    sql = f"""WITH legacy_agg AS (
  SELECT store_id, sales_date, COUNT(*) AS txn_count, ROUND(SUM(amount), 2) AS total_amount
  FROM legacy.sales{lw}
  GROUP BY store_id, sales_date
), gold AS (
  SELECT store_id, sales_date, txn_count, total_amount
  FROM lakehouse.{GOLD_TABLE}{lw}
)
SELECT l.store_id, l.sales_date,
       l.txn_count AS legacy_txn_count, g.txn_count AS gold_txn_count,
       l.total_amount AS legacy_total, g.total_amount AS gold_total,
       ROUND(COALESCE(g.total_amount, 0) - l.total_amount, 2) AS amount_diff
FROM legacy_agg l
LEFT JOIN gold g ON g.store_id = l.store_id AND g.sales_date = l.sales_date
WHERE g.store_id IS NULL
   OR g.txn_count <> l.txn_count
   OR ROUND(ABS(g.total_amount - l.total_amount), 6) > {ROUNDING_TOLERANCE}
UNION ALL
SELECT g.store_id, g.sales_date, NULL, g.txn_count, NULL, g.total_amount, g.total_amount
FROM gold g
LEFT JOIN legacy_agg l ON l.store_id = g.store_id AND l.sales_date = g.sales_date
WHERE l.store_id IS NULL"""
    scope = f" WHERE {_not_in('sales_date', skip)}" if skip else ""
    n_sql = f"SELECT COUNT(*) AS n FROM (SELECT 1 FROM legacy.sales{scope} GROUP BY store_id, sales_date)"
    rows = q(con, sql)
    compared = q(con, n_sql)[0]["n"]
    for r in rows:
        r["txn_diff"] = (r["gold_txn_count"] or 0) - (r["legacy_txn_count"] or 0)
    status = "FAIL" if rows else "PASS"
    if rows:
        detail = "; ".join(f"{r['store_id']} {r['sales_date']} txn {r['legacy_txn_count']} -> {r['gold_txn_count']} "
                           f"({r['txn_diff']:+d}), amount {_fmt_money(r['amount_diff'])}" for r in rows[:3])
        summary = (f"{compared} store-day rows compared: {compared - len(rows)} reconcile, {len(rows)} "
                   f"{'differs' if len(rows) == 1 else 'differ'} - {detail}.")
    else:
        summary = f"All {compared} store-day rows reconcile (txn_count exact, total within {ROUNDING_TOLERANCE})."
    if skip:
        summary += f" Excluded (BLOCKED): {', '.join(skip)}."
    out = [result(agent, "Gold", f"{GOLD_TABLE} vs legacy aggregates", status, summary,
                  ATTACH_PREAMBLE + sql + ";", rows, compared)]
    for d in skip:
        bsql = (f"SELECT (SELECT COUNT(DISTINCT store_id) FROM legacy.sales WHERE sales_date = '{d}') AS legacy_store_days,\n"
                f"       (SELECT COUNT(*) FROM lakehouse.{GOLD_TABLE} WHERE sales_date = '{d}') AS gold_rows")
        c = q(con, bsql)[0]
        out.append(result(agent, "Gold", f"{GOLD_TABLE}: {d} not compared (partition not landed)", "BLOCKED",
                          f"Gold has {c['gold_rows']} rows for {d} vs {c['legacy_store_days']} expected store-days: "
                          f"upstream sales partition never landed. Not a Gold defect; no result inferred.",
                          ATTACH_PREAMBLE + bsql + ";", [{"sales_date": d, **c}], c["legacy_store_days"]))
    return out


# ================================================== 4. key-duplicate-validator
def _key_check(con, table: str, keys: list[str], layer: str, has_load_ts: bool) -> dict:
    agent = "key-duplicate-validator"
    k = ", ".join(keys)
    extra = ""
    if table == "silver_sales":
        extra = ",\n       MIN(store_id) AS store_id, MIN(sales_date) AS sales_date"
    if has_load_ts:
        extra += ",\n       GROUP_CONCAT(_load_ts, ' | ') AS load_timestamps"
    dup_sql = (f"SELECT {k}, COUNT(*) AS copies{extra}\nFROM lakehouse.{table}\n"
               f"GROUP BY {k}\nHAVING COUNT(*) > 1\nORDER BY {k}")
    null_sql = (f"SELECT COUNT(*) AS null_or_blank_keys FROM lakehouse.{table}\nWHERE "
                + " OR ".join(f"{c} IS NULL OR TRIM({c}) = ''" for c in keys))
    total_sql = f"SELECT COUNT(*) AS total_rows FROM lakehouse.{table}"
    dups, nulls, total = q(con, dup_sql), q(con, null_sql)[0]["null_or_blank_keys"], q(con, total_sql)[0]["total_rows"]
    extra_rows = sum(d["copies"] - 1 for d in dups)
    status = "FAIL" if (dups or nulls) else "PASS"
    summary = f"{total:,} rows; {len(dups)} duplicate key value(s) ({extra_rows} extra rows); {nulls} null/blank keys."
    if dups and "store_id" in dups[0]:
        groups = sorted({(d["store_id"], d["sales_date"]) for d in dups})
        summary += " Duplicates concentrated in: " + ", ".join(f"{s} on {d}" for s, d in groups) + "."
    if dups and has_load_ts and all(len(set(d["load_timestamps"].split(" | "))) > 1 for d in dups):
        summary += " Each copy has a different _load_ts -> the same rows were written by two separate loads."
    if not dups and not nulls:
        summary = f"{total:,} rows; key ({k}) is unique and never null/blank."
    return result(agent, layer, f"{table}: key ({k}) unique & not null", status, summary,
                  f"{ATTACH_PREAMBLE}{dup_sql};\n\n{null_sql};\n\n{total_sql};", dups, total)


def run_keys(tables=None) -> list[dict]:
    agent, out = "key-duplicate-validator", []
    selection = _normalise(tables, DATASETS + ("gold",), "table")
    con = connect()
    try:
        for t in selection:
            if t == "gold":
                out.append(_key_check(con, GOLD_TABLE, GOLD_KEYS, "Gold", has_load_ts=False))
            else:
                out.append(_key_check(con, f"silver_{t}", PRIMARY_KEYS[t], "Silver", has_load_ts=True))
        if "sales" in selection:
            sql = """SELECT 'store_id' AS foreign_key, COUNT(*) AS orphan_rows
FROM lakehouse.silver_sales s LEFT JOIN lakehouse.silver_stores d ON d.store_id = s.store_id
WHERE d.store_id IS NULL
UNION ALL
SELECT 'product_id', COUNT(*)
FROM lakehouse.silver_sales s LEFT JOIN lakehouse.silver_products d ON d.product_id = s.product_id
WHERE d.product_id IS NULL
UNION ALL
SELECT 'customer_id', COUNT(*)
FROM lakehouse.silver_sales s LEFT JOIN lakehouse.silver_customers d ON d.customer_id = s.customer_id
WHERE d.customer_id IS NULL"""
            rows = q(con, sql)
            total = q(con, "SELECT COUNT(*) AS n FROM lakehouse.silver_sales")[0]["n"]
            bad = [r for r in rows if r["orphan_rows"]]
            out.append(result(agent, "Silver", "silver_sales: referential integrity (store, product, customer)",
                              "FAIL" if bad else "PASS",
                              ("Orphan foreign keys: " + ", ".join(f"{r['foreign_key']} x{r['orphan_rows']}" for r in bad))
                              if bad else "Every store_id, product_id and customer_id in silver_sales exists in its Silver dimension.",
                              ATTACH_PREAMBLE + sql + ";", rows, total))
    finally:
        con.close()
    return out


# ============================================================ 5. report-compare
def _report_connection() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:", uri=True)
    con.row_factory = sqlite3.Row
    for name, path in (("legacy_report", LEGACY_REPORT), ("lakehouse_report", LAKEHOUSE_REPORT)):
        con.execute(f"CREATE TABLE {name} (store_name TEXT, sales_date TEXT, total_sales REAL, txn_count INTEGER)")
        with path.open(newline="", encoding="utf-8") as f:
            con.executemany(f"INSERT INTO {name} VALUES (?, ?, ?, ?)",
                            [(r["store_name"], r["sales_date"], float(r["total_sales"]), int(r["txn_count"]))
                             for r in csv.DictReader(f)])
    con.execute(f"ATTACH DATABASE '{_ro_uri(LAKEHOUSE_DB)}' AS lakehouse")
    con.execute("PRAGMA query_only = ON")
    return con


JOINED_CTE = """WITH joined AS (
  SELECT s.store_id, l.sales_date,
         l.store_name AS legacy_store_name, k.store_name AS lakehouse_store_name,
         l.total_sales AS legacy_total, k.total_sales AS lakehouse_total,
         ROUND(k.total_sales - l.total_sales, 4) AS total_diff,
         l.txn_count AS legacy_txn_count, k.txn_count AS lakehouse_txn_count
  FROM legacy_report l
  JOIN lakehouse_report k
    ON LOWER(TRIM(k.store_name)) = LOWER(TRIM(l.store_name)) AND k.sales_date = l.sales_date
  LEFT JOIN lakehouse.silver_stores s ON LOWER(s.store_name) = LOWER(TRIM(l.store_name))
)
"""


def run_report() -> list[dict]:
    agent, out = "report-compare", []
    skip = blocked_dates().get("sales", [])
    con = _report_connection()
    try:
        n_legacy = q(con, "SELECT COUNT(*) AS n FROM legacy_report")[0]["n"]
        n_lake = q(con, "SELECT COUNT(*) AS n FROM lakehouse_report")[0]["n"]
        matched = q(con, JOINED_CTE + "SELECT COUNT(*) AS n FROM joined")[0]["n"]

        cov_sql = """SELECT 'legacy only' AS side, l.store_name, l.sales_date, l.total_sales, l.txn_count
FROM legacy_report l
LEFT JOIN lakehouse_report k
  ON LOWER(TRIM(k.store_name)) = LOWER(TRIM(l.store_name)) AND k.sales_date = l.sales_date
WHERE k.store_name IS NULL
UNION ALL
SELECT 'lakehouse only', k.store_name, k.sales_date, k.total_sales, k.txn_count
FROM lakehouse_report k
LEFT JOIN legacy_report l
  ON LOWER(TRIM(l.store_name)) = LOWER(TRIM(k.store_name)) AND l.sales_date = k.sales_date
WHERE l.store_name IS NULL
ORDER BY 3, 2"""
        cov = q(con, cov_sql)
        for r in cov:
            r["result"] = "BLOCKED" if (r["side"] == "legacy only" and r["sales_date"] in skip) else "FAIL"
        unexplained = [r for r in cov if r["result"] == "FAIL"]
        blocked_rows = [r for r in cov if r["result"] == "BLOCKED"]
        status = "FAIL" if unexplained else ("BLOCKED" if blocked_rows else "PASS")
        summary = (f"Legacy report {n_legacy} rows, lakehouse report {n_lake} rows; {matched} matched on "
                   f"(store_name case-insensitive, sales_date).")
        if blocked_rows:
            summary += (f" {len(blocked_rows)} legacy rows for {', '.join(sorted({r['sales_date'] for r in blocked_rows}))} "
                        f"are absent in the lakehouse report -> BLOCKED (sales partition never landed).")
        if unexplained:
            summary += f" {len(unexplained)} unexplained missing/extra rows -> FAIL."
        out.append(result(agent, "Power BI", "Report row coverage (keyed on store_name + sales_date)", status,
                          summary, REPORT_PREAMBLE + cov_sql + ";", cov, n_legacy))

        val_sql = JOINED_CTE + f"""SELECT * FROM joined
WHERE ROUND(ABS(total_diff), 6) > {ROUNDING_TOLERANCE} OR lakehouse_txn_count <> legacy_txn_count
ORDER BY sales_date, legacy_store_name"""
        vals = q(con, val_sql)
        if vals:
            detail = "; ".join(f"{r['legacy_store_name']} ({r['store_id']}) {r['sales_date']}: legacy {r['legacy_total']:.2f} "
                               f"vs lakehouse {r['lakehouse_total']:.2f} ({r['total_diff']:+.2f}), txn "
                               f"{r['legacy_txn_count']} vs {r['lakehouse_txn_count']}" for r in vals[:3])
            summary = f"{len(vals)} of {matched} matched rows differ beyond {ROUNDING_TOLERANCE}: {detail}."
        else:
            summary = f"All {matched} matched rows agree (total within {ROUNDING_TOLERANCE}, txn_count exact)."
        out.append(result(agent, "Power BI", "Report numbers: total_sales & txn_count", "FAIL" if vals else "PASS",
                          summary, REPORT_PREAMBLE + val_sql + ";", vals, matched))

        lab_sql = JOINED_CTE + """SELECT legacy_store_name, lakehouse_store_name, COUNT(*) AS rows_affected
FROM joined
WHERE legacy_store_name <> lakehouse_store_name
GROUP BY legacy_store_name, lakehouse_store_name"""
        labs = q(con, lab_sql)
        case_only = [r for r in labs if r["legacy_store_name"].strip().lower() == r["lakehouse_store_name"].strip().lower()]
        summary = ("Store labels identical." if not labs else
                   f"{len(case_only)} store label(s) differ only by case: " + ", ".join(
                       f"'{r['legacy_store_name']}' vs '{r['lakehouse_store_name']}' ({r['rows_affected']} rows)"
                       for r in case_only) + ". Numbers unaffected; cosmetic fix in the report model.")
        out.append(result(agent, "Power BI", "Report labels: store_name (case-only differences)",
                          "WARN" if labs else "PASS", summary, REPORT_PREAMBLE + lab_sql + ";", labs, matched))

        rnd_sql = JOINED_CTE + f"""SELECT store_id, sales_date, legacy_store_name, legacy_total, lakehouse_total, total_diff
FROM joined
WHERE ROUND(ABS(total_diff), 6) > 0 AND ROUND(ABS(total_diff), 6) <= {ROUNDING_TOLERANCE}"""
        rnd = q(con, rnd_sql)
        out.append(result(agent, "Power BI", f"Rounding differences (<= {ROUNDING_TOLERANCE}, ignored by design)", "PASS",
                          (f"{len(rnd)} rows differ by <= {ROUNDING_TOLERANCE} (rounding/display precision) - "
                           "ignored by design, listed for transparency.") if rnd else "No rounding-only differences.",
                          REPORT_PREAMBLE + rnd_sql + ";", rnd, matched))

        gold_sql = f"""SELECT k.store_name, k.sales_date, s.store_id,
       k.total_sales AS report_total, g.total_amount AS gold_total,
       k.txn_count AS report_txn_count, g.txn_count AS gold_txn_count
FROM lakehouse_report k
LEFT JOIN lakehouse.silver_stores s ON LOWER(s.store_name) = LOWER(TRIM(k.store_name))
LEFT JOIN lakehouse.{GOLD_TABLE} g ON g.store_id = s.store_id AND g.sales_date = k.sales_date
WHERE g.store_id IS NULL
   OR g.txn_count <> k.txn_count
   OR ROUND(ABS(g.total_amount - k.total_sales), 6) > {ROUNDING_TOLERANCE}"""
        gbad = q(con, gold_sql)
        summary = (f"{n_lake - len(gbad)}/{n_lake} lakehouse report rows reconcile to {GOLD_TABLE} (within "
                   f"{ROUNDING_TOLERANCE}) -> the report faithfully shows Gold; any report-vs-legacy difference "
                   f"originates upstream." if not gbad else
                   f"{len(gbad)} lakehouse report rows do not match {GOLD_TABLE} -> report/semantic-model defect.")
        out.append(result(agent, "Power BI", f"Lakehouse report vs {GOLD_TABLE}", "FAIL" if gbad else "PASS",
                          summary, REPORT_PREAMBLE + gold_sql + ";", gbad, n_lake))
    finally:
        con.close()
    return out


# =========================================================== 6. pipeline-status
def run_pipelines(days: int = PIPELINE_WINDOW_DAYS) -> list[dict]:
    agent, out = "pipeline-status", []
    con = connect()
    try:
        as_of = q(con, "SELECT MAX(substr(start_ts, 1, 10)) AS d FROM lakehouse.pipeline_runs")[0]["d"]
        if not as_of:
            return [result(agent, "Pipelines", "Pipeline runs", "BLOCKED", "pipeline_runs is empty - nothing to assess.")]
        start = (date.fromisoformat(as_of) - timedelta(days=max(1, int(days)) - 1)).isoformat()
        window = f"substr(start_ts, 1, 10) BETWEEN '{start}' AND '{as_of}'"
        sql = f"""SELECT job_name,
       COUNT(*) AS runs,
       SUM(status = 'SUCCEEDED') AS succeeded,
       SUM(status = 'FAILED') AS failed,
       (SELECT p2.status FROM lakehouse.pipeline_runs p2
         WHERE p2.job_name = p.job_name ORDER BY p2.start_ts DESC LIMIT 1) AS latest_status,
       MAX(start_ts) AS latest_start,
       ROUND(AVG((julianday(end_ts) - julianday(start_ts)) * 1440), 1) AS avg_minutes,
       ROUND(MAX((julianday(end_ts) - julianday(start_ts)) * 1440), 1) AS max_minutes
FROM lakehouse.pipeline_runs p
WHERE {window}
GROUP BY job_name
ORDER BY MIN(start_ts)"""
        jobs = q(con, sql)
        runs, failed = sum(j["runs"] for j in jobs), sum(j["failed"] for j in jobs)
        not_ok = [j for j in jobs if j["latest_status"] != "SUCCEEDED"]
        summary = (f"{len(jobs)} jobs, {runs} runs in {start}..{as_of}: {runs - failed} SUCCEEDED, {failed} FAILED. "
                   + ("Latest run of every job SUCCEEDED. " if not not_ok else
                      f"Latest run NOT succeeded: {', '.join(j['job_name'] for j in not_ok)}. ")
                   + "Durations shown for information only (no SLA verdict). "
                   "Note: SUCCEEDED proves the job ran, not that the data is complete.")
        out.append(result(agent, "Pipelines", f"Job run outcomes, last {days} days", "FAIL" if not_ok else "PASS",
                          summary, ATTACH_PREAMBLE + sql + ";", jobs, runs))

        rsql = f"""SELECT f.job_name, substr(f.start_ts, 1, 10) AS run_date,
       f.run_id AS failed_run_id, f.start_ts AS failed_start, f.end_ts AS failed_end, f.error_message,
       r.run_id AS retry_run_id, r.start_ts AS retry_start, r.status AS retry_status
FROM lakehouse.pipeline_runs f
LEFT JOIN lakehouse.pipeline_runs r
  ON r.job_name = f.job_name AND r.start_ts > f.start_ts
 AND substr(r.start_ts, 1, 10) = substr(f.start_ts, 1, 10)
WHERE f.status = 'FAILED' AND {window.replace('start_ts', 'f.start_ts')}
ORDER BY f.start_ts"""
        fails = q(con, rsql)
        unrecovered = [f for f in fails if f["retry_status"] != "SUCCEEDED"]
        if not fails:
            status, summary = "PASS", "No FAILED runs and no retries in the window."
        else:
            status = "FAIL" if unrecovered else "WARN"
            summary = "; ".join(
                f"{f['job_name']} FAILED on {f['run_date']} ({f['error_message']})"
                + (f" -> retried {f['retry_start'][11:16]}, {f['retry_status']}" if f["retry_run_id"] else " -> no retry")
                for f in fails) + "."
            if not unrecovered:
                summary += (" Recovered by retry. A retry after a partial commit can double-load rows: "
                            "check Silver keys for " + ", ".join(sorted({f['run_date'] for f in fails})) + ".")
        out.append(result(agent, "Pipelines", "Failed runs & retries", status, summary,
                          ATTACH_PREAMBLE + rsql + ";", fails, runs))
    finally:
        con.close()
    return out


# ================================================================ registry
AGENT_FUNCS = {
    "arrival-validator": run_arrival,
    "schema-validator": run_schema,
    "data-fidelity-validator": run_fidelity,
    "key-duplicate-validator": run_keys,
    "report-compare": run_report,
    "pipeline-status": run_pipelines,
}


def run_agent(name: str, **kwargs) -> list[dict]:
    """Run one agent's checks. Any error becomes an honest BLOCKED result - never a guessed PASS/FAIL."""
    if name not in AGENT_FUNCS:
        raise ValueError(f"Unknown agent '{name}'. Known: {list(AGENT_FUNCS)}")
    ensure_data()
    try:
        return AGENT_FUNCS[name](**kwargs)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        return [result(name, AGENTS[name]["layers"][0], "agent execution", "BLOCKED",
                       f"Could not run checks ({type(exc).__name__}: {exc}). Nothing was inferred.")]


def run_all() -> list[dict]:
    out = []
    for name in AGENT_FUNCS:
        out.extend(run_agent(name))
    return out


def row_counts() -> dict:
    """Legacy vs bronze vs silver row counts per dataset (read-only)."""
    ensure_data()
    con = connect()
    try:
        return {ds: {"legacy": q(con, f"SELECT COUNT(*) AS n FROM legacy.{ds}")[0]["n"],
                     "bronze": q(con, f"SELECT COUNT(*) AS n FROM lakehouse.bronze_{ds}")[0]["n"],
                     "silver": q(con, f"SELECT COUNT(*) AS n FROM lakehouse.silver_{ds}")[0]["n"]}
                for ds in DATASETS}
    finally:
        con.close()


def scope_info() -> dict:
    """Row counts plus the business-date range of the parallel run (read-only)."""
    counts = row_counts()
    con = connect()
    try:
        d = q(con, "SELECT MIN(sales_date) AS f, MAX(sales_date) AS t FROM legacy.sales")[0]
    finally:
        con.close()
    return {"row_counts": counts, "date_from": d["f"], "date_to": d["t"]}


def describe() -> dict:
    return {
        "project": "AI-assisted Data Migration Validation - Contoso Retail (fictional data)",
        "migration": "Legacy warehouse (old platform) -> Lakehouse (new platform, Databricks-style medallion)",
        "layers": [{**layer, "agents": [a for a, m in AGENTS.items() if layer["id"] in m["layers"]]} for layer in LAYERS],
        "agents": AGENTS,
        "statuses": {
            "PASS": "check ran and matched", "APPROVED": "difference exists but is an approved, documented exception",
            "WARN": "needs attention, not a data error", "BLOCKED": "could not be validated (input missing) - no result inferred",
            "MISSING": "expected file/partition did not arrive", "FAIL": "verified defect with evidence"},
        "rules": {
            "trim": "String columns are compared with TRIM (whitespace-only differences are not defects)",
            "approved_columns": APPROVED_COLUMNS, "rounding_tolerance": ROUNDING_TOLERANCE,
            "pipelines": "Durations are information only - no SLA verdict",
            "read_only": "Databases attached with mode=ro and PRAGMA query_only=ON",
        },
    }
