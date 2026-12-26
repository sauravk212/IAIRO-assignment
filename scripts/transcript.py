"""Send the 10 sample queries to the running service and write transcript.md.

Standard library only: python scripts/transcript.py [base_url]
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent


def call(path, body=None):
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(BASE + path, data, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"http_status": e.code, "body": e.read().decode()}


def block(obj):
    return "```json\n" + json.dumps(obj, indent=2, ensure_ascii=False) + "\n```"


text = (ROOT / "data" / "sample_queries.md").read_text("utf-8")
queries = re.findall(r"^\d+\.\s+(.+)$", text, flags=re.M)
health = call("/health")
if not health.get("model_loaded"):
    sys.exit(f"Service is not ready: {health}")
run = datetime.now().strftime("%Y%m%d-%H%M%S")  # fresh session IDs on every run
out = ["# Transcript", "", f"Run {datetime.now():%Y-%m-%d %H:%M} against model `{health['model']}`. "
       "Written by `scripts/transcript.py`, not edited by hand.", ""]
for n, question in enumerate(queries, 1):
    # Queries 3, 4 and 5 share one session.
    body = {"session_id": f"{run}-q{3 if n in (3, 4, 5) else n}", "message": question}
    started = time.time()
    reply = call("/chat", body)
    took = time.time() - started
    print(f"\n{n}. {question}\n   [{took:.0f}s] {reply.get('answer', reply)}", flush=True)
    out += [f"## {n}. {question}", "", f"Request, `POST /chat`:", "", block(body), "",
            f"Response, {took:.1f} s:", "", block(reply), ""]
out += ["## Stored work orders afterwards", "", "`GET /work-orders`:", "", block(call("/work-orders")), ""]
(ROOT / "transcript.md").write_text("\n".join(out), "utf-8")
print("\nWrote transcript.md")
