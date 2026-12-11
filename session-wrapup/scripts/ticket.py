"""Ticket lookup: `#<n>` in the first prompt -> GitHub (gh) or GitLab (glab) issue."""
import json
import re
import time

from util import try_run

REF = re.compile(r"(?<![\w/])#(\d+)\b")


def reference(text):
    m = REF.search(text or "")
    return int(m.group(1)) if m else None


def host_kind(remote):
    host = re.sub(r"^[a-z+]+://", "", remote or "")
    host = re.sub(r"^[^@/]+@", "", host).split("/")[0].split(":")[0].lower()
    if host == "github.com" or host.endswith(".github.com") or "github" in host:
        return "github"
    if "gitlab" in host:
        return "gitlab"
    if host and try_run(["glab", "config", "get", "host", "--host", host]) is not None:
        return "gitlab"
    return None


def fetch(root, number, remote):
    """Return (ticket dict or None, note or None)."""
    kind = host_kind(remote)
    if kind == "github":
        out = try_run(["gh", "issue", "view", str(number), "--json",
                       "title,body,labels,createdAt,url"], cwd=root, timeout=30)
        if out is None:
            return None, "ticket #%d: gh missing, not logged in, or issue not found" % number
        d = json.loads(out)
        return {"source": "github", "number": number, "title": d.get("title", ""),
                "body": d.get("body") or "", "labels": [l.get("name") for l in d.get("labels") or []],
                "created": d.get("createdAt"), "url": d.get("url"), "fetched": time.time()}, None
    if kind == "gitlab":
        out = try_run(["glab", "issue", "view", str(number), "-F", "json"], cwd=root, timeout=30)
        if out is None:
            return None, "ticket #%d: glab missing, not logged in, or issue not found" % number
        d = json.loads(out)
        return {"source": "gitlab", "number": number, "title": d.get("title", ""),
                "body": d.get("description") or "", "labels": d.get("labels") or [],
                "created": d.get("created_at"), "url": d.get("web_url"), "fetched": time.time()}, None
    return None, "ticket #%d: origin is neither GitHub nor GitLab" % number
