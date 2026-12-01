"""PR endpoints for the fake GitHub (mixed into server.py's handler).

POST  /repos/{o}/{r}/pulls         201, or 422 'already exists' for an open PR with the same head+base
GET   /repos/{o}/{r}/pulls         list; supports state=all and head=owner:branch
PATCH /repos/{o}/{r}/pulls/{n}     {"state": "closed"}
"""
import re

PULLS = re.compile(r"^/repos/([^/]+)/([^/]+)/pulls(?:/(\d+))?$")
prs = []


def handle(h, method, path, query, lock):
    """Return True if the request was handled."""
    m = PULLS.match(path)
    if not m:
        return False
    owner, repo, num = m.groups()
    if method == "GET" and not num:
        head = None
        for kv in query.split("&"):
            if kv.startswith("head="):
                head = kv[5:].split(":")[-1]
        with lock:
            rows = [p for p in reversed(prs) if head is None or p["head"]["ref"] == head]
        h.send(200, rows)
    elif method == "POST" and not num:
        p = h.body()
        head = (p.get("head") or "").split(":")[-1]
        with lock:
            if any(x["state"] == "open" and x["head"]["ref"] == head and x["base"]["ref"] == p.get("base")
                   for x in prs):
                return h.send(422, {"message": "Validation Failed", "errors": [
                    {"message": f"A pull request already exists for {owner}:{head}."}]}) or True
            n = len(prs) + 1
            pr = {"number": n, "title": p.get("title"), "state": "open", "head": {"ref": head},
                  "base": {"ref": p.get("base")}, "html_url": f"https://github.example/{owner}/{repo}/pull/{n}"}
            prs.append(pr)
        h.send(201, pr)
    elif method == "PATCH" and num:
        p = h.body()
        with lock:
            for x in prs:
                if x["number"] == int(num):
                    x.update({k: v for k, v in p.items() if k in ("state", "title")})
                    return h.send(200, x) or True
        h.send(404, {"message": "Not Found"})
    else:
        return False
    return True
