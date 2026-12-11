"""session-wrapup CLI: list | collect | render.

  wrapup list [--n 10] [--json]
  wrapup collect <selector> [--base REV] [--head REV] [--offline]
      selector: a number from `list`, `last`, `#214` / any text in first prompt or branch,
                or a session id (prefix)
  wrapup render <name>
"""
import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import analyze  # noqa: E402
import features  # noqa: E402
import gitinfo  # noqa: E402
import models  # noqa: E402
import project  # noqa: E402
import ticket  # noqa: E402
from adapters import claude_code, opencode  # noqa: E402
from util import fmt_duration, local_time, read_json, write_json  # noqa: E402

SCHEMA = 1


# ---------- session discovery ----------

def _summary(s, ref):
    analyze.cut_at_wrapup(s)
    t = analyze.timing(s["events"])
    return {"agent": s["agent"], "id": s["session_id"], "ref": ref, "start": t["start"],
            "duration": t["total"], "model": s.get("model"), "branch": s.get("branch"),
            "first_prompt": s.get("first_prompt", ""), "resumed": s.get("resumed")}


def _is_wrapup(s):
    fp = (s.get("first_prompt") or "").lstrip()
    first = next((e for e in s["events"] if e["kind"] == "user"), None)
    return fp.startswith(analyze.WRAPUP_CMD) or bool(first and first.get("wrapup"))


def discover(root, n=10):
    """Newest Sessions for this repo, both agents, wrap-up sessions excluded."""
    found = []
    for path in claude_code.session_files(root)[: n + 5]:
        try:
            s = claude_code.load(path, with_subagents=False)
        except (OSError, ValueError, KeyError):
            continue
        if not s["events"] or _is_wrapup(s):
            continue
        found.append(_summary(s, {"agent": "claude-code", "path": path}))
    for entry in opencode.list_sessions(root, n + 5):
        sid = entry.get("id") or entry.get("ID") or entry.get("sessionID")
        if not sid or entry.get("parentID"):
            continue
        data = opencode.export(sid, cwd=root)
        if not data:
            continue
        s = opencode.load(data)
        if not s["events"] or _is_wrapup(s):
            continue
        found.append(_summary(s, {"agent": "opencode", "id": sid}))
    found.sort(key=lambda x: x["start"] or 0, reverse=True)
    return found[:n]


def _load(ref, root):
    if ref["agent"] == "claude-code":
        return claude_code.load(ref["path"])
    data = opencode.export(ref["id"], cwd=root)
    if not data:
        raise SystemExit("opencode session export %s failed" % ref["id"])
    s = opencode.load(data, child_loader=lambda cid: opencode.export(cid, cwd=root))
    s["agent_version"] = s.get("agent_version") or opencode.version()
    return s


def select(sessions, selector):
    if not sessions:
        raise SystemExit("No sessions found for this repo.")
    if selector in (None, "", "last"):
        return sessions[0]
    if selector.isdigit() and 1 <= int(selector) <= len(sessions) and len(selector) <= 2:
        return sessions[int(selector) - 1]
    for s in sessions:
        if s["id"].startswith(selector):
            return s
    low = selector.lower()
    for s in sessions:
        if low in (s["first_prompt"] or "").lower() or low in (s["branch"] or "").lower():
            return s
    if selector.startswith("#"):
        num = selector[1:]
        for s in sessions:
            if re.search(r"(^|\D)%s(\D|$)" % re.escape(num), s["branch"] or ""):
                return s
    raise SystemExit("No session matches %r." % selector)


# ---------- collect ----------

def _instructions(agent, root, base):
    home = os.path.expanduser("~")

    def size(text):
        return round(len(text) / 4) if text is not None else None

    def disk(path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None

    out = []
    if agent == "claude-code":
        for p in ("CLAUDE.md", ".claude/CLAUDE.md"):
            t = project.read_at(root, base, p)
            if t is not None:
                out.append({"scope": "project", "file": p, "tokens": size(t)})
        g = disk(os.path.join(home, ".claude", "CLAUDE.md"))
        if g is not None:
            out.append({"scope": "global", "file": "~/.claude/CLAUDE.md", "tokens": size(g)})
    else:
        for p in ("AGENTS.md", "CLAUDE.md"):
            t = project.read_at(root, base, p)
            if t is not None:
                out.append({"scope": "project", "file": p, "tokens": size(t)})
                break
        for p, label in ((os.path.join(home, ".config", "opencode", "AGENTS.md"), "~/.config/opencode/AGENTS.md"),
                         (os.path.join(home, ".claude", "CLAUDE.md"), "~/.claude/CLAUDE.md")):
            g = disk(p)
            if g is not None:
                out.append({"scope": "global", "file": label, "tokens": size(g)})
                break
    return out


def _cost(reqs, s, cat, default_model=None):
    """(USD, source): the agent's logged cost if any, else tokens x models.dev price."""
    logged = sum(r["cost"] for r in reqs if r.get("cost"))
    if logged:
        return logged, "log"
    cost, priced, specs = 0.0, 0, {}
    for r in reqs:
        m = r.get("model") or default_model or s.get("model")
        if m not in specs:
            specs[m] = models.find(cat, s.get("provider") or "", m)
        c = models.request_cost(specs[m], r)
        if c is not None:
            cost += c
            priced += 1
    return (cost, "api-price") if priced else (None, None)


def _subagents(s, cat):
    out = []
    for sub in s.get("subagents") or []:
        reqs = sub.get("requests") or []
        cost, source = _cost(reqs, s, cat, sub.get("model"))
        start, end = sub.get("start"), sub.get("end")
        out.append({"type": sub.get("name"), "description": sub.get("description"), "model": sub.get("model"),
                    "start": start, "duration": (end - start) if start and end else None,
                    "tool_calls": sub.get("tool_calls", 0),
                    "tokens_in": sum(r["input"] + r["cache_write"] for r in reqs),
                    "tokens_out": sum(r["output"] for r in reqs),
                    "cost": cost, "cost_source": source})
    return out


def _model_card(s, cat, tok):
    spec = models.find(cat, s.get("provider") or "", s.get("model"))
    main = [e for e in s["events"] if e["kind"] == "request"]
    reqs = main + [r for sub in s.get("subagents") or [] for r in sub.get("requests", [])]
    cost, source = _cost(reqs, s, cat)
    provider = (spec or {}).get("provider") or s.get("provider")
    return {"id": s.get("model"), "name": (spec or {}).get("name"), "provider": provider,
            "provider_name": models.provider_name(cat, provider) if provider else None,
            "context_window": ((spec or {}).get("limit") or {}).get("context"),
            "max_output": ((spec or {}).get("limit") or {}).get("output"),
            "peak_context": tok["peak_context"], "tokens": tok, "cost": cost, "cost_source": source}


def _name(out_dir, branch, session_id):
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", branch or "session").strip("-") or "session"
    existing = read_json(os.path.join(out_dir, name + ".json"))
    if existing and existing.get("session", {}).get("id") != session_id:
        name += "-" + re.sub(r"[^A-Za-z0-9]", "", session_id)[:6]
    return name


def collect(args):
    root = gitinfo.repo_root()
    ref = select(discover(root, 10), args.selector)["ref"]
    s = _load(ref, root)
    analyze.cut_at_wrapup(s)
    notes = []
    branch = s.get("branch") or gitinfo.current_branch(root)
    base, head, note = gitinfo.resolve_range(root, branch, args.base, args.head)
    if note:
        notes.append(note)
    t = analyze.timing(s["events"])
    files = gitinfo.changed_files(root, base, head)
    diffs = {}
    for f in files:
        lines, hidden = gitinfo.file_hunks(root, base, head, f)
        diffs[f["path"]] = {"lines": lines, "hidden": hidden}
    commits = gitinfo.commits(root, base, head)
    outside = [c["sha"][:7] for c in commits
               if t["start"] and (c["time"] < t["start"] - 60 or c["time"] > t["end"] + 60)]
    tok = analyze.tokens(s)
    cat, mnote = models.catalogue(offline=args.offline)
    if mnote:
        notes.append(mnote)
    tk, tnote = None, None
    num = ticket.reference(s.get("first_prompt"))
    if num is not None:
        tk, tnote = ticket.fetch(root, num, gitinfo.remote_url(root))
        if tnote:
            notes.append(tnote)
    pairs, qstats = analyze.questions(s["events"])
    card = features.chips(s)
    out_dir = os.path.join(root, gitinfo.OUT_DIR)
    name = _name(out_dir, branch, s["session_id"])
    record = {
        "schema": SCHEMA, "generated": time.time(), "name": name,
        "session": {"agent": s["agent"], "agent_version": s.get("agent_version"), "id": s["session_id"],
                    "source": s["source"], "cwd": s.get("cwd"), "branch": branch,
                    "resumed": bool(s.get("resumed")), "cut_at_wrapup": s.get("cut", False),
                    "first_prompt": s.get("first_prompt", "")},
        "git": {"base": base, "head": head, "files": files, "diffs": diffs,
                "commits": len(commits), "commits_outside_session": outside,
                "uncommitted_files": gitinfo.uncommitted(root)},
        "ticket": tk,
        "project": project.facts(root, base),
        "agent_card": {"name": card["name"], "version": s.get("agent_version"), "chips": card["chips"],
                       "features_checked_for": card["checked_version"],
                       "instructions": _instructions(s["agent"], root, base)},
        "model_card": _model_card(s, cat, tok),
        "session_card": {"timing": t, "counts": analyze.counts(s), "tests": analyze.test_runs(s["events"])},
        "subagents": _subagents(s, cat),
        "questions": qstats,
        "notes": notes,
    }
    write_json(os.path.join(out_dir, name + ".json"), record)
    write_json(os.path.join(out_dir, name + ".pairs.json"), pairs)
    labels = os.path.join(out_dir, name + ".labels.json")
    print("name: %s" % name)
    print("wrote: %s" % os.path.join(out_dir, name + ".json"))
    print("pairs: %d -> %s" % (len(pairs), os.path.join(out_dir, name + ".pairs.json")))
    if os.path.exists(labels):
        print("labels: already exist, keep them (%s)" % labels)
    elif pairs:
        print("labels: MISSING -> write %s" % labels)
    else:
        print("labels: none needed")


# ---------- CLI ----------

def cmd_list(args):
    root = gitinfo.repo_root()
    sessions = discover(root, args.n)
    if args.json:
        import json
        print(json.dumps(sessions, indent=2))
        return
    if not sessions:
        print("No sessions found for %s" % root)
        return
    print("#   start             dur      agent        model                    branch                  first prompt")
    for i, x in enumerate(sessions, 1):
        start = local_time(x["start"], "%Y-%m-%d %H:%M") if x["start"] else "?"
        prompt = re.sub(r"\s+", " ", x["first_prompt"] or "")[:60]
        print("%-3d %-17s %-8s %-12s %-24s %-23s %s" % (
            i, start, fmt_duration(x["duration"]), x["agent"], (x["model"] or "?")[:24],
            (x["branch"] or "—")[:23], prompt))


def cmd_render(args):
    import render
    root = gitinfo.repo_root()
    path = render.render_files(os.path.join(root, gitinfo.OUT_DIR), args.name)
    print("html: %s" % path)


def main(argv=None):
    p = argparse.ArgumentParser(prog="wrapup", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd")
    pl = sub.add_parser("list")
    pl.add_argument("--n", type=int, default=10)
    pl.add_argument("--json", action="store_true")
    pc = sub.add_parser("collect")
    pc.add_argument("selector", nargs="?", default="last")
    pc.add_argument("--base")
    pc.add_argument("--head")
    pc.add_argument("--offline", action="store_true", help="don't fetch models.dev")
    pr = sub.add_parser("render")
    pr.add_argument("name")
    args = p.parse_args(argv)
    if args.cmd == "list":
        cmd_list(args)
    elif args.cmd == "collect":
        collect(args)
    elif args.cmd == "render":
        cmd_render(args)
    else:
        p.print_help()


if __name__ == "__main__":
    main()
