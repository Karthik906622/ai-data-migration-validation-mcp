"""Run the six validation agents + QA-lead sign-off from the command line.

    python run_all.py                 # all agents, compact table, writes output/run_<timestamp>/
    python run_all.py --agent report-compare
    python run_all.py --gate          # exit code 1 if the verdict is Fail or Blocked (CI quality gate)

Writes output/run_<timestamp>/results.json and results.html (self-contained evidence report).
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from validation import checks, qa_lead  # noqa: E402

STATUS_COLOURS = {"PASS": "#1a7f4b", "APPROVED": "#2563eb", "WARN": "#b7791f", "BLOCKED": "#6b7280",
                  "MISSING": "#c2410c", "FAIL": "#b91c1c"}
VERDICT_COLOURS = {"Pass": "#1a7f4b", "Pass-Conditional": "#b7791f", "Blocked": "#6b7280", "Fail": "#b91c1c"}


def _cut(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 3] + "..."


def print_table(results: list[dict], so: dict) -> None:
    header = f"{'STATUS':<9}{'LAYER':<10}{'AGENT':<25}{'CHECK':<58}SUMMARY"
    print(header)
    print("-" * len(header) + "-" * 50)
    for r in results:
        print(f"{r['status']:<9}{r['layer']:<10}{r['agent']:<25}{_cut(r['check'], 56):<58}{_cut(r['summary'], 70)}")
    print()
    print("By layer: " + " | ".join(f"{k}: {v}" for k, v in so["by_layer"].items()))
    print("Counts:   " + ", ".join(f"{k} {v}" for k, v in so["counts"].items()) + f"  (total {so['total_checks']})")
    print(f"VERDICT:  {so['verdict'].upper()}  ({so['verdict_rule']})")
    ch = so.get("root_cause_chain")
    if ch:
        print(f"\nRoot-cause chain ({ch['id']}): {ch['headline']}")
        for i, s in enumerate(ch["steps"], 1):
            print(f"  {i}. [{s['layer']} | {s['status']} | {s['role']}] {s['finding']}")
        print(f"  Caught at: {ch['caught_at']}.  Fix: {ch['fix']}")
    print("\nQA status & comments\n--------------------")
    print(so["qa_comment"])


def _evidence_table(rows: list[dict]) -> str:
    if not rows:
        return "<p class='muted'>No evidence rows (nothing to show).</p>"
    cols = list(dict.fromkeys(k for r in rows for k in r))
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{html.escape('' if r.get(c) is None else str(r.get(c)))}</td>" for c in cols)
                   + "</tr>" for r in rows)
    return f"<div class='scroll'><table class='ev'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def build_html(results: list[dict], so: dict, generated: str) -> str:
    def badge(s: str) -> str:
        return f"<span class='badge' style='background:{STATUS_COLOURS.get(s, '#444')}'>{html.escape(s)}</span>"

    rows = []
    for r in results:
        sql = (f"<details><summary>SQL run</summary><pre>{html.escape(r['sql'])}</pre></details>"
               if r["sql"] else "<p class='muted'>File-system check (no SQL).</p>")
        rows.append(f"""<tr><td>{badge(r['status'])}</td><td>{html.escape(r['layer'])}</td>
<td>{html.escape(r['agent'])}</td><td><b>{html.escape(r['check'])}</b><div>{html.escape(r['summary'])}</div>
{sql}<details><summary>Evidence ({len(r['evidence'])} rows, {r['rows_checked']:,} rows checked)</summary>
{_evidence_table(r['evidence'])}</details></td></tr>""")
    chain_html = ""
    for ch in so["root_cause_chains"]:
        steps = "".join(f"<li>{badge(s['status'])} <b>{html.escape(s['layer'])}</b> <i>({html.escape(s['role'])})</i> "
                        f"{html.escape(s['finding'])}</li>" for s in ch["steps"])
        chain_html += (f"<div class='chain'><h3>{html.escape(ch['id'])}: {html.escape(ch['headline'])}</h3><ol>{steps}</ol>"
                       f"<p><b>Caught at:</b> {html.escape(ch['caught_at'])} &nbsp; <b>Fix:</b> {html.escape(ch['fix'])}</p></div>")
    layers = "".join(f"<div class='tile' style='border-color:{STATUS_COLOURS.get(v)}'><div>{html.escape(k)}</div>{badge(v)}</div>"
                     for k, v in so["by_layer"].items())
    vcol = VERDICT_COLOURS.get(so["verdict"], "#444")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Validation evidence report - Contoso Retail (fictional)</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1f2937;background:#f8fafc}}
h1{{font-size:22px;margin:0}} .muted{{color:#6b7280;font-size:12px}}
.badge{{color:#fff;border-radius:10px;padding:2px 8px;font-size:11px;font-weight:600}}
.tiles{{display:flex;gap:10px;margin:14px 0}} .tile{{border:2px solid;border-radius:8px;padding:8px 14px;background:#fff}}
.verdict{{display:inline-block;color:#fff;background:{vcol};padding:6px 16px;border-radius:8px;font-size:20px;font-weight:700}}
table.main{{border-collapse:collapse;width:100%;background:#fff}} table.main td{{border-top:1px solid #e5e7eb;padding:8px;vertical-align:top;font-size:13px}}
table.ev{{border-collapse:collapse;font-size:11px;margin:6px 0}} table.ev td,table.ev th{{border:1px solid #e5e7eb;padding:3px 6px;text-align:left}}
table.ev th{{background:#f1f5f9}} pre{{background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;font-size:11px;white-space:pre-wrap}}
.chain{{background:#fff;border-left:4px solid #b91c1c;padding:6px 14px;margin:10px 0}} .scroll{{overflow-x:auto}}
.qa{{white-space:pre-wrap;background:#fff;border:1px solid #e5e7eb;padding:12px;font-family:Consolas,monospace;font-size:12px}}
</style></head><body>
<h1>AI-assisted Data Migration Validation - Contoso Retail (fictional data)</h1>
<p class="muted">Evidence report generated {html.escape(generated)} by run_all.py. Legacy warehouse -> Lakehouse (medallion).
Checks are deterministic and read-only; AI only orchestrates.</p>
<div class="verdict">Sign-off: {html.escape(so['verdict'])}</div> <span class="muted">{html.escape(so['verdict_rule'])}</span>
<div class="tiles">{layers}</div>
<h2>Root-cause chains</h2>{chain_html or '<p>None.</p>'}
<h2>QA status &amp; comments</h2><div class="qa">{html.escape(so['qa_comment'])}</div>
<h2>All checks ({len(results)})</h2>
<table class="main"><tbody>{''.join(rows)}</tbody></table>
<p class="muted">All data fictional. Checks are deterministic and read-only; AI only orchestrates.</p>
</body></html>"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", default="all", help="all or one of: " + ", ".join(checks.AGENTS))
    ap.add_argument("--no-files", action="store_true", help="print only; do not write output/run_<ts>/")
    ap.add_argument("--gate", action="store_true", help="exit 1 when verdict is Fail or Blocked (CI quality gate)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    checks.ensure_data()
    results = checks.run_all() if args.agent == "all" else checks.run_agent(args.agent)
    so = qa_lead.sign_off(results)
    print_table(results, so)

    if not args.no_files:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = ROOT / "output" / f"run_{stamp}"
        out_dir.mkdir(parents=True, exist_ok=True)
        payload = {"generated_at": datetime.now().isoformat(timespec="seconds"), "agent": args.agent,
                   "results": results, "signoff": so}
        (out_dir / "results.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        (out_dir / "results.html").write_text(build_html(results, so, payload["generated_at"]), encoding="utf-8")
        print(f"\nWrote {out_dir.relative_to(ROOT)}\\results.json and results.html")
    if args.gate and so["verdict"] in ("Fail", "Blocked"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
