# Talk track - 10-minute screen share

> **Opening line:** "My client work is under NDA, so I rebuilt the same approach on fictional data — same checks, same agents, same guardrails."

Before the call: double-click `RUN_DEMO.bat` (browser opens on http://127.0.0.1:8765), open `slides/AI_Assisted_Validation_Demo.pptx`,
and open this folder in VS Code with the `qa-validation-demo` MCP server started. Close anything that shows client material.

---

## Running order (about 10 minutes)

| Time | Show | Do | Say |
|---|---|---|---|
| 0:00 | Slide 1 | - | Opening line. "One idea: validate every layer of a migration so a defect is caught where it starts, not in the business report." |
| 0:30 | Slide 2 | - | "Four layers plus pipelines. One specialist agent per concern; a QA lead routes questions and signs off. The checks are plain read-only SQL. The AI picks which tool to run and summarises - it never produces a number." |
| 1:30 | Slide 3 | - | "Each layer answers one question. Note the rules that kill false positives: approved audit columns, TRIM, rounding up to one cent, case-only labels as a warning." |
| 2:30 | Web page | Point at the grey layer tiles | "This is the local demo: legacy warehouse vs lakehouse, fictional Contoso Retail data. Nothing has run yet." |
| 2:50 | Web page | **Run all agents** | "31 checks, a few hundred milliseconds. Tiles go red/amber by worst status. Let's walk it left to right." |
| 3:10 | Arrival card | Expand **sales** and **stores** checks | "The 12-12 sales file never landed - MISSING. The 12-09 stores snapshot arrived as a zero-byte file. And the ingest job still said SUCCEEDED - job status is not proof of data." |
| 3:50 | Schema card | Expand **silver_products** | "unit_price is TEXT in the lakehouse, REAL in legacy - FAIL. The extra `_load_ts` / `_rescued_data` columns are APPROVED, so they never become noise." Show the PRAGMA SQL. |
| 4:30 | Fidelity card | Expand **customers** and the **TRIM** check | "A real cross-database EXCEPT both ways. Three customers have a different email - real defect. Twenty rows differ only by trailing spaces - TRIM rule, not a defect." |
| 5:10 | Fidelity card | Expand **sales: row counts** | "Here's the trap: count is +4 but EXCEPT shows zero rows. EXCEPT is set-based - it hides exact duplicates. That's why I never rely on EXCEPT alone." |
| 5:40 | Key card | Expand **silver_sales: key** | "The PK check finds four txn_ids loaded twice - all store S07 on 12-10 - and each copy has a different load timestamp: two separate loads." |
| 6:10 | Ask box | Chip **"Why is the S07 report number wrong?"** | "The QA lead traces upstream: report equals Gold, so the report is innocent; Gold is +4 txns / +164.24 vs legacy; origin is the Silver duplicate; trigger is the failed run plus auto-retry on 12-10. Caught at Silver - where it starts." Point at the honest note: "This router is rule-based on purpose; in VS Code the LLM picks the tools." |
| 7:00 | Sign-off panel | Chip **"Give me sign-off"** | "Verdict Fail, with the rule applied. Root-cause chain, five open defects, and the 12-12 scope BLOCKED - not 850 fake failures. This text is ready to paste into a status report." Click **Copy**. |
| 7:40 | VS Code | Chat -> agent **qa-lead** -> "Give me sign-off" | "Same tools through MCP. Watch the tool calls - the model calls `get_signoff` and quotes the JSON. If a tool fails it must say Blocked." Optionally open `agents/qa-lead.agent.md`: "the rules are written down: read-only, never fabricate, TRIM, approved diffs, no SLA verdict." |
| 8:40 | Terminal (optional) | `python run_all.py` then `python -m pytest -q tests` | "Same engine as a CLI with an HTML evidence report, and as a pytest quality gate - 18 tests assert every seeded defect is caught and clean items pass." |
| 9:10 | Slides 4-5 | - | STAR in 30 seconds (below), then guardrails. Close: "Deterministic checks, AI orchestrates, evidence for every number." |

**STAR in 30 seconds:** *Situation* - parallel run; one store-day in the sign-off report didn't match legacy.
*Task* - find where it starts and give a defensible sign-off. *Action* - report vs Gold (faithful) -> Gold vs legacy (off) ->
Silver EXCEPT 0 but count +4 -> PK check: 4 duplicates with two load timestamps -> matched to a failed run + retry.
*Result* - fixed at source (dedupe + idempotent MERGE on the key), rebuilt Gold, refreshed the report, re-validated; key and count checks kept as a CI gate.

**If something breaks live:** the CLI (`python run_all.py`) and the saved notebook outputs show the same evidence; the slides carry the story.
If the LLM is unavailable, say so and show the MCP tool JSON from the web page / CLI - "the model is optional; the evidence isn't."

---

## Likely interviewer questions

**1. Why deterministic checks instead of letting the LLM check the data?**
Because sign-off needs reproducible, auditable numbers. SQL gives the same answer every run and I can show the exact query.
An LLM can misread or invent a number, and it can't scale to millions of rows anyway. So the model does what it's good at -
choosing the next check from a plain-English question and summarising evidence - and the numbers always come from SQL.

**2. How does MCP work here?**
MCP is a standard protocol that exposes tools to an AI client. My server registers nine tools (`check_file_arrival`,
`compare_data_except`, `get_signoff`, ...) over stdio. VS Code / Claude reads the tool names and docstrings, decides which to
call, calls them, and gets JSON back. The custom agent files add the rules: read-only, never fabricate, report Blocked honestly.

**3. How would you scale this to Databricks / PySpark?**
The logic doesn't change: same SQL through `spark.sql(...)`, `exceptAll` for row-level diffs, `groupBy().count().filter()` for
duplicates, `DESCRIBE`/`information_schema` for schema. For big tables: compare partition-by-partition, use hash/aggregate
checks first (counts, sums, row hashes per partition) and only run row-level EXCEPT where the aggregates disagree; run as a
Databricks job after each load and write results to a Delta table that feeds the dashboard.

**4. How do you avoid false positives / handle approved differences?**
Rules are explicit and versioned, not ad hoc: audit columns are APPROVED, text is compared with TRIM, numeric totals have a
0.01 tolerance, case-only labels are WARN, values are compared after casting to the legacy type (the type problem is reported
once, by the schema check). And if an input never landed, downstream checks say BLOCKED instead of flooding the report with
row-level failures. Every exclusion is listed in the sign-off so nothing is hidden.

**5. How does sign-off work?**
Every check returns a status. Fail if any FAIL or MISSING; Blocked if something couldn't be validated; Pass-Conditional if only
warnings remain; otherwise Pass. The QA lead also links evidence across layers (same store and date, same load timestamps,
same run date) to build the root-cause chain, groups symptoms under the origin, and writes the "QA status & comments" text.

**6. How would you add this to CI with pytest?**
It already is a quality gate: `tests/test_checks.py` asserts each known defect is detected and clean items pass, and
`run_all.py --gate` returns a non-zero exit code on Fail/Blocked. In a pipeline: run after each deployment/load in a test
environment, publish `results.html` as a build artifact, block promotion on Fail, and add a regression test for every defect found.

**7. What would you improve next?**
Hash-based row comparison for very large tables; reconciliation results persisted to a table with trends over time;
configurable rules per table in YAML instead of code; data-contract tests generated from the schema; alerting on BLOCKED
inputs before the business day starts; and an LLM-written first draft of the defect ticket - with the evidence attached, never instead of it.

**8. How did you lead the team on this?** *(answer from your own experience; keep client details out)*
Framework: I defined the layer model and the status vocabulary first so everyone reported the same way; split ownership by
layer/agent; agreed the approved-difference rules with the business up front; made "no evidence, no status" the rule; ran a
short daily triage on the sign-off output - root causes first, symptoms grouped under them; and turned every defect we found
into an automated check so it could never come back silently.

---

**Confidentiality reminders:** say "a client programme" - no client, employer, platform-account or real table names. Everything on screen is fictional Contoso Retail data.
