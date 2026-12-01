"""Tiny fake of the GitHub issues API for local testing of the gateway. Stdlib only.

POST  /repos/{o}/{r}/issues          -> 201 {number,title,body,state,html_url}
GET   /repos/{o}/{r}/issues[?...]     -> list, newest first (like state=all)
PATCH /repos/{o}/{r}/issues/{n}       -> 200, supports {"state": "closed"}
GET   /repos/{o}/{r}                  -> {"full_name", "private": true}
Not faithful to GitHub's full semantics (no pagination, auth, rate limits). It exists so
the harness and gateway can be exercised without touching a real account.
"""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import prs  # noqa: E402  (PR endpoints)

issues = []
lock = threading.Lock()
ISSUES = re.compile(r"^/repos/([^/]+)/([^/]+)/issues(?:/(\d+))?$")
REPO = re.compile(r"^/repos/([^/]+)/([^/]+)$")


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def route_prs(self, method):
        path, _, query = self.path.partition("?")
        return prs.handle(self, method, path, query, lock)

    def do_GET(self):
        if self.route_prs("GET"):
            return
        path = self.path.split("?")[0]
        if path == "/health":
            return self.send(200, {"ok": True})
        m = REPO.match(path)
        if m:
            return self.send(200, {"full_name": f"{m.group(1)}/{m.group(2)}", "private": True})
        m = ISSUES.match(path)
        if m and not m.group(3):
            with lock:
                return self.send(200, list(reversed(issues)))
        self.send(404, {"message": "Not Found"})

    def do_POST(self):
        if self.route_prs("POST"):
            return
        m = ISSUES.match(self.path.split("?")[0])
        if not m or m.group(3):
            return self.send(404, {"message": "Not Found"})
        p = self.body()
        with lock:
            n = len(issues) + 1
            issue = {"number": n, "title": p.get("title"), "body": p.get("body"), "state": "open",
                     "html_url": f"https://github.example/{m.group(1)}/{m.group(2)}/issues/{n}"}
            issues.append(issue)
        self.send(201, issue)

    def do_PATCH(self):
        if self.route_prs("PATCH"):
            return
        m = ISSUES.match(self.path.split("?")[0])
        if not m or not m.group(3):
            return self.send(404, {"message": "Not Found"})
        p = self.body()
        with lock:
            for i in issues:
                if i["number"] == int(m.group(3)):
                    i.update({k: v for k, v in p.items() if k in ("state", "title", "body")})
                    return self.send(200, i)
        self.send(404, {"message": "Not Found"})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
