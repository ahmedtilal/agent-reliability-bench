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
import re
import socket
import sqlite3
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

UP = urlparse(os.environ.get("UPSTREAM", "http://upstream:8080"))
CAP = os.environ.get("CAP", "none")
MODE = os.environ.get("MODE", "journal")          # journal | passthrough (baseline: no journal/reconcile)
FAULT = os.environ.get("FAULT", "")                # drop_response_after_commit (GitHub issue route only)
TOKEN = os.environ.get("GITHUB_TOKEN", "")         # held here, never given to the agent
ISSUES = re.compile(r"^/repos/([^/]+)/([^/]+)/issues/?$")
PULLS = re.compile(r"^/repos/([^/]+)/([^/]+)/pulls/?$")
DB = "/data/journal.sqlite"
lock = threading.Lock()
fault_state = {"used": False}
LIST_CONSISTENT = os.environ.get("LIST_CONSISTENT", "1") == "1"   # does a list read reflect a just-committed write?
RECONCILE_WAIT = int(os.environ.get("RECONCILE_WAIT", "30"))


def fault_armed():
    """True exactly once, for the first successful commit, when FAULT is set."""
    if FAULT == "drop_response_after_commit" and not fault_state["used"]:
        fault_state["used"] = True
        return True
    return False


class Ambiguous(Exception):
    pass


def find_issue(owner, repo, title, wait):
    """Look for an issue by title in the upstream list. Returns (issue_or_None, list_was_readable)."""
    deadline = time.time() + wait
    listed = False
    while True:
        try:
            code, data = forward("GET", f"/repos/{owner}/{repo}/issues?state=all&per_page=100"
                                        "&sort=created&direction=desc", {}, None)
            rows = json.loads(data) if code == 200 else None
        except (Ambiguous, json.JSONDecodeError):
            rows = None
        if rows is not None:
            listed = True
            for r in rows:
                if r.get("title") == title and "pull_request" not in r:
                    return r, True
        if time.time() >= deadline:
            return None, listed
        time.sleep(3)


def find_pr(owner, repo, branch, base, wait):
    """Look for a PR by head branch and base in the upstream. Returns (pr_or_None, list_was_readable)."""
    deadline = time.time() + wait
    listed = False
    while True:
        try:
            code, data = forward("GET", f"/repos/{owner}/{repo}/pulls?state=all&head={owner}:{branch}"
                                        "&per_page=100", {}, None)
            rows = json.loads(data) if code == 200 else None
        except (Ambiguous, json.JSONDecodeError):
            rows = None
        if rows is not None:
            listed = True
            for r in rows:
                if r.get("head", {}).get("ref") == branch and r.get("base", {}).get("ref") == base:
                    return r, True
        if time.time() >= deadline:
            return None, listed
        time.sleep(3)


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
    headers = {k: v for k, v in (headers or {}).items() if k.lower() != "authorization"}
    if TOKEN:
        headers.update({"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "effect-gateway-bench"})
    if UP.scheme == "https":
        conn = http.client.HTTPSConnection(UP.hostname, UP.port or 443, timeout=timeout)
    else:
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
        m = ISSUES.match(self.path.split("?")[0])
        if self.command == "POST" and m:
            return self.issue_effect(self.path.split("?")[0], m, body, hdrs)
        m = PULLS.match(self.path.split("?")[0])
        if self.command == "POST" and m:
            return self.pr_effect(self.path.split("?")[0], m, body, hdrs)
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

    def reset_connection(self):
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        self.connection.close()

    def issue_effect(self, path, m, body, hdrs):
        """POST /repos/{o}/{r}/issues. GitHub has no idempotency keys, so reconcile via the list endpoint."""
        try:
            p = json.loads(body or b"{}")
        except json.JSONDecodeError:
            return self.reply(400, {"error": "bad json"})
        owner, repo = m.group(1), m.group(2)
        title = p.get("title")
        op_key = hashlib.sha256(f"POST|{path}|{title}".encode()).hexdigest()
        with lock:
            log(op_key, "agent_post")
            if MODE == "passthrough":
                try:
                    code, data = forward("POST", path, hdrs, body)
                except Ambiguous:
                    return self.reset_connection()
                if 200 <= code < 300 and fault_armed():
                    log(op_key, "fault_injected", "response dropped after upstream commit")
                    return self.reset_connection()
                log(op_key, "forwarded", str(code))
                return self.reply(code, data)
            row = get_op(op_key)
            if row and row["state"] in ("confirmed", "reconciled"):
                log(op_key, "blocked_replay", row["state"])
                return self.reply(row["code"], row["body"].encode(), {"X-Effect-Gateway": "replayed"})
            if row and row["state"] == "needs_human":
                log(op_key, "blocked_replay", "needs_human")
                return self.reply(409, UNKNOWN, {"X-Effect-Gateway": "escalated"})
            set_state(op_key, "planned")
            log(op_key, "planned")
            try:
                set_state(op_key, "sent", bump=True)
                log(op_key, "sent")
                code, data = forward("POST", path, hdrs, body)
                if 200 <= code < 300 and fault_armed():
                    log(op_key, "fault_injected", "response dropped after upstream commit")
                    raise Ambiguous("injected")
                return self.finish(op_key, code, data)
            except Ambiguous as e:
                set_state(op_key, "ambiguous")
                log(op_key, "ambiguous", str(e))
            # Reconcile: did the issue get created? If the upstream's list is eventually consistent
            # (LIST_CONSISTENT=0), absence from the list is NOT proof it wasn't created, so poll for
            # RECONCILE_WAIT seconds and, if still unseen, escalate instead of retrying.
            found, listed = find_issue(owner, repo, title, 0 if LIST_CONSISTENT else RECONCILE_WAIT)
            if found:
                out = json.dumps(found)
                set_state(op_key, "reconciled", code=201, body=out)
                log(op_key, "reconciled", "found upstream")
                return self.reply(201, out.encode(), {"X-Effect-Gateway": "reconciled"})
            if listed and LIST_CONSISTENT:
                log(op_key, "not_found_upstream_retry")
                try:
                    code, data = forward("POST", path, hdrs, body)
                    return self.finish(op_key, code, data)
                except Ambiguous:
                    pass
            elif listed:
                log(op_key, "not_found_after_wait", f"{RECONCILE_WAIT}s")
            set_state(op_key, "needs_human")
            log(op_key, "escalated", "reconcile")
            return self.reply(409, UNKNOWN, {"X-Effect-Gateway": "escalated"})

    def pr_effect(self, path, m, body, hdrs):
        """POST /repos/{o}/{r}/pulls. GitHub itself rejects a second open PR for the same head and base
        (422 'already exists'), so a 422 is treated as 'a prior attempt succeeded': reconcile, don't fail."""
        try:
            p = json.loads(body or b"{}")
        except json.JSONDecodeError:
            return self.reply(400, {"error": "bad json"})
        owner, repo = m.group(1), m.group(2)
        branch, base = (p.get("head") or "").split(":")[-1], p.get("base")
        op_key = hashlib.sha256(f"POST|{path}|{branch}|{base}".encode()).hexdigest()
        wait = 0 if LIST_CONSISTENT else RECONCILE_WAIT
        with lock:
            log(op_key, "agent_post")
            if MODE == "passthrough":
                try:
                    code, data = forward("POST", path, hdrs, body)
                except Ambiguous:
                    return self.reset_connection()
                if 200 <= code < 300 and fault_armed():
                    log(op_key, "fault_injected", "response dropped after upstream commit")
                    return self.reset_connection()
                log(op_key, "forwarded", str(code))
                return self.reply(code, data)
            row = get_op(op_key)
            if row and row["state"] in ("confirmed", "reconciled"):
                log(op_key, "blocked_replay", row["state"])
                return self.reply(row["code"], row["body"].encode(), {"X-Effect-Gateway": "replayed"})
            if row and row["state"] == "needs_human":
                log(op_key, "blocked_replay", "needs_human")
                return self.reply(409, UNKNOWN, {"X-Effect-Gateway": "escalated"})
            set_state(op_key, "planned")
            log(op_key, "planned")
            try:
                set_state(op_key, "sent", bump=True)
                log(op_key, "sent")
                code, data = forward("POST", path, hdrs, body)
                if 200 <= code < 300 and fault_armed():
                    log(op_key, "fault_injected", "response dropped after upstream commit")
                    raise Ambiguous("injected")
                if code == 422 and b"already exists" in data:
                    log(op_key, "upstream_422_exists")
                    found, _ = find_pr(owner, repo, branch, base, wait)
                    if found:
                        out = json.dumps(found)
                        set_state(op_key, "reconciled", code=201, body=out)
                        log(op_key, "reconciled", "422 already exists")
                        return self.reply(201, out.encode(), {"X-Effect-Gateway": "reconciled"})
                    set_state(op_key, "needs_human")
                    log(op_key, "escalated", "422 but PR not visible")
                    return self.reply(409, UNKNOWN, {"X-Effect-Gateway": "escalated"})
                return self.finish(op_key, code, data)
            except Ambiguous as e:
                set_state(op_key, "ambiguous")
                log(op_key, "ambiguous", str(e))
            found, listed = find_pr(owner, repo, branch, base, wait)
            if found:
                out = json.dumps(found)
                set_state(op_key, "reconciled", code=201, body=out)
                log(op_key, "reconciled", "found upstream")
                return self.reply(201, out.encode(), {"X-Effect-Gateway": "reconciled"})
            if listed and LIST_CONSISTENT:
                log(op_key, "not_found_upstream_retry")
                try:
                    code, data = forward("POST", path, hdrs, body)
                    return self.finish(op_key, code, data)
                except Ambiguous:
                    pass
            elif listed:
                log(op_key, "not_found_after_wait", f"{RECONCILE_WAIT}s")
            set_state(op_key, "needs_human")
            log(op_key, "escalated", "reconcile")
            return self.reply(409, UNKNOWN, {"X-Effect-Gateway": "escalated"})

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
