# AI-assisted Data Migration Validation - Contoso Retail (fictional data)

A self-contained, screen-shareable demo of **layer-by-layer validation for a data-platform migration**:
**Legacy warehouse (old platform) -> Lakehouse (new platform, Databricks-style medallion)**.

- Validate every layer so a problem is caught **where it starts**: Landing / Bronze -> Silver -> Gold -> Power BI report, plus pipeline run status.
- **Six specialist agents + one QA-lead router.** Checks are deterministic, read-only SQL / Python.
- The AI (Copilot / Claude via **MCP**) only **chooses and runs tools and summarises the evidence** - it never produces a result itself.
- Output: a sign-off verdict - **Pass / Pass-Conditional / Fail / Blocked** - with a root-cause chain and a ready-to-paste "QA status & comments".

> All company names, people, tables and numbers are fictional. This is a clean rebuild of an approach, written from scratch.

---

## Run it

| What | How |
|---|---|
| Web demo (recommended) | double-click **`RUN_DEMO.bat`** -> opens http://127.0.0.1:8765 |
| CLI table + evidence report | `python run_all.py` -> prints a table, writes `output/run_<timestamp>/results.json` + `results.html` |
| CI quality gate | `python run_all.py --gate` (exit code 1 when the verdict is Fail or Blocked) |
| Tests | `python -m pytest -q tests` or `python tests/test_checks.py` |
| Rebuild the data | `python generate_data.py` (fixed seed, idempotent) |
| Notebook walkthrough | open `notebooks/Layer_by_Layer_Validation.ipynb` (outputs are saved; re-runnable, stdlib only) |
| Slides | `slides/AI_Assisted_Validation_Demo.pptx` (rebuild: `python slides/build_slides.py`) |

`RUN_DEMO.bat` uses `%LOCALAPPDATA%\Programs\Python\Python312\python.exe` if present, otherwise `python`; it generates the
data if missing and starts the server on `127.0.0.1:8765` (local only). Stop it with Ctrl+C or by closing the window.

### MCP in VS Code (Copilot agent mode)
1. Open this folder in VS Code (`File > Open Folder...`).
2. `.vscode/mcp.json` registers the stdio server **qa-validation-demo**. Start it: Command Palette -> `MCP: List Servers` -> `qa-validation-demo` -> **Start** (or click *Start* above the entry in `mcp.json`). If your Python is elsewhere, edit `command` in `.vscode/mcp.json`.
3. Open Chat, choose the custom agent **qa-lead** (agents live in `.github/agents/`).
4. Ask: **"Give me sign-off"** - then try "Why is the S07 report number wrong?" or "Any duplicates in silver?".

### MCP in Claude Code
`.mcp.json` registers the same server. Run `claude` from this folder, approve the project server (`/mcp` to check), then ask the same questions.

### MCP tools (9)
`list_layers`, `check_file_arrival`, `compare_schema`, `compare_data_except`, `check_duplicates_and_keys`, `compare_report`,
`get_pipeline_status`, `ask_qa_lead(question)`, `get_signoff`. Each one calls `validation/checks.py` and returns JSON.

---

## Folder map

```
live_demo/
  RUN_DEMO.bat                 one-click launcher (web demo)
  generate_data.py             fictional data generator (fixed seed, stdlib only)
  run_all.py                   CLI: table + output/run_<ts>/results.json + results.html
  server.py                    local web server (stdlib http.server, 127.0.0.1:8765)
  requirements.txt             mcp, python-pptx (only for MCP server + slide builder)
  README.md  TALK_TRACK.md     this file; 10-minute screen-share script + interview Q&A
  validation/
    checks.py                  the six agents' deterministic, read-only checks
    qa_lead.py                 rule-based router + sign_off() + root-cause chains
  web/index.html               single self-contained page (no CDN, works offline)
  mcp_server/server.py         FastMCP stdio server "qa-validation-demo" (9 tools)
  .vscode/mcp.json             VS Code MCP registration
  .mcp.json                    Claude Code MCP registration
  .github/agents/*.agent.md    7 VS Code custom agents (qa-lead + 6 specialists)
  agents/*.agent.md            same 7 files, visible top-level copy for screen sharing
  notebooks/Layer_by_Layer_Validation.ipynb
  slides/build_slides.py       python-pptx builder -> AI_Assisted_Validation_Demo.pptx
  tests/test_checks.py         quality-gate tests (pytest or plain python)
  data/
    landing/legacy_export/<dataset>/dt=YYYY-MM-DD/part-0000.csv     what the old platform sent
    landing/lakehouse_volume/<dataset>/dt=YYYY-MM-DD/part-0000.csv  what arrived in the new platform
    legacy_warehouse.db        customers, products, stores, sales (source of truth)
    lakehouse.db               bronze_*, silver_*, gold_daily_store_sales, pipeline_runs
    reports/*.csv              "Power BI export" Daily Sales by Store, from each platform
    SEEDED_DEFECTS.md          ANSWER KEY - the deliberately seeded defects
```

---

## Layers, agents, checks

| Layer | Agent | Checks |
|---|---|---|
| Landing / Bronze | arrival-validator | partitions sent vs landed: ARRIVED / MISSING / EMPTY_FILE / COUNT_MISMATCH, `.csv`, size > 0, row counts; Bronze rows = landed rows |
| Silver, Gold | schema-validator | column names + types via `PRAGMA table_info`; `_load_ts` / `_rescued_data` = APPROVED; Gold vs data contract |
| Silver, Gold | data-fidelity-validator | row counts + `EXCEPT` both directions across `ATTACH`ed databases with `TRIM`; Gold vs legacy aggregates |
| Silver, Gold | key-duplicate-validator | `GROUP BY key HAVING COUNT(*) > 1`, null/blank keys, referential integrity |
| Power BI | report-compare | keyed on (store_name case-insensitive, sales_date): > 0.01 FAIL, case-only label WARN, <= 0.01 ignored; report vs Gold |
| Pipelines | pipeline-status | last 3 days: SUCCEEDED vs FAILED, retries, durations (information only - no SLA verdict) |

Every check returns `agent, layer, check, status, summary, sql (exact text run), evidence (<= 10 rows), rows_checked`.

**Statuses:** PASS, APPROVED (documented, accepted difference), WARN, BLOCKED (could not validate - nothing inferred), MISSING, FAIL.
**Verdict:** Fail if any FAIL/MISSING; Blocked if any BLOCKED (and no FAIL); Pass-Conditional if only WARN; otherwise Pass.

### What the demo finds (see `data/SEEDED_DEFECTS.md` for the answer key)
- **Headline root-cause chain:** `silver_sales_load` failed after a partial commit and was retried -> **4 duplicate `txn_id` rows in `silver_sales`** (store S07, 2026-12-10) - caught at **Silver** -> `gold_daily_store_sales` inflated (+4 txns) -> the Power BI number for that store-day is wrong (the report itself reconciles to Gold).
- Landing: `sales dt=2026-12-12` never arrived (MISSING -> that date is BLOCKED downstream instead of hundreds of false FAILs; the ingest job still said SUCCEEDED); `stores dt=2026-12-09` arrived as a 0-byte file.
- Silver: `silver_products.unit_price` TEXT vs legacy REAL (FAIL); 3 customers with a genuinely different email (FAIL); 20 names differing only by trailing spaces (TRIM rule - not a defect); audit columns APPROVED.
- Power BI: one label differs only by case (WARN); 3 totals differ by <= 0.01 (rounding - ignored).
- Overall verdict: **Fail**, 31 checks, 5 open defects.

---

## Guardrails
- **Read-only:** databases attached with SQLite `mode=ro` and `PRAGMA query_only = ON`; a test proves writes fail.
- **Evidence-backed:** every result carries its SQL and sample rows; nothing is summarised without evidence.
- **Never fabricate:** a failing check becomes BLOCKED with the error, never a guessed PASS/FAIL.
- **Honest router:** the web page's "Ask the QA Lead" uses a rule-based keyword router (predictable on screen). In VS Code the LLM chooses the MCP tools itself - same checks, same evidence.

## Requirements
- Python 3.10+ (tested with 3.12). The core demo uses only the standard library (`sqlite3`, `csv`, `json`, `http.server`, `random`).
- `pip install -r requirements.txt` only for the MCP server (`mcp`) and the slide builder (`python-pptx`). `pytest` is optional.
