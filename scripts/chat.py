"""Chat with the running service from a terminal: python scripts/chat.py [base_url]"""
import json
import sys
import urllib.error
import urllib.request
import uuid

base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
session = f"cli-{uuid.uuid4().hex[:8]}"
print(f"Session {session}. Empty line to quit.")
while message := input("\nyou> ").strip():
    req = urllib.request.Request(f"{base}/chat", json.dumps(
        {"session_id": session, "message": message}).encode(), {"Content-Type": "application/json"})
    try:
        reply = json.load(urllib.request.urlopen(req, timeout=1800))
    except urllib.error.HTTPError as e:
        print(f"error {e.code}: {e.read().decode()}")
        continue
    for c in reply["tool_calls"]:
        print(f"  tool {c['name']} {json.dumps(c['arguments'])} {'ok' if c['ok'] else 'FAILED'}")
    print(f"bot> {reply['answer']}")
