"""Local demo web server - standard library only.

    python server.py            -> http://127.0.0.1:8765

Endpoints
    GET /                                  web/index.html (self-contained, works offline)
    GET /api/agents                        layers, agents, statuses, rules
    GET /api/run?agent=all|<agent-name>    run checks, JSON results
    GET /api/ask?q=<question>              QA-lead router result + agent results (+ sign-off / root cause)
    GET /api/signoff                       verdict, root-cause chain, QA status & comments (+ results)
    GET /api/peek?db=legacy|lakehouse&table=<name>   first 20 rows of a whitelisted table
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from validation import checks, qa_lead  # noqa: E402

HOST, PORT = "127.0.0.1", 8765
INDEX = ROOT / "web" / "index.html"
PEEK_TABLES = {
    "legacy": {"path": checks.LEGACY_DB, "tables": list(checks.DATASETS)},
    "lakehouse": {"path": checks.LAKEHOUSE_DB,
                  "tables": [f"bronze_{d}" for d in checks.DATASETS] + [f"silver_{d}" for d in checks.DATASETS]
                  + [checks.GOLD_TABLE, "pipeline_runs"]},
}


def peek(db: str, table: str, limit: int = 20) -> dict:
    if db not in PEEK_TABLES:
        raise ValueError(f"db must be one of {list(PEEK_TABLES)}")
    if table not in PEEK_TABLES[db]["tables"]:
        raise ValueError(f"table not allowed for {db}. Allowed: {PEEK_TABLES[db]['tables']}")
    con = sqlite3.connect(PEEK_TABLES[db]["path"].resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        cur = con.execute(f"SELECT * FROM {table} LIMIT {int(limit)}")
        cols = [c[0] for c in cur.description]
        rows = [dict(r) for r in cur.fetchall()]
        total = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        con.close()
    return {"db": db, "table": table, "columns": cols, "rows": rows, "total_rows": total,
            "sql": f"SELECT * FROM {table} LIMIT {int(limit)};"}


class Handler(BaseHTTPRequestHandler):
    server_version = "QAValidationDemo/1.0"

    def log_message(self, fmt, *args):  # concise console log
        sys.stderr.write(f"  {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}\n")

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, default=str).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):  # noqa: N802
        url = urllib.parse.urlparse(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            if url.path in ("/", "/index.html"):
                self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/agents":
                self._json(checks.describe())
            elif url.path == "/api/run":
                agent = qs.get("agent", "all")
                results = checks.run_all() if agent == "all" else checks.run_agent(agent)
                self._json({"agent": agent, "results": results})
            elif url.path == "/api/ask":
                question = qs.get("q", "").strip()
                if not question:
                    raise ValueError("Provide a question: /api/ask?q=...")
                self._json(qa_lead.ask(question[:500]))
            elif url.path == "/api/signoff":
                results = checks.run_all()
                self._json({**qa_lead.sign_off(results), "results": results})
            elif url.path == "/api/peek":
                self._json(peek(qs.get("db", "lakehouse"), qs.get("table", "")))
            elif url.path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
            else:
                self._json({"error": f"not found: {url.path}"}, 404)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)


class DemoServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second process bind the same port silently; refuse instead.
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True


def main() -> None:
    ap = argparse.ArgumentParser(description="Local QA validation demo server")
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()
    checks.ensure_data()
    try:
        httpd = DemoServer((HOST, args.port), Handler)
    except OSError:
        sys.exit(f"Port {args.port} is already in use - is the demo already running? Open http://{HOST}:{args.port} "
                 f"or start with --port <other>.")
    print(f"QA validation demo running on http://{HOST}:{args.port}  (Ctrl+C to stop)")
    print("All data fictional. Checks are deterministic and read-only; AI only orchestrates.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
