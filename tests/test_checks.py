"""Quality-gate tests: every seeded defect is detected, clean items pass, approved/TRIM/rounding rules hold.

Run either way:
    python -m pytest -q tests
    python tests/test_checks.py
"""
from __future__ import annotations

import sqlite3
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from validation import checks, qa_lead  # noqa: E402


@lru_cache(maxsize=1)
def _all() -> tuple:
    checks.ensure_data()
    return tuple(checks.run_all())


def _one(agent: str, prefix: str) -> dict:
    found = [r for r in _all() if r["agent"] == agent and r["check"].startswith(prefix)]
    assert len(found) == 1, f"expected exactly one '{prefix}' check for {agent}, got {len(found)}"
    return found[0]


def test_result_contract():
    keys = {"agent", "layer", "check", "status", "summary", "sql", "evidence", "rows_checked"}
    for r in _all():
        assert set(r) == keys, r["check"]
        assert r["status"] in checks.STATUS_ORDER
        assert len(r["evidence"]) <= checks.MAX_EVIDENCE


# ---- Landing / Bronze
def test_missing_sales_partition_detected():
    r = _one("arrival-validator", "sales:")
    assert r["status"] == "MISSING"
    states = {e["partition"]: e["arrival_state"] for e in r["evidence"]}
    assert states["dt=2026-12-12"] == "MISSING"
    assert sum(s == "ARRIVED" for s in states.values()) == 6


def test_empty_stores_file_detected():
    r = _one("arrival-validator", "stores:")
    assert r["status"] == "FAIL"
    empty = [e for e in r["evidence"] if e["arrival_state"] == "EMPTY_FILE"]
    assert [e["partition"] for e in empty] == ["dt=2026-12-09"] and empty[0]["lakehouse_bytes"] == 0


def test_other_partitions_arrived_and_bronze_matches_files():
    for ds in ("customers", "products"):
        assert _one("arrival-validator", f"{ds}:")["status"] == "PASS"
    assert _one("arrival-validator", "Bronze tables vs landed files")["status"] == "PASS"


# ---- Silver schema
def test_unit_price_type_mismatch_is_fail():
    r = _one("schema-validator", "silver_products:")
    assert r["status"] == "FAIL"
    bad = [e for e in r["evidence"] if e["result"] == "TYPE_MISMATCH"]
    assert bad == [{"column": "unit_price", "legacy_type": "REAL", "lakehouse_type": "TEXT", "result": "TYPE_MISMATCH"}]


def test_audit_columns_are_approved_not_defects():
    for ds in ("customers", "stores", "sales"):
        r = _one("schema-validator", f"silver_{ds}:")
        assert r["status"] == "APPROVED"
        assert {e["column"] for e in r["evidence"] if e["result"] == "APPROVED"} == {"_load_ts", "_rescued_data"}
    assert _one("schema-validator", "gold_daily_store_sales:")["status"] == "PASS"


# ---- Silver fidelity
def test_trim_only_differences_not_flagged():
    r = _one("data-fidelity-validator", "customers: whitespace-only")
    assert r["status"] == "PASS" and r["summary"].startswith("20 legacy rows")
    real = _one("data-fidelity-validator", "customers: row counts")
    assert all(e["column"] != "full_name" for e in real["evidence"])


def test_three_real_email_differences():
    r = _one("data-fidelity-validator", "customers: row counts")
    assert r["status"] == "FAIL"
    assert len(r["evidence"]) == 3 and {e["column"] for e in r["evidence"]} == {"email"}


def test_products_and_stores_values_match():
    assert _one("data-fidelity-validator", "products: row counts")["status"] == "PASS"
    assert _one("data-fidelity-validator", "stores: row counts")["status"] == "PASS"


def test_sales_count_gap_is_duplicates_and_missing_date_blocked():
    r = _one("data-fidelity-validator", "sales: row counts")
    assert r["status"] == "FAIL" and "(+4)" in r["summary"] and "0 legacy-only, 0 lakehouse-only" in r["summary"]
    diff = {e["sales_date"]: e["diff"] for e in r["evidence"] if e["result"] == "DIFF"}
    assert diff == {"2026-12-10": 4}
    assert _one("data-fidelity-validator", "sales: 2026-12-12 not compared")["status"] == "BLOCKED"


# ---- Silver keys
def test_duplicates_in_silver_sales():
    r = _one("key-duplicate-validator", "silver_sales: key")
    assert r["status"] == "FAIL" and len(r["evidence"]) == 4
    assert {(e["store_id"], e["sales_date"], e["copies"]) for e in r["evidence"]} == {("S07", "2026-12-10", 2)}
    for table in ("silver_customers", "silver_products", "silver_stores", "gold_daily_store_sales"):
        assert _one("key-duplicate-validator", f"{table}: key")["status"] == "PASS"
    assert _one("key-duplicate-validator", "silver_sales: referential")["status"] == "PASS"


# ---- Gold
def test_gold_inflated_only_for_s07_2026_12_10():
    r = _one("data-fidelity-validator", "gold_daily_store_sales vs legacy")
    assert r["status"] == "FAIL" and len(r["evidence"]) == 1
    e = r["evidence"][0]
    assert (e["store_id"], e["sales_date"], e["txn_diff"]) == ("S07", "2026-12-10", 4) and e["amount_diff"] > 0


# ---- Power BI
def test_report_compare_rules():
    values = _one("report-compare", "Report numbers")
    assert values["status"] == "FAIL" and len(values["evidence"]) == 1
    assert (values["evidence"][0]["store_id"], values["evidence"][0]["sales_date"]) == ("S07", "2026-12-10")
    labels = _one("report-compare", "Report labels")
    assert labels["status"] == "WARN"
    assert labels["evidence"][0]["legacy_store_name"].upper() == labels["evidence"][0]["lakehouse_store_name"]
    rounding = _one("report-compare", "Rounding differences")
    assert rounding["status"] == "PASS" and len(rounding["evidence"]) == 3
    assert all(abs(e["total_diff"]) <= checks.ROUNDING_TOLERANCE for e in rounding["evidence"])
    assert _one("report-compare", "Lakehouse report vs")["status"] == "PASS"
    assert _one("report-compare", "Report row coverage")["status"] == "BLOCKED"


# ---- Pipelines
def test_pipeline_failed_then_retried():
    r = _one("pipeline-status", "Failed runs & retries")
    assert r["status"] == "WARN" and len(r["evidence"]) == 1
    e = r["evidence"][0]
    assert (e["job_name"], e["run_date"], e["retry_status"]) == ("silver_sales_load", "2026-12-10", "SUCCEEDED")
    assert _one("pipeline-status", "Job run outcomes")["status"] == "PASS"


# ---- QA lead
def test_signoff_fail_with_root_cause_chain():
    so = qa_lead.sign_off(list(_all()))
    assert so["verdict"] == "Fail"
    chain = so["root_cause_chain"]
    assert chain["caught_at"] == "Silver" and (chain["store_id"], chain["sales_date"]) == ("S07", "2026-12-10")
    assert [s["layer"] for s in chain["steps"]] == ["Pipelines", "Silver", "Gold", "Power BI"]
    assert len(so["open_defects"]) == 5


def test_verdict_rules():
    mk = lambda *s: [{"status": x} for x in s]  # noqa: E731
    assert qa_lead.verdict_for(mk("PASS", "APPROVED")) == "Pass"
    assert qa_lead.verdict_for(mk("PASS", "WARN")) == "Pass-Conditional"
    assert qa_lead.verdict_for(mk("PASS", "WARN", "BLOCKED")) == "Blocked"
    assert qa_lead.verdict_for(mk("BLOCKED", "MISSING")) == "Fail"


def test_router():
    assert qa_lead.route("Did all files arrive?")["agents"] == ["arrival-validator"]
    assert qa_lead.route("Any duplicates in silver?")["agents"] == ["key-duplicate-validator"]
    why = qa_lead.route("Why is the S07 report number wrong?")
    assert why["intent"] == "root-cause" and why["store_id"] == "S07" and "report-compare" in why["agents"]
    assert qa_lead.route("Give me sign-off")["intent"] == "signoff"


# ---- guardrail
def test_connections_are_read_only():
    con = checks.connect()
    try:
        for stmt in ("CREATE TABLE lakehouse.hack (x)", "DELETE FROM legacy.sales"):
            try:
                con.execute(stmt)
            except sqlite3.OperationalError:
                continue
            raise AssertionError(f"write succeeded: {stmt}")
    finally:
        con.close()


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}: {exc!r}")
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
