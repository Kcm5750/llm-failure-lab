"""Calls the gateway every INTERVAL seconds, as a normal user would.

One JSON log line per request (read by scripts/drill.py) plus Prometheus
counters on :8000 (used by the alert). Standard library only.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TARGET = os.environ.get("TARGET", "http://litellm:4000")
INTERVAL = float(os.environ.get("INTERVAL", "0.5"))
TIMEOUT = float(os.environ.get("TIMEOUT", "5"))
PORT = int(os.environ.get("PORT", "8000"))
MASTER_KEY = os.environ["MASTER_KEY"]
PROBE_KEY = os.environ["PROBE_KEY"]

lock = threading.Lock()
counts = {"ok": 0, "fail": 0}


def post(path, key, body):
    req = urllib.request.Request(
        TARGET + path,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            r.read()
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:  # refused, timed out, DNS...
        return type(e).__name__


def chat():
    return post("/v1/chat/completions", PROBE_KEY, {
        "model": "chat", "max_tokens": 10,
        "messages": [{"role": "user", "content": "Reply with ok"}]})


def once():
    start = time.time()
    code = chat()
    ok = code == 200
    with lock:
        counts["ok" if ok else "fail"] += 1
        print(json.dumps({"t": round(start, 3), "ok": ok, "code": code,
                          "ms": round((time.time() - start) * 1000)}), flush=True)


class Metrics(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock:
            body = "# TYPE probe_requests_total counter\n" + "".join(
                f'probe_requests_total{{outcome="{k}"}} {v}\n' for k, v in counts.items())
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *_):
        pass


def main():
    threading.Thread(
        target=ThreadingHTTPServer(("", PORT), Metrics).serve_forever, daemon=True).start()
    # Use a normal user key, not the master key: the master key would hide
    # failures in key lookup. Registering an existing key fails harmlessly.
    while True:
        reg = post("/key/generate", MASTER_KEY, {"key": PROBE_KEY, "models": ["chat"]})
        code = chat()
        if code == 200:
            break
        print(json.dumps({"waiting": True, "register": reg, "chat": code}), flush=True)
        time.sleep(5)
    print(json.dumps({"ready": True}), flush=True)
    nxt = time.time()
    while True:
        # A thread per request keeps the beat steady when requests hang.
        threading.Thread(target=once, daemon=True).start()
        # After a freeze (laptop sleep), skip missed beats instead of sending
        # them all at once, which would overload the gateway.
        nxt = max(nxt + INTERVAL, time.time())
        time.sleep(max(0, nxt - time.time()))


if __name__ == "__main__":
    main()
