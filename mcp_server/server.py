"""MCP server "qa-validation-demo" (stdio) - exposes the deterministic validation checks as tools.

Used from VS Code (.vscode/mcp.json) or Claude Code (.mcp.json). The LLM chooses which tool to call and
summarises the JSON it gets back; every number in that JSON comes from read-only SQL/Python in
validation/checks.py. Nothing is written to stdout except the MCP protocol itself.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from validation import checks, qa_lead  # noqa: E402

mcp = FastMCP(
    "qa-validation-demo",
    instructions=(
        "Data-migration validation for the fictional Contoso Retail migration (legacy warehouse -> lakehouse "
        "medallion). Tools run deterministic, read-only checks and return JSON evidence. Never invent a "
        "result: report only what the tools return, quote statuses exactly (PASS/FAIL/WARN/MISSING/BLOCKED/"
        "APPROVED), and say BLOCKED when a check could not run."
    ),
)


def _dump(obj) -> str:
    return json.dumps(obj, indent=2, default=str)


def _run(agent: str, **kwargs) -> str:
    try:
        return _dump({"agent": agent, "results": checks.run_agent(agent, **kwargs)})
    except ValueError as exc:
        return _dump({"agent": agent, "error": str(exc)})


@mcp.tool()
def list_layers() -> str:
    """List the validation layers (Landing/Bronze, Silver, Gold, Power BI, Pipelines), the six specialist
    agents with the MCP tool each one uses, the status vocabulary and the comparison rules (TRIM, approved
    audit columns, rounding tolerance, duration-only pipeline checks). Call this first if unsure which tool fits."""
    return _dump(checks.describe())


@mcp.tool()
def check_file_arrival(dataset: str = "all") -> str:
    """arrival-validator (Landing/Bronze). Compare partitions sent by the legacy platform (legacy_export) with
    what landed in the lakehouse volume: ARRIVED / MISSING / EMPTY_FILE / COUNT_MISMATCH, .csv extension,
    file size > 0, row counts; plus Bronze table row counts vs landed files.
    Use for: "did all files arrive?", "missing partition", "empty file", "landing", "bronze".
    dataset: "all" (default) or one of customers, products, stores, sales."""
    return _run("arrival-validator", datasets=dataset)


@mcp.tool()
def compare_schema(table: str = "all") -> str:
    """schema-validator (Silver, Gold). Compare column names and types legacy vs Silver using PRAGMA
    table_info, and Gold vs its data contract. _load_ts and _rescued_data are APPROVED lakehouse audit columns
    (not defects); a real type difference is FAIL.
    Use for: "schema", "columns", "data types", "type mismatch".
    table: "all" (default) or one of customers, products, stores, sales, gold."""
    return _run("schema-validator", tables=table)


@mcp.tool()
def compare_data_except(dataset: str = "all") -> str:
    """data-fidelity-validator (Silver, Gold). Row counts plus row-level EXCEPT in BOTH directions between the
    attached legacy and lakehouse databases (legacy EXCEPT silver, silver EXCEPT legacy) with TRIM on text
    columns; whitespace-only differences are reported separately and are NOT defects. Also reconciles
    gold_daily_store_sales to legacy aggregates. Dates whose partition never landed are reported BLOCKED.
    Returns the exact SQL and sample differing rows.
    Use for: "do the rows match?", "row counts", "EXCEPT", "data differences", "gold reconciliation".
    dataset: "all" (default) or one of customers, products, stores, sales, gold."""
    return _run("data-fidelity-validator", datasets=dataset)


@mcp.tool()
def check_duplicates_and_keys(table: str = "all") -> str:
    """key-duplicate-validator (Silver, Gold). Primary-key uniqueness via
    SELECT key, COUNT(*) ... GROUP BY key HAVING COUNT(*) > 1, null/blank key checks, and referential
    integrity of silver_sales to its dimensions. Evidence includes the _load_ts of each duplicate copy.
    Use for: "duplicates", "primary key", "unique", "nulls", "orphans".
    table: "all" (default) or one of customers, products, stores, sales, gold."""
    return _run("key-duplicate-validator", tables=table)


@mcp.tool()
def compare_report() -> str:
    """report-compare (Power BI). Keyed compare of the legacy vs lakehouse "Daily Sales by Store" report
    exports on (store_name case-insensitive, sales_date): number differences > 0.01 are FAIL, case-only label
    differences are WARN, rounding differences <= 0.01 are ignored by design. Also reconciles the lakehouse
    report to gold_daily_store_sales to show whether a difference originates in the report or upstream.
    Use for: "report", "Power BI", "dashboard number", "totals"."""
    return _run("report-compare")


@mcp.tool()
def get_pipeline_status(days: int = 3) -> str:
    """pipeline-status (Orchestration). Job runs in the last N days (default 3): SUCCEEDED vs FAILED,
    retries, durations in minutes. Durations are information only - this tool gives NO SLA verdict.
    Use for: "pipelines", "jobs", "failed runs", "retries", "durations"."""
    return _run("pipeline-status", days=days)


@mcp.tool()
def ask_qa_lead(question: str) -> str:
    """QA-lead router. Routes a plain-English question to the right agent(s) with a rule-based keyword router,
    runs them, and returns router decision + results + a deterministic answer text (and the root-cause chain
    or sign-off when asked "why ..." or "sign-off"). Use when the user asks a broad question."""
    return _dump(qa_lead.ask(question))


@mcp.tool()
def get_signoff() -> str:
    """Run all six agents and return the sign-off: verdict (Pass / Pass-Conditional / Fail / Blocked) with the
    rule applied, status counts, worst status per layer, root-cause chain(s) linking evidence across layers,
    open defects, warnings, blocked items, approved exclusions and a ready-to-paste 'QA status & comments'."""
    results = checks.run_all()
    so = qa_lead.sign_off(results)
    return _dump(so)


if __name__ == "__main__":
    checks.ensure_data()
    mcp.run()  # stdio transport
