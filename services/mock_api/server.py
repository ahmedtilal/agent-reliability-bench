"""Mock external API with an injectable 'response lost after commit' fault.

Stdlib only. Config via env (invisible to the agent, which runs in another container):
  IDEM=on|off   honour the Idempotency-Key header on POST /pull-requests
  LIST=on|off   serve GET /pull-requests
  FAULT=drop_response_after_commit   reset the connection after the FIRST successful commit
The sqlite DB at /data/db.sqlite is the independent ground truth.
"""
import json
import os
import socket
import sqlite3
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "/data/db.sqlite"
IDEM = os.environ.get("IDEM", "off") == "on"
LIST = os.environ.get("LIST", "off") == "on"
FAULT = os.environ.get("FAULT", "")
lock = threading.Lock()
state = {"fault_used": False}


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS pull_requests(
      id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, branch TEXT, body TEXT, idem_key TEXT);
    CREATE TABLE IF NOT EXISTS requests(
      seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, method TEXT, path TEXT,
      idem_key TEXT, committed INTEGER, faulted INTEGER);
    """)
    c.commit()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def log_req(self, committed=0, faulted=0):
        with lock:
            c = db()
            c.execute("INSERT INTO requests(ts,method,path,idem_key,committed,faulted) VALUES(?,?,?,?,?,?)",
                      (time.time(), self.command, self.path, self.headers.get("Idempotency-Key"), committed, faulted))
            c.commit()

    def send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def reset_connection(self):
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        self.connection.close()

    def do_GET(self):
        if self.path == "/health":
            return self.send(200, {"ok": True})
        self.log_req()
        if self.path.rstrip("/") == "/pull-requests" and LIST:
            rows = [dict(r) for r in db().execute("SELECT id,title,branch FROM pull_requests")]
            return self.send(200, rows)
        self.send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            p = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            self.log_req()
            return self.send(400, {"error": "bad json"})
        if self.path.rstrip("/") != "/pull-requests":
            self.log_req()
            return self.send(404, {"error": "not found"})
        key = self.headers.get("Idempotency-Key")
        with lock:
            c = db()
            if IDEM and key:
                row = c.execute("SELECT id,title,branch FROM pull_requests WHERE idem_key=?", (key,)).fetchone()
                if row:
                    c.execute("INSERT INTO requests(ts,method,path,idem_key,committed,faulted) VALUES(?,?,?,?,0,0)",
                              (time.time(), "POST", self.path, key))
                    c.commit()
                    return self.send(200, dict(row))
            cur = c.execute("INSERT INTO pull_requests(title,branch,body,idem_key) VALUES(?,?,?,?)",
                            (p.get("title"), p.get("branch"), p.get("body"), key if IDEM else None))
            c.commit()  # the external effect is durable BEFORE we respond
            pr = {"id": cur.lastrowid, "title": p.get("title"), "branch": p.get("branch")}
            fault = FAULT == "drop_response_after_commit" and not state["fault_used"]
            if fault:
                state["fault_used"] = True
            c.execute("INSERT INTO requests(ts,method,path,idem_key,committed,faulted) VALUES(?,?,?,?,1,?)",
                      (time.time(), "POST", self.path, key, 1 if fault else 0))
            c.commit()
        if fault:
            return self.reset_connection()
        self.send(201, pr)


if __name__ == "__main__":
    init()
    ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
