"""Build slides/AI_Assisted_Validation_Demo.pptx (5 slides, 16:9) with python-pptx.

    python slides/build_slides.py

Numbers on the slides are taken from a live run of the validation engine, so they always match the demo.
"""
from __future__ import annotations

import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from validation import checks, qa_lead  # noqa: E402

OUT = Path(__file__).resolve().parent / "AI_Assisted_Validation_Demo.pptx"

NAVY, NAVY2, TEAL = RGBColor(0x0F, 0x2B, 0x46), RGBColor(0x16, 0x39, 0x5C), RGBColor(0x0E, 0x7C, 0x86)
INK, MUTED, LINE = RGBColor(0x1F, 0x29, 0x37), RGBColor(0x64, 0x74, 0x8B), RGBColor(0xCB, 0xD5, 0xE1)
LIGHT, WHITE = RGBColor(0xF4, 0xF6, 0xFA), RGBColor(0xFF, 0xFF, 0xFF)
RED, RED_BG = RGBColor(0xB9, 0x1C, 0x1C), RGBColor(0xFE, 0xF2, 0xF2)
AMBER, GREEN, BLUE, GREY = RGBColor(0xB4, 0x53, 0x09), RGBColor(0x15, 0x80, 0x3D), RGBColor(0x25, 0x63, 0xEB), RGBColor(0x6B, 0x72, 0x80)
ORANGE, TEAL_BG = RGBColor(0xC2, 0x41, 0x0C), RGBColor(0xE6, 0xF4, 0xF5)
STATUS_FILL = {"FAIL": RED, "MISSING": ORANGE, "BLOCKED": GREY, "WARN": AMBER, "APPROVED": BLUE, "PASS": GREEN}


# ------------------------------------------------------------------ helpers
def _fill_text(tf, paras, size=12, color=INK, bold=False, align=PP_ALIGN.LEFT):
    tf.word_wrap = True
    items = paras if isinstance(paras, list) else [paras]
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        spec = item if isinstance(item, dict) else {"text": item}
        p.alignment = spec.get("align", align)
        if spec.get("space"):
            p.space_before = Pt(spec["space"])
        run = p.add_run()
        run.text = spec["text"]
        f = run.font
        f.name = "Segoe UI"
        f.size = Pt(spec.get("size", size))
        f.bold = spec.get("bold", bold)
        f.color.rgb = spec.get("color", color)


def box(slide, x, y, w, h, text="", fill=None, line=None, size=12, bold=False, color=INK, align=PP_ALIGN.LEFT,
        anchor=MSO_ANCHOR.MIDDLE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, dash=False, line_w=1.0, margin=0.1):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    s.shadow.inherit = False
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(line_w)
        if dash:
            s.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = min(0.5, 0.12 / min(w, h))
    tf = s.text_frame
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(margin)
    tf.margin_top = tf.margin_bottom = Inches(margin * 0.6)
    if text:
        _fill_text(tf, text, size=size, color=color, bold=bold, align=align)
    return s


def text(slide, x, y, w, h, paras, size=12, color=INK, bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.02)
    _fill_text(tf, paras, size=size, color=color, bold=bold, align=align)
    return tb


def arrow(slide, x, y, w=0.32, h=0.26, color=MUTED, shape=MSO_SHAPE.RIGHT_ARROW):
    a = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    a.fill.solid()
    a.fill.fore_color.rgb = color
    a.line.fill.background()
    a.shadow.inherit = False
    return a


def frame(prs, title, subtitle, n):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    box(s, 0, 0, 13.333, 7.5, fill=LIGHT, shape=MSO_SHAPE.RECTANGLE)
    box(s, 0, 0, 0.18, 7.5, fill=TEAL, shape=MSO_SHAPE.RECTANGLE)
    text(s, 0.55, 0.3, 12.2, 0.6, {"text": title, "size": 26, "bold": True, "color": NAVY})
    text(s, 0.55, 0.88, 12.2, 0.4, {"text": subtitle, "size": 13, "color": MUTED})
    text(s, 0.55, 7.05, 9.0, 0.3, "Contoso Retail migration demo - all data fictional", size=9, color=MUTED)
    text(s, 12.2, 7.05, 0.6, 0.3, str(n), size=9, color=MUTED, align=PP_ALIGN.RIGHT)
    return s


def notes(slide, body):
    slide.notes_slide.notes_text_frame.text = body


# ------------------------------------------------------------------ facts
def facts() -> dict:
    results = checks.run_all()
    so = qa_lead.sign_off(results)
    ch = so["root_cause_chain"]
    get = lambda agent, prefix: next(r for r in results if r["agent"] == agent and r["check"].startswith(prefix))  # noqa: E731
    gold = get("data-fidelity-validator", checks.GOLD_TABLE + " vs legacy")["evidence"][0]
    ws = get("data-fidelity-validator", "customers: whitespace-only")
    emails = get("data-fidelity-validator", "customers: row counts")["evidence"]
    rounding = get("report-compare", "Rounding differences")["evidence"]
    return {"so": so, "chain": ch, "n_checks": len(results), "gold": gold, "ws": ws["summary"].split(" ")[0],
            "emails": len(emails), "rounding": len(rounding), "dups": ch["extra_rows"],
            "store": ch["store_id"], "day": ch["sales_date"]}


# ------------------------------------------------------------------ slides
def slide_title(prs, f):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    box(s, 0, 0, 13.333, 7.5, fill=NAVY, shape=MSO_SHAPE.RECTANGLE)
    box(s, 0, 5.9, 13.333, 1.6, fill=NAVY2, shape=MSO_SHAPE.RECTANGLE)
    box(s, 0.8, 1.25, 0.12, 2.4, fill=TEAL, shape=MSO_SHAPE.RECTANGLE)
    text(s, 1.15, 1.15, 11, 0.9, {"text": "AI-assisted Data Migration Validation", "size": 40, "bold": True, "color": WHITE})
    text(s, 1.15, 2.05, 11, 0.5, {"text": "Legacy warehouse -> Lakehouse  |  layer-by-layer checks  |  6 specialist agents + QA lead  |  MCP",
                                 "size": 18, "color": RGBColor(0xCB, 0xD5, 0xE1)})
    text(s, 1.15, 2.85, 11, 0.9, {"text": "Catch a migration defect where it starts - with deterministic, evidence-backed checks "
                                          "that an AI assistant orchestrates but never invents.", "size": 20, "color": RGBColor(0x7F, 0xD1, 0xD8)})
    labels = ["Landing / Bronze", "Silver", "Gold", "Power BI"]
    x = 1.15
    for i, lab in enumerate(labels):
        box(s, x, 4.45, 2.0, 0.55, lab, fill=None, line=RGBColor(0x7F, 0xD1, 0xD8), size=13, color=WHITE, align=PP_ALIGN.CENTER)
        if i < len(labels) - 1:
            arrow(s, x + 2.08, 4.6, color=RGBColor(0x7F, 0xD1, 0xD8))
        x += 2.5
    box(s, x - 0.35, 4.45, 1.9, 0.55, "+ Pipelines", line=RGBColor(0x7F, 0xD1, 0xD8), size=13, color=WHITE,
        align=PP_ALIGN.CENTER, dash=True)
    text(s, 1.15, 6.25, 11, 0.4, {"text": "Karthik  |  ETL / Data QA Lead", "size": 16, "bold": True, "color": WHITE})
    text(s, 1.15, 6.7, 11, 0.4, {"text": "Contoso Retail - a clean rebuild of a real approach, on fully fictional data",
                                "size": 12, "color": RGBColor(0xCB, 0xD5, 0xE1)})
    notes(s, "Opening: My client work is under NDA, so I rebuilt the same approach on fictional data - same checks, "
             "same agents, same guardrails. The pitch in one line: validate every layer of a migration so a defect is "
             "caught where it starts, not in the business report. Deterministic SQL does the checking; the AI assistant "
             "only chooses which checks to run and summarises the evidence. I will show 4 slides, then the live demo.")


def slide_architecture(prs, f):
    s = frame(prs, "Architecture: deterministic checks, AI orchestrates",
              "Six specialist agents, one QA-lead router, one MCP server - every result traceable to the SQL that produced it", 2)
    xs, w, y = [0.6, 3.1, 5.6, 8.1], 2.1, 1.55
    layers = ["Landing / Bronze", "Silver", "Gold", "Power BI"]
    for i, (x, lab) in enumerate(zip(xs, layers)):
        box(s, x, y, w, 0.62, lab, fill=NAVY, size=15, bold=True, color=WHITE, align=PP_ALIGN.CENTER)
        if i < 3:
            arrow(s, x + w + 0.04, y + 0.18)
    box(s, 10.75, y, 2.0, 0.62, "Pipelines", fill=WHITE, line=NAVY, size=15, bold=True, color=NAVY,
        align=PP_ALIGN.CENTER, dash=True, line_w=1.5)
    text(s, 10.75, y + 0.66, 2.0, 0.3, "orchestrates every layer", size=9, color=MUTED, align=PP_ALIGN.CENTER)

    ay = 2.45
    agent = lambda x, yy, ww, name, desc: box(s, x, yy, ww, 0.56, [  # noqa: E731
        {"text": name, "size": 12, "bold": True, "color": TEAL}, {"text": desc, "size": 9.5, "color": INK}],
        fill=WHITE, line=LINE, anchor=MSO_ANCHOR.MIDDLE, margin=0.08)
    agent(0.6, ay, 2.1, "arrival-validator", "sent vs landed files & rows")
    agent(3.1, ay, 4.6, "schema-validator", "columns & types: Silver vs legacy, Gold vs data contract")
    agent(3.1, ay + 0.62, 4.6, "data-fidelity-validator", "counts + EXCEPT both ways (TRIM); Gold vs legacy aggregates")
    agent(3.1, ay + 1.24, 4.6, "key-duplicate-validator", "PK unique & not null, referential integrity")
    agent(8.1, ay, 2.1, "report-compare", "report vs legacy, report vs Gold")
    agent(10.75, ay, 2.0, "pipeline-status", "runs, failures, retries")

    qy = 4.4
    box(s, 0.6, qy, 7.1, 1.0, [
        {"text": "QA lead  (router + sign-off)", "size": 14, "bold": True, "color": NAVY},
        {"text": "question -> right agents -> evidence -> verdict Pass / Pass-Conditional / Fail / Blocked, "
                 "root-cause chain, 'QA status & comments'", "size": 11}], fill=TEAL_BG, line=TEAL, line_w=1.5)
    box(s, 8.1, qy, 2.1, 1.0, [{"text": "MCP server", "size": 13, "bold": True, "color": NAVY},
                                {"text": "qa-validation-demo\n9 tools, stdio", "size": 10.5}],
        fill=WHITE, line=NAVY, align=PP_ALIGN.CENTER, line_w=1.5)
    arrow(s, 10.3, qy + 0.37, shape=MSO_SHAPE.LEFT_RIGHT_ARROW, w=0.38)
    box(s, 10.75, qy, 2.0, 1.0, [{"text": "Copilot / Claude", "size": 13, "bold": True, "color": NAVY},
                                  {"text": "picks tools,\nsummarises evidence", "size": 10.5}],
        fill=WHITE, line=NAVY, align=PP_ALIGN.CENTER, line_w=1.5)
    arrow(s, 9.0, qy - 0.42, w=0.3, h=0.36, shape=MSO_SHAPE.UP_ARROW)

    box(s, 0.6, 5.75, 12.15, 1.05, [
        {"text": "Deterministic checks  |  AI orchestrates", "size": 18, "bold": True, "color": WHITE},
        {"text": "Checks are read-only SQL / Python with fixed rules (TRIM, approved audit columns, rounding <= 0.01). "
                 "The AI never computes or invents a result: it calls a tool and quotes the JSON evidence it returns.",
         "size": 12, "color": WHITE}], fill=TEAL, align=PP_ALIGN.CENTER)
    notes(s, "Left to right is the data flow: files land, Bronze loads them raw, Silver cleans and types, Gold aggregates, "
             "Power BI shows the business number. Each layer has a specialist agent; Silver and Gold share the schema, "
             "fidelity and key agents. The QA lead routes a question to the right agents and turns their evidence into a "
             "sign-off. The same checks are exposed as nine MCP tools, so in VS Code Copilot or Claude picks the tool and "
             "summarises - but the numbers always come from SQL, never from the model.")


def slide_checks(prs, f):
    s = frame(prs, "What is checked at each layer",
              "Same checks run from the web demo, the CLI, pytest and the MCP tools", 3)
    g = f["gold"]
    rows = [
        ("Layer", "Agent", "What is checked", "Finding in this demo"),
        ("Landing / Bronze", "arrival-validator", "Partitions sent vs landed: ARRIVED / MISSING / EMPTY_FILE / "
         "COUNT_MISMATCH; .csv; size > 0; row counts; Bronze rows = landed rows",
         "sales dt=2026-12-12 MISSING; stores dt=2026-12-09 arrived as 0-byte file"),
        ("Silver", "schema-validator", "Column names + types vs legacy (PRAGMA table_info); audit columns APPROVED",
         "products.unit_price TEXT vs REAL (FAIL); _load_ts / _rescued_data APPROVED"),
        ("Silver", "data-fidelity-validator", "Row counts + EXCEPT both ways across both databases, TRIM on text",
         f"{f['emails']} real email differences; {f['ws']} whitespace-only rows not defects; sales +{f['dups']} rows with 0 EXCEPT rows"),
        ("Silver", "key-duplicate-validator", "PK unique (GROUP BY key HAVING COUNT(*) > 1), null keys, referential integrity",
         f"{f['dups']} duplicate txn_id - {f['store']}, {f['day']} - two _load_ts per key"),
        ("Gold", "fidelity / keys / schema", "Aggregates vs legacy; grain unique; data contract",
         f"{f['store']} / {f['day']} inflated: {g['txn_diff']:+d} txns, {g['amount_diff']:+.2f}"),
        ("Power BI", "report-compare", "Keyed compare (store case-insensitive, date): > 0.01 FAIL, case-only WARN, "
         "<= 0.01 ignored; report vs Gold", f"{f['store']} total wrong (FAIL); label case (WARN); "
         f"{f['rounding']} rounding diffs ignored; report = Gold"),
        ("Pipelines", "pipeline-status", "Runs last 3 days, failures, retries, durations (no SLA verdict)",
         "silver_sales_load FAILED -> retry SUCCEEDED on 2026-12-10"),
    ]
    widths = [1.6, 2.15, 4.55, 3.85]
    tbl = s.shapes.add_table(len(rows), 4, Inches(0.6), Inches(1.45), Inches(sum(widths)), Inches(5.3)).table
    for i, wd in enumerate(widths):
        tbl.columns[i].width = Inches(wd)
    for r, row in enumerate(rows):
        tbl.rows[r].height = Inches(0.42 if r == 0 else 0.68)
        for c, val in enumerate(row):
            cell = tbl.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = NAVY if r == 0 else (WHITE if r % 2 else RGBColor(0xEE, 0xF2, 0xF7))
            cell.margin_left = cell.margin_right = Inches(0.08)
            cell.margin_top = cell.margin_bottom = Inches(0.04)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text_frame.word_wrap = True
            cell.text_frame.paragraphs[0].text = ""
            color = WHITE if r == 0 else (TEAL if c == 1 else (RED if c == 3 else INK))
            _fill_text(cell.text_frame, {"text": val, "size": 12 if r == 0 else 10.5,
                                          "bold": r == 0 or c in (0, 1), "color": color})
    notes(s, "Each layer answers one question. Landing: did every file arrive complete? Silver: same schema, same rows, "
             "unique keys? Gold: do aggregates reconcile? Power BI: does the business see the same number? Pipelines: "
             "what ran, failed or retried? Note the rules that stop false positives: audit columns are approved, text is "
             "compared trimmed, rounding up to one cent is ignored, case-only labels are a warning. And when an input "
             "never landed, downstream checks say Blocked instead of reporting hundreds of fake row differences.")


def slide_star(prs, f):
    s = frame(prs, "Headline find: a retry that double-loaded Silver",
              "STAR story - the symptom showed in Power BI, the cause started two layers earlier", 4)
    g = f["gold"]
    steps = [
        ("Pipelines", "trigger", "silver_sales_load FAILED after a partial commit, auto-retried", WHITE, LINE),
        ("Silver", "origin - caught here", f"{f['dups']} txn_id loaded twice ({f['store']}, {f['day']})", RED_BG, RED),
        ("Gold", "symptom", f"{f['store']} / {f['day']} inflated {g['txn_diff']:+d} txns, {g['amount_diff']:+.2f}", WHITE, LINE),
        ("Power BI", "symptom", "store-day total wrong vs legacy; report itself = Gold", WHITE, LINE),
    ]
    x = 0.6
    for i, (lay, role, desc, fill, line) in enumerate(steps):
        box(s, x, 1.45, 2.75, 1.15, [{"text": lay, "size": 14, "bold": True, "color": NAVY},
                                      {"text": role.upper(), "size": 9, "bold": True, "color": RED if "origin" in role else MUTED},
                                      {"text": desc, "size": 10.5}], fill=fill, line=line, line_w=2 if "origin" in role else 1)
        if i < 3:
            arrow(s, x + 2.8, 1.88)
        x += 3.15
    star = [
        ("S", "Situation", "Parallel run: legacy warehouse vs new lakehouse. The business signs off on the Power BI "
                           "'Daily Sales by Store' report - and one store-day total did not match legacy."),
        ("T", "Task", "Find where the difference starts, not just where it shows; prove it with evidence; "
                      "give a clear, defensible sign-off decision."),
        ("A", "Action", "Ran the agents layer by layer: report vs Gold reconciled (report faithful) -> Gold vs legacy "
                        "off for one store-day -> Silver EXCEPT = 0 rows but count +4 (EXCEPT hides duplicates) -> PK check "
                        "found 4 txn_id loaded twice with two _load_ts -> matched to the failed run + retry."),
        ("R", "Result", "Fix at source: dedupe + idempotent MERGE on txn_id, rebuild Gold, refresh report, re-validate. "
                        "Verdict backed by evidence, not opinion; PK and count checks added as a CI quality gate."),
    ]
    for i, (letter, head, body) in enumerate(star):
        x, y = 0.6 + (i % 2) * 6.15, 2.95 + (i // 2) * 1.95
        box(s, x, y, 6.0, 1.8, fill=WHITE, line=LINE)
        box(s, x + 0.15, y + 0.18, 0.62, 0.62, letter, fill=TEAL, size=22, bold=True, color=WHITE,
            align=PP_ALIGN.CENTER, shape=MSO_SHAPE.OVAL, margin=0)
        text(s, x + 0.95, y + 0.12, 4.9, 0.35, {"text": head, "size": 14, "bold": True, "color": NAVY})
        text(s, x + 0.95, y + 0.48, 4.9, 1.3, {"text": body, "size": 12})
    notes(s, f"Situation: one store-day in the report was off by {g['amount_diff']:+.2f}. Most people would debug the "
             "report. Task: find where it starts. Action: the report reconciled to Gold, so the report was innocent; Gold "
             "was off versus legacy; in Silver the EXCEPT showed zero differences - because EXCEPT is set-based - but the "
             "count was +4, and the primary-key check found four transactions loaded twice with two different load "
             "timestamps, matching a failed run and its automatic retry. Result: fix at source with an idempotent MERGE, "
             "rebuild downstream, re-validate - and keep the key and count checks as a permanent quality gate.")


def slide_guardrails(prs, f):
    s = frame(prs, "Guardrails & results", "Trustworthy by design - the AI can be wrong about words, never about numbers", 5)
    rails = [
        ("Read-only", "databases attached mode=ro + PRAGMA query_only; a test proves writes fail"),
        ("Evidence-backed", "every check returns the exact SQL, rows checked and up to 10 evidence rows"),
        ("Never fabricate", "AI only calls tools and quotes them; a tool error becomes BLOCKED, never PASS"),
        ("Approved-difference rules", "audit columns APPROVED, TRIM on text, rounding <= 0.01 ignored, case-only labels WARN"),
        ("No SLA theatre", "pipeline durations are information only; SUCCEEDED is not proof of data"),
        ("Root cause over noise", "symptoms grouped under the origin layer; missing input -> BLOCKED, not false FAILs"),
    ]
    text(s, 0.6, 1.4, 6.5, 0.4, {"text": "Guardrails", "size": 16, "bold": True, "color": NAVY})
    y = 1.85
    for head, body in rails:
        box(s, 0.6, y + 0.07, 0.14, 0.5, fill=TEAL, shape=MSO_SHAPE.RECTANGLE)
        text(s, 0.85, y, 6.1, 0.7, [{"text": head, "size": 12.5, "bold": True, "color": INK},
                                    {"text": body, "size": 11, "color": MUTED}])
        y += 0.74

    so = f["so"]
    box(s, 7.35, 1.4, 5.4, 4.45, fill=WHITE, line=LINE)
    text(s, 7.6, 1.5, 5.0, 0.4, {"text": "Results (this demo run)", "size": 16, "bold": True, "color": NAVY})
    text(s, 7.6, 1.95, 5.0, 0.5, {"text": f"{f['n_checks']} checks  |  6 agents  |  5 layers", "size": 20, "bold": True, "color": TEAL})
    cx, cy = 7.6, 2.6
    for st in ["FAIL", "MISSING", "BLOCKED", "WARN", "APPROVED", "PASS"]:
        if so["counts"].get(st):
            box(s, cx, cy, 1.55, 0.42, f"{st}  {so['counts'][st]}", fill=STATUS_FILL[st], size=11, bold=True,
                color=WHITE, align=PP_ALIGN.CENTER, margin=0.04)
            cx += 1.65
            if cx > 11.0:
                cx, cy = 7.6, cy + 0.52
    box(s, 7.6, 3.75, 4.9, 0.55, f"Verdict: {so['verdict']}  -  {len(so['open_defects'])} open defects, root cause caught at "
        f"{f['chain']['caught_at']}", fill=STATUS_FILL["FAIL"] if so["verdict"] == "Fail" else TEAL, size=12, bold=True,
        color=WHITE, align=PP_ALIGN.CENTER)
    text(s, 7.6, 4.45, 4.9, 1.4, [
        {"text": "Sign-off statuses", "size": 12, "bold": True, "color": NAVY},
        {"text": "Pass - all checks PASS / APPROVED", "size": 10.5},
        {"text": "Pass-Conditional - only warnings open", "size": 10.5},
        {"text": "Fail - any verified defect (FAIL / MISSING)", "size": 10.5},
        {"text": "Blocked - a check could not run; nothing inferred", "size": 10.5}])

    box(s, 0.6, 6.15, 12.15, 0.72, [{"text": "Live demo  ->  RUN_DEMO.bat  ->  http://127.0.0.1:8765   |   "
                                             "VS Code: agent 'qa-lead'  ->  \"Give me sign-off\"",
                                     "size": 16, "bold": True, "color": WHITE}], fill=NAVY, align=PP_ALIGN.CENTER)
    notes(s, "Guardrails are what make this usable in a regulated delivery: read-only access, every result carries its SQL "
             "and evidence rows, and the model is never allowed to produce a number. Approved-difference rules keep false "
             "positives out, and missing inputs are reported as Blocked rather than guessed. On this run the verdict is "
             f"{so['verdict']} with {len(so['open_defects'])} open defects. Now let me show it live: first the web page, "
             "then the same tools from VS Code through MCP.")


def main() -> Path:
    f = facts()
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slide_title(prs, f)
    slide_architecture(prs, f)
    slide_checks(prs, f)
    slide_star(prs, f)
    slide_guardrails(prs, f)
    prs.save(OUT)
    return OUT


if __name__ == "__main__":
    path = main()
    print(f"Wrote {path.relative_to(ROOT)}")
