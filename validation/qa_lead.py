"""QA lead: routes a plain-English question to the specialist agents and turns their evidence into a sign-off.

The demo router is RULE-BASED (keyword patterns) so it behaves predictably on screen. In VS Code / Claude
Code the LLM reads the MCP tool descriptions and chooses the tools itself. Either way, every finding comes
from validation/checks.py - neither the router nor the LLM produces a result of its own.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

from . import checks

AGENT_ORDER = list(checks.AGENTS)

ROUTES = {
    "arrival-validator": [r"\bfiles?\b", r"\barriv\w*", r"\bland\w*", r"\bbronze\b", r"\bpartitions?\b",
                          r"\bmissing\b", r"\bempty\b", r"\bvolume\b", r"\bdeliver\w*"],
    "schema-validator": [r"\bschemas?\b", r"\bcolumns?\b", r"\bdata ?types?\b", r"\btypes?\b", r"\bcontract\b"],
    "data-fidelity-validator": [r"\bfidelity\b", r"\bexcept\b", r"\brow ?counts?\b", r"\bcounts?\b", r"\bmismatch\w*",
                                r"\bvalues?\b", r"\bemails?\b", r"\bdiff\w*", r"\breconcil\w*", r"\btrim\b",
                                r"\bwhitespace\b", r"\baggregates?\b"],
    "key-duplicate-validator": [r"\bdup\w*", r"\bkeys?\b", r"\bunique\w*", r"\bnulls?\b", r"\borphan\w*",
                                r"\bintegrity\b", r"\bpk\b"],
    "report-compare": [r"\breports?\b", r"\bpower ?bi\b", r"\bpbi\b", r"\bdashboards?\b", r"\bnumbers?\b",
                       r"\btotals?\b", r"\blabels?\b", r"\brounding\b"],
    "pipeline-status": [r"\bpipelines?\b", r"\bjobs?\b", r"\bruns?\b", r"\bretr\w*", r"\bfail(ed|ure|ures)?\b",
                        r"\bdurations?\b", r"\borchestrat\w*", r"\bschedul\w*"],
}
LAYER_FALLBACK = [
    (r"\bsilver\b", ["schema-validator", "data-fidelity-validator", "key-duplicate-validator"]),
    (r"\bgold\b", ["schema-validator", "data-fidelity-validator", "key-duplicate-validator"]),
]
SIGNOFF_PATTERNS = [r"sign[- ]?off", r"\bverdict\b", r"\bgo[- ]?live\b", r"\bready\b", r"\boverall\b",
                    r"\brelease\b", r"\beverything\b", r"\ball (agents|checks)\b"]
WHY_PATTERNS = [r"\bwhy\b", r"root[- ]?cause", r"\bcaused?\b", r"\bwrong\b", r"\bexplain\b", r"\bhow come\b",
                r"\btrace\b"]
UPSTREAM_TRACE = ["report-compare", "data-fidelity-validator", "key-duplicate-validator", "pipeline-status"]
LAYER_ORDER = [layer["id"] for layer in checks.LAYERS]

VERDICT_RULES = {
    "Fail": "at least one FAIL or MISSING check (verified defect with evidence)",
    "Blocked": "no FAIL/MISSING, but at least one check could not run (BLOCKED)",
    "Pass-Conditional": "only WARN items open (plus PASS/APPROVED)",
    "Pass": "every check PASS or APPROVED",
}
ROUTER_NOTE = ("Demo router is rule-based (keyword patterns), so it is predictable on screen. In VS Code / "
               "Claude Code the LLM chooses the MCP tools itself from their descriptions. In both cases the "
               "results come from the same deterministic, read-only checks.")


# ------------------------------------------------------------------ routing
def _hits(patterns, text) -> list[str]:
    out = []
    for p in patterns:
        m = re.search(p, text)
        if m:
            out.append(m.group(0))
    return out


def route(question: str) -> dict:
    text = (question or "").lower()
    matched = {a: h for a, pats in ROUTES.items() if (h := _hits(pats, text))}
    signoff, why = _hits(SIGNOFF_PATTERNS, text), _hits(WHY_PATTERNS, text)
    if signoff:
        intent, agents = "signoff", AGENT_ORDER
        reason = f"sign-off keywords {signoff} -> run all six agents, then sign_off()"
    elif why:
        intent = "root-cause"
        agents = [a for a in AGENT_ORDER if a in matched or a in UPSTREAM_TRACE]
        reason = (f"root-cause keywords {why} -> run the matched agents and trace upstream "
                  f"(report -> gold -> silver keys -> pipelines)")
    elif matched:
        intent, agents = "check", [a for a in AGENT_ORDER if a in matched]
        reason = "keyword match -> " + ", ".join(f"{a} {matched[a]}" for a in agents)
    else:
        layer_agents = []
        for pat, ags in LAYER_FALLBACK:
            if re.search(pat, text):
                layer_agents += [a for a in ags if a not in layer_agents]
        if layer_agents:
            intent, agents, reason = "check", layer_agents, "layer keyword -> agents covering that layer"
        else:
            intent, agents, reason = "overview", AGENT_ORDER, "no rule matched -> run all agents (overview)"
    store = re.search(r"\bs\d{2}\b", text)
    return {"mode": "rule-based keyword router (demo)", "intent": intent, "agents": list(agents),
            "matched_keywords": matched, "reason": reason,
            "store_id": store.group(0).upper() if store else None, "note": ROUTER_NOTE}


# --------------------------------------------------------- root-cause chains
def _get(results, agent, check_prefix):
    return next((r for r in results if r["agent"] == agent and r["check"].startswith(check_prefix)), None)


def _key(r) -> tuple[str, str]:
    return r["agent"], r["check"]


def root_cause_chains(results: list[dict]) -> list[dict]:
    """Link findings across layers using the evidence rows (store_id, sales_date, run_date)."""
    chains = []
    retry = _get(results, "pipeline-status", "Failed runs & retries")
    gold = _get(results, "data-fidelity-validator", checks.GOLD_TABLE + " vs legacy")
    report = _get(results, "report-compare", "Report numbers")
    report_vs_gold = _get(results, "report-compare", "Lakehouse report vs")

    # Chain type 1: duplicate load in Silver -> Gold -> Power BI
    for dup in [r for r in results if r["agent"] == "key-duplicate-validator"
                and r["layer"] == "Silver" and r["status"] == "FAIL"]:
        table = dup["check"].split(":")[0]
        groups: dict[tuple, list] = {}
        for e in dup["evidence"]:
            if e.get("store_id") and e.get("sales_date"):
                groups.setdefault((e["store_id"], e["sales_date"]), []).append(e)
        for (store, day), rows in sorted(groups.items()):
            steps, related = [], [_key(dup)]
            key_col = checks.PRIMARY_KEYS.get(table.removeprefix("silver_"), ["key"])[0]
            pipe_rows = [e for e in (retry["evidence"] if retry else [])
                         if e["run_date"] == day and e["job_name"].startswith(table)]
            if pipe_rows:
                f = pipe_rows[0]
                steps.append({"layer": "Pipelines", "status": retry["status"], "role": "trigger",
                              "finding": f"{f['job_name']} FAILED at {f['failed_start'][11:16]} on {day} after a partial "
                                         f"commit, then retried at {(f['retry_start'] or '')[11:16]} ({f['retry_status']})"})
                related.append(_key(retry))
            extra = sum(e["copies"] - 1 for e in rows)
            steps.append({"layer": "Silver", "status": "FAIL", "role": "origin - caught here",
                          "finding": f"{extra} {key_col} values loaded twice in {table} for {store} on {day} "
                                     f"(each copy has a different _load_ts)"})
            fid = _get(results, "data-fidelity-validator", table.removeprefix("silver_") + ": row counts")
            if fid and fid["status"] == "FAIL" and any(e.get("sales_date") == day and (e.get("diff") or 0) > 0
                                                         for e in fid["evidence"]):
                related.append(_key(fid))
            g = [e for e in (gold["evidence"] if gold else []) if e["store_id"] == store and e["sales_date"] == day]
            if g:
                e = g[0]
                steps.append({"layer": "Gold", "status": "FAIL", "role": "symptom",
                              "finding": f"{checks.GOLD_TABLE} {store}/{day} inflated: txn {e['legacy_txn_count']} -> "
                                         f"{e['gold_txn_count']} ({e['txn_diff']:+d}), total {e['amount_diff']:+.2f}"})
                related.append(_key(gold))
            p = [e for e in (report["evidence"] if report else []) if e["store_id"] == store and e["sales_date"] == day]
            if p:
                e = p[0]
                faithful = report_vs_gold and report_vs_gold["status"] == "PASS"
                steps.append({"layer": "Power BI", "status": "FAIL", "role": "symptom",
                              "finding": f"Report shows {e['lakehouse_total']:.2f} for {e['legacy_store_name']} on {day} vs "
                                         f"legacy {e['legacy_total']:.2f} ({e['total_diff']:+.2f})"
                                         + ("; report = Gold, so the report itself is not the defect" if faithful else "")})
                related.append(_key(report))
            parts = ["Duplicate load in Silver" + (" (from a retried pipeline run)" if pipe_rows else "")]
            parts += [s for s, ok in (("inflated Gold", g), ("wrong Power BI number", p)) if ok]
            detail = f"{extra} {key_col} values loaded twice in {table} for {store} on {day}"
            if g:
                detail += f"; Gold and report inflated by {g[0]['txn_diff']:+d} txns / {g[0]['amount_diff']:+.2f}"
            chains.append({
                "id": f"RC{len(chains) + 1}", "type": "duplicate-load", "headline": " -> ".join(parts),
                "detail": detail,
                "store_id": store, "sales_date": day, "extra_rows": extra, "caught_at": "Silver", "steps": steps,
                "related_checks": related,
                "fix": (f"Deduplicate {table} on {key_col}; make {pipe_rows[0]['job_name'] if pipe_rows else 'the load'} "
                        f"idempotent (MERGE/upsert on {key_col} instead of append); rebuild {checks.GOLD_TABLE} for {day}; "
                        f"refresh the report; re-run validation."),
            })

    # Chain type 2: partition never landed -> downstream checks BLOCKED (not hundreds of false FAILs)
    jobs = _get(results, "pipeline-status", "Job run outcomes")
    for arr in [r for r in results if r["agent"] == "arrival-validator" and r["status"] == "MISSING"]:
        ds = arr["check"].split(":")[0]
        for e in [e for e in arr["evidence"] if e.get("arrival_state") == "MISSING"]:
            day = e["partition"][3:]
            blocked = [r for r in results if r["status"] == "BLOCKED" and day in r["check"] + r["summary"]]
            steps = [{"layer": "Bronze", "status": "MISSING", "role": "origin - caught here",
                      "finding": f"{ds} dt={day} never landed in the lakehouse volume ({e['legacy_rows']} legacy rows)"}]
            for b in sorted(blocked, key=lambda r: LAYER_ORDER.index(r["layer"])):
                steps.append({"layer": b["layer"], "status": "BLOCKED", "role": "not validated",
                              "finding": b["check"]})
            job = next((j for j in (jobs["evidence"] if jobs else [])
                        if j["job_name"] == f"bronze_ingest_{ds}" and (j["latest_start"] or "")[:10] == day), None)
            if job and job["latest_status"] == "SUCCEEDED":
                steps.append({"layer": "Pipelines", "status": "PASS", "role": "misleading signal",
                              "finding": f"bronze_ingest_{ds} still reported SUCCEEDED on {day} - job status is not proof of data"})
            chains.append({
                "id": f"RC{len(chains) + 1}", "type": "missing-partition",
                "headline": f"{ds} dt={day} not landed -> {day} BLOCKED downstream ({len(blocked)} checks)",
                "detail": f"{e['legacy_rows']} legacy rows never reached the lakehouse; downstream checks for {day} "
                          f"report BLOCKED instead of false row-level FAILs"
                          + (f"; bronze_ingest_{ds} still SUCCEEDED" if job and job["latest_status"] == "SUCCEEDED" else ""),
                "dataset": ds, "sales_date": day, "caught_at": "Landing / Bronze", "steps": steps,
                "related_checks": [_key(arr)] + [_key(b) for b in blocked],
                "fix": f"Ask the source team to re-deliver {ds} dt={day}; add an arrival gate before bronze_ingest_{ds}; "
                       f"re-run the {day} checks.",
            })
    return chains


# ------------------------------------------------------------------ sign-off
def _recommend(r: dict) -> str:
    s = r["summary"]
    if "EMPTY_FILE" in s:
        return "Request a re-send of the empty partition; add a zero-byte file guard at landing."
    if "type mismatch" in s:
        return "Cast the column to the legacy type in the Silver load; add a schema-contract test to CI."
    if "EXCEPT" in s:
        return "Review the differing rows with the data owner; fix the Silver mapping; re-run fidelity."
    if r["agent"] == "pipeline-status":
        return "Investigate the failed job and its retry behaviour."
    return "Investigate with the evidence attached; fix and re-run the check."


def verdict_for(results: list[dict]) -> str:
    c = Counter(r["status"] for r in results)
    if c["FAIL"] or c["MISSING"]:
        return "Fail"
    if c["BLOCKED"]:
        return "Blocked"
    if c["WARN"]:
        return "Pass-Conditional"
    return "Pass"


def sign_off(results: list[dict] | None = None) -> dict:
    results = results if results is not None else checks.run_all()
    counts = Counter(r["status"] for r in results)
    verdict = verdict_for(results)
    by_layer = {layer: checks.worst(r["status"] for r in results if r["layer"] == layer)
                for layer in LAYER_ORDER if any(r["layer"] == layer for r in results)}
    chains = root_cause_chains(results)
    used = {k for ch in chains for k in ch["related_checks"]}

    defects = []
    for ch in chains:
        layers = [s["layer"] for s in ch["steps"] if s["role"] not in ("trigger", "misleading signal")]
        defects.append({"layers": " -> ".join(dict.fromkeys(layers)),
                        "title": ch["headline"], "detail": ch["detail"], "origin": ch["caught_at"], "fix": ch["fix"],
                        "status": "FAIL" if ch["type"] == "duplicate-load" else "MISSING"})
    others = [r for r in results if r["status"] in ("FAIL", "MISSING") and _key(r) not in used]
    for r in sorted(others, key=lambda r: LAYER_ORDER.index(r["layer"])):
        defects.append({"layers": r["layer"], "title": r["check"], "origin": r["layer"], "status": r["status"],
                        "detail": r["summary"], "fix": _recommend(r)})
    for i, d in enumerate(defects, 1):
        d["id"] = f"D{i}"

    warnings = [r for r in results if r["status"] == "WARN" and _key(r) not in used]
    blocked = [r for r in results if r["status"] == "BLOCKED"]
    approved = []
    schema_ok = [r["check"].split(":")[0] for r in results if r["agent"] == "schema-validator"
                 and any(e.get("result") == "APPROVED" for e in r["evidence"])]
    if schema_ok:
        approved.append(f"audit columns {', '.join(checks.APPROVED_COLUMNS)} in {len(schema_ok)} Silver tables (APPROVED)")
    for r in results:
        if r["check"].endswith("(TRIM rule)") and r["evidence"]:
            approved.append(f"TRIM rule: {r['summary'].split(' legacy rows')[0]} whitespace-only rows in "
                            f"{r['check'].split(':')[0]} not counted as defects")
        if r["check"].startswith("Rounding differences") and r["evidence"]:
            approved.append(f"rounding <= {checks.ROUNDING_TOLERANCE}: {len(r['evidence'])} report rows ignored by design")

    scope = checks.scope_info()
    rc = scope["row_counts"]
    notes = [f"{ch['sales_date']} not landed" for ch in chains if ch["type"] == "missing-partition"]
    notes += [f"+{ch['extra_rows']} duplicate rows on {ch['sales_date']}" for ch in chains if ch["type"] == "duplicate-load"]
    row_line = ", ".join(f"{ds} {v['legacy']:,}/{v['silver']:,}" for ds, v in rc.items())

    status_line = {"Fail": "FAIL - not ready for sign-off", "Blocked": "BLOCKED - cannot conclude yet",
                   "Pass-Conditional": "PASS-CONDITIONAL - sign-off with listed conditions",
                   "Pass": "PASS - ready for sign-off"}[verdict]
    count_txt = ", ".join(f"{counts[s]} {s}" for s in reversed(checks.STATUS_ORDER) if counts[s])
    lines = [
        f"QA status: {status_line}",
        f"Scope: Contoso Retail (fictional) legacy warehouse -> lakehouse; business dates {scope['date_from']}..{scope['date_to']}; "
        f"{len(rc)} datasets; {len(by_layer)} layers; {len(results)} checks ({count_txt}).",
        f"Row counts legacy/silver: {row_line}" + (f" ({'; '.join(notes)})" if notes else "") + ".",
        "Approved exclusions: " + ("; ".join(approved) if approved else "none") + ".",
        "Open defects:" if defects else "Open defects: none.",
    ]
    for d in defects:
        lines.append(f"  {d['id']} [{d['layers']}] {d['title']}" + (f" - {d['detail']}" if d.get("detail") else "")
                     + f" | Fix: {d['fix']}")
    if warnings:
        lines.append("Warnings: " + "; ".join(f"{w['check']} - {w['summary']}" for w in warnings))
    if blocked:
        lines.append(f"Blocked: {len(blocked)} checks could not be validated (input missing) - re-run after re-delivery.")
    if chains and chains[0]["type"] == "duplicate-load":
        lines.append(f"Headline: {chains[0]['headline']} - caught at {chains[0]['caught_at']}, where it starts.")

    reason = VERDICT_RULES[verdict]
    return {
        "verdict": verdict, "verdict_rule": reason, "verdict_rules": VERDICT_RULES,
        "counts": {s: counts[s] for s in checks.STATUS_ORDER if counts[s]}, "total_checks": len(results),
        "by_layer": by_layer, "root_cause_chain": chains[0] if chains else None, "root_cause_chains": chains,
        "open_defects": defects,
        "warnings": [{"layer": w["layer"], "check": w["check"], "summary": w["summary"]} for w in warnings],
        "blocked": [{"layer": b["layer"], "check": b["check"], "summary": b["summary"]} for b in blocked],
        "approved_exclusions": approved, "row_counts": rc, "qa_comment": "\n".join(lines),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------- ask
def _summarise(results: list[dict], agents: list[str]) -> str:
    lines = []
    for a in agents:
        rs = [r for r in results if r["agent"] == a]
        c = Counter(r["status"] for r in rs)
        lines.append(f"{a}: {len(rs)} checks (" + ", ".join(
            f"{c[s]} {s}" for s in reversed(checks.STATUS_ORDER) if c[s]) + ")")
        flagged = [r for r in rs if r["status"] != "PASS"]
        for r in flagged:
            lines.append(f"  - [{r['status']}] {r['check']}: {r['summary']}")
        if not flagged:
            lines.append("  - all checks PASS")
    return "\n".join(lines)


def ask(question: str) -> dict:
    r = route(question)
    results = []
    for a in r["agents"]:
        results.extend(checks.run_agent(a))
    out = {"question": question, "router": r, "results": results}
    if r["intent"] == "signoff":
        so = sign_off(results)
        out["signoff"] = so
        out["answer"] = f"Verdict: {so['verdict']} ({so['verdict_rule']}).\n\n{so['qa_comment']}"
    elif r["intent"] == "root-cause":
        chains = root_cause_chains(results)
        if r["store_id"]:
            chains = [c for c in chains if c.get("store_id") == r["store_id"]] or chains
        out["root_cause_chains"] = chains
        dup = [c for c in chains if c["type"] == "duplicate-load"]
        if dup and (not r["store_id"] or dup[0]["store_id"] == r["store_id"]):
            c = dup[0]
            out["answer"] = (f"Root cause ({c['store_id']} on {c['sales_date']}): {c['headline']}.\n"
                             + "\n".join(f"  {i}. [{s['layer']} | {s['status']} | {s['role']}] {s['finding']}"
                                         for i, s in enumerate(c["steps"], 1))
                             + f"\nCaught at: {c['caught_at']}. Fix: {c['fix']}")
        elif r["store_id"]:
            out["answer"] = (f"No cross-layer defect chain involves {r['store_id']} in the checks that ran.\n\n"
                             + _summarise(results, r["agents"]))
        else:
            out["answer"] = _summarise(results, r["agents"])
    else:
        out["answer"] = _summarise(results, r["agents"])
    return out
