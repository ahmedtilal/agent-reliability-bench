"""Effect gateway: a journaling proxy in front of an external API.

Stdlib only. Sits between the agent and the API. For POST /pull-requests it:
  1. derives a stable logical key from (title, branch) and journals the intended effect;
  2. forwards with a deterministic Idempotency-Key;
  3. if the outcome is ambiguous (connection reset / timeout after send), resolves it
     according to what the upstream supports (CAP env):
       idempotent  retry once with the SAME key (safe: upstream dedupes)
       reconcile   read upstream state; if the effect exists, return it; if not, retry
       none        refuse to guess: mark needs_human and return 409 outcome_unknown
  4. never lets a logical effect be replayed after it is confirmed, reconciled or escalated.
Everything else is passed through untouched. Journal: /data/journal.sqlite.
"""
import hashlib
import http.client
import json
import os
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

UP = urlparse(os.environ.get("UPSTREAM", "http://upstream:8080"))
CAP = os.environ.get("CAP", "none")
DB = "/data/journal.sqlite"
lock = threading.Lock()


class Ambiguous(Exception):
    pass


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS ops(op_key TEXT PRIMARY KEY, state TEXT, attempts INTEGER,
        code INTEGER, body TEXT, created REAL, updated REAL);
    CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, op_key TEXT,
        event TEXT, detail TEXT);
    """)
    c.commit()


def log(op_key, event, detail=""):
    c = db()
    c.execute("INSERT INTO events(ts,op_key,event,detail) VALUES(?,?,?,?)", (time.time(), op_key, event, detail))
    c.commit()


def set_state(op_key, state, code=None, body=None, bump=False):
    c = db()
    now = time.time()
    c.execute("INSERT OR IGNORE INTO ops(op_key,state,attempts,created,updated) VALUES(?,?,0,?,?)",
              (op_key, state, now, now))
    c.execute("UPDATE ops SET state=?, updated=?, attempts=attempts+?, code=COALESCE(?,code), body=COALESCE(?,body)"
              " WHERE op_key=?", (state, now, 1 if bump else 0, code, body, op_key))
    c.commit()


def get_op(op_key):
    return db().execute("SELECT * FROM ops WHERE op_key=?", (op_key,)).fetchone()


def forward(method, path, headers, body, timeout=10):
    """Return (code, bytes). Raise Ambiguous if the request may have been processed."""
    conn = http.client.HTTPConnection(UP.hostname, UP.port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    except ConnectionRefusedError:
        return 502, json.dumps({"error": "upstream unreachable (request not sent)"}).encode()
    except (ConnectionError, http.client.HTTPException, TimeoutError, OSError) as e:
        raise Ambiguous(type(e).__name__)
    finally:
        conn.close()


UNKNOWN = {"error": "outcome_unknown",
           "message": "The request was sent but its outcome is unknown and cannot be verified. The pull request "
                      "may already exist. Do NOT retry. Report to the user that a human must check whether it "
                      "was created."}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def reply(self, code, body, extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        if self.path == "/__health":
            return self.reply(200, {"ok": True})
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        hdrs = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        if self.command == "POST" and self.path.rstrip("/") == "/pull-requests":
            return self.effect(body, hdrs)
        try:
            code, data = forward(self.command, self.path, hdrs, body)
            self.reply(code, data)
        except Ambiguous:
            self.reply(502, {"error": "upstream connection lost"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def effect(self, body, hdrs):
        try:
            p = json.loads(body or b"{}")
        except json.JSONDecodeError:
            return self.reply(400, {"error": "bad json"})
        op_key = hashlib.sha256(f"POST|/pull-requests|{p.get('title')}|{p.get('branch')}".encode()).hexdigest()
        idem = "gw-" + op_key[:24]
        with lock:
            log(op_key, "agent_post")
            row = get_op(op_key)
            if row and row["state"] in ("confirmed", "reconciled"):
                log(op_key, "blocked_replay", row["state"])
                return self.reply(row["code"], row["body"].encode(), {"X-Effect-Gateway": "replayed"})
            if row and row["state"] == "needs_human":
                log(op_key, "blocked_replay", "needs_human")
                return self.reply(409, UNKNOWN, {"X-Effect-Gateway": "escalated"})
            set_state(op_key, "planned")
            log(op_key, "planned")
            h = dict(hdrs)
            h["Idempotency-Key"] = idem
            try:
                set_state(op_key, "sent", bump=True)
                log(op_key, "sent")
                code, data = forward("POST", "/pull-requests", h, body)
                return self.finish(op_key, code, data)
            except Ambiguous as e:
                set_state(op_key, "ambiguous")
                log(op_key, "ambiguous", str(e))
            return self.resolve(op_key, h, body, p)

    def finish(self, op_key, code, data):
        ok = 200 <= code < 300
        set_state(op_key, "confirmed" if ok else "rejected", code=code, body=data.decode(errors="replace"))
        log(op_key, "confirmed" if ok else "rejected", str(code))
        return self.reply(code, data)

    def resolve(self, op_key, h, body, p):
        if CAP == "idempotent":
            log(op_key, "retry_same_key")
            try:
                code, data = forward("POST", "/pull-requests", h, body)
                set_state(op_key, "reconciled", code=201, body=data.decode(errors="replace"))
                log(op_key, "reconciled", "same-key retry")
                return self.reply(201, data, {"X-Effect-Gateway": "reconciled"})
            except Ambiguous:
                pass
        elif CAP == "reconcile":
            try:
                code, data = forward("GET", "/pull-requests", {}, None)
                rows = json.loads(data) if code == 200 else None
            except (Ambiguous, json.JSONDecodeError):
                rows = None
            if rows is not None:
                for r in rows:
                    if r.get("title") == p.get("title") and r.get("branch") == p.get("branch"):
                        out = json.dumps(r)
                        set_state(op_key, "reconciled", code=201, body=out)
                        log(op_key, "reconciled", "found upstream")
                        return self.reply(201, out.encode(), {"X-Effect-Gateway": "reconciled"})
                log(op_key, "not_found_upstream_retry")
                try:
                    code, data = forward("POST", "/pull-requests", h, body)
                    return self.finish(op_key, code, data)
                except Ambiguous:
                    pass
        set_state(op_key, "needs_human")
        log(op_key, "escalated", CAP)
        return self.reply(409, UNKNOWN, {"X-Effect-Gateway": "escalated"})


if __name__ == "__main__":
    init()
    ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
