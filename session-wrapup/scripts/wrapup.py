"""session-wrapup CLI: list | collect | render.

  wrapup list [text] [--all] [--n 15] [--json]
      Sessions of this repo (Claude Code + OpenCode), current branch first (★), then by last activity.
      `text` filters on title, first prompt, branch or session id.
  wrapup collect <selector> [--base REV] [--head REV] [--offline]
      selector: a number from `list`, `last`, a session id (prefix), or text as for `list`
  wrapup render <name>
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import analyze  # noqa: E402
import category  # noqa: E402
import features  # noqa: E402
import gitinfo  # noqa: E402
import labels as labelling  # noqa: E402
import leaks  # noqa: E402
import models  # noqa: E402
import policy  # noqa: E402
import project  # noqa: E402
import ticket  # noqa: E402
from adapters import claude_code, opencode  # noqa: E402
from util import cache_dir, fmt_duration, local_time, read_json, read_jsonc, write_json  # noqa: E402

SCHEMA = 1
# Subagent types the agents ship with; a definition file of the same name in the repo or home wins.
CLAUDE_BUILTIN_AGENTS = {"general-purpose", "Explore", "Plan", "statusline-setup", "claude-code-guide", "fork"}
OPENCODE_BUILTIN_AGENTS = {"general", "explore", "build", "plan"}
ACTIVE_SECONDS = 120


# ---------- session discovery ----------

def _inside(path, root):
    if not path:
        return False
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def discover(root):
    """All Sessions of this repo, both agents. Returns (sessions, hidden_wrapups, notes).

    Order: sessions on the current branch first, then by last activity, newest first."""
    sessions, hidden, notes = [], 0, []
    trees = gitinfo.worktrees(root)
    history = gitinfo.BranchHistory(root)
    for path in claude_code.session_files(root, trees):
        try:
            p = claude_code.peek(path)
        except OSError as e:
            notes.append("claude-code: cannot read %s (%s)" % (path, e.__class__.__name__))
            continue
        if not p["start"] or not any(_inside(p["cwd"], r) for r in [root] + trees):
            continue
        if (p["first_prompt"] or "").lstrip().startswith(analyze.WRAPUP_CMD):
            hidden += 1
            continue
        branch = p["branch"] or history.at(p["start"])
        edits = [f for name, inp in p["tool_calls"] for f in category.edited_paths(name, inp)]
        tests = sum(1 for name, inp in p["tool_calls"] if analyze.is_test_command(inp.get("command")))
        sessions.append({"agent": "claude-code", "id": p["id"], "title": p["title"],
                         "first_prompt": p["first_prompt"] or "", "branch": branch,
                         "model": p["model"], "start": p["start"], "last": p["last"],
                         "kind": category.classify(edits, tests, _home_of(p["cwd"], [root] + trees), branch),
                         "ref": {"agent": "claude-code", "path": path}})
    try:
        for o in opencode.list_sessions(root):
            if o["directory"] and not any(_inside(o["directory"], r) for r in [root] + trees):
                continue
            title = o["title"] or ""
            branch = history.at(o["start"])
            sessions.append({"agent": "opencode", "id": o["id"], "title": title, "first_prompt": "",
                             "branch": branch, "model": None, "start": o["start"],
                             "last": o["last"] or o["start"],
                             "kind": _opencode_kind(o, root, branch, notes),
                             "ref": {"agent": "opencode", "id": o["id"]}})
    except opencode.OpenCodeError as e:
        if "not on PATH" not in str(e):
            notes.append("opencode: %s" % e)
    labelled = _labelled_kinds(os.path.join(root, gitinfo.OUT_DIR))
    for s in sessions:
        s["kind"] = category.with_label(s["kind"], labelled.get(s["id"]))
    current = history.current
    now = time.time()
    for s in sessions:
        s["current_branch"] = bool(current and s["branch"] == current)
        s["active"] = bool(s["last"] and now - s["last"] < ACTIVE_SECONDS)
    sessions.sort(key=lambda s: (not s["current_branch"], -(s["last"] or 0)))
    return sessions, hidden, notes


def _labelled_kinds(out_dir):
    """{session id: labels} of existing wrap-ups, so the list can show a kind the labeller already chose."""
    out = {}
    for f in os.listdir(out_dir) if os.path.isdir(out_dir) else []:
        if f.endswith(".json") and not f.endswith((".pairs.json", ".labels.json")):
            rec = read_json(os.path.join(out_dir, f)) or {}
            sid = (rec.get("session") or {}).get("id") if isinstance(rec, dict) else None
            labels = read_json(os.path.join(out_dir, f[:-len(".json")] + ".labels.json"))
            if sid and isinstance(labels, dict):
                out[sid] = labels
    return out


def _home_of(cwd, roots):
    """The repo root or worktree a session ran in."""
    for r in sorted(roots, key=len, reverse=True):
        if _inside(cwd, r):
            return r
    return roots[0]


def _opencode_kind(o, root, branch, notes):
    """Kind for an OpenCode session from its export, cached until the session changes."""
    path = os.path.join(cache_dir(), "opencode", re.sub(r"[^A-Za-z0-9_-]", "_", o["id"]) + ".json")
    cached = read_json(path)
    if not (cached and cached.get("last") == o["last"]):
        if any(n.startswith("opencode: kind") for n in notes):
            return None  # an export already failed in this run; don't wait on each one
        try:
            s = opencode.load(opencode.export(o["id"], cwd=root, timeout=30))
        except opencode.OpenCodeError as e:
            if not any(n.startswith("opencode: kind") for n in notes):
                notes.append("opencode: kind unknown for some sessions (%s)" % e)
            return None
        edits, tests = analyze.edits_and_tests(s["events"])
        cached = {"last": o["last"], "edits": edits, "tests": tests}
        write_json(path, cached)
    return category.classify(cached["edits"], cached["tests"], root, branch)


def _label(s):
    return s["title"] or re.sub(r"\s+", " ", s["first_prompt"]).strip() or "(no title)"


KIND_WORDS = {"impl": "implement", "implement": "implement", "implementation": "implement",
              "spec": "spec", "specs": "spec", "docs": "spec", "idea": "idea", "ideas": "idea",
              "invest": "investigate", "investigate": "investigate", "debug": "investigate",
              "question": "question", "questions": "question", "q&a": "question"}


def matches(s, text):
    low = text.lower()
    if low in KIND_WORDS:
        return bool(s.get("kind")) and s["kind"]["kind"] == KIND_WORDS[low]
    fields = (s["title"], s["first_prompt"], s["branch"], s["id"])
    if any(low in (f or "").lower() for f in fields):
        return True
    m = re.fullmatch(r"#?(\d+)", text)
    return bool(m and re.search(r"(^|\D)%s(\D|$)" % m.group(1), s["branch"] or ""))


def _load(ref, root):
    if ref["agent"] == "claude-code":
        return claude_code.load(ref["path"])
    try:
        data = opencode.export(ref["id"], cwd=root)
        s = opencode.load(data, child_loader=lambda cid: _export_quiet(cid, root))
    except opencode.OpenCodeError as e:
        raise SystemExit("Cannot read OpenCode session %s: %s" % (ref["id"], e))
    if not any(e["kind"] == "user" for e in s["events"]):
        raise SystemExit(
            "OpenCode session %s exported, but its format wasn't understood (no user messages found).\n"
            "Please report the output of: opencode session export %s | head -c 3000" % (ref["id"], ref["id"]))
    if not s.get("agent_version"):
        s["agent_version"], s["agent_version_source"] = opencode.version(), "installed now"
    return s


def _export_quiet(cid, root):
    try:
        return opencode.export(cid, cwd=root)
    except opencode.OpenCodeError:
        return None


def select(sessions, selector):
    if not sessions:
        raise SystemExit("No sessions found for this repo.")
    if selector in (None, "", "last"):
        return sessions[0]
    if selector.isdigit() and 1 <= int(selector) <= len(sessions) and len(selector) <= 3:
        return sessions[int(selector) - 1]
    # Errors name no session: the agent reads this output, and nothing about other sessions should reach it.
    hits = [s for s in sessions if s["id"].startswith(selector)] or [s for s in sessions if matches(s, selector)]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise SystemExit("%d sessions match %r; list them to choose one." % (len(hits), selector))
    raise SystemExit("No session matches %r." % selector)


# ---------- collect ----------

def _instructions(agent, root, base):
    home = os.path.expanduser("~")

    def size(text):
        return len(text) if text is not None else None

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
                out.append({"scope": "project", "file": p, "chars": size(t)})
        g = disk(os.path.join(home, ".claude", "CLAUDE.md"))
        if g is not None:
            out.append({"scope": "global", "file": "~/.claude/CLAUDE.md", "chars": size(g)})
    else:
        for p in ("AGENTS.md", "CLAUDE.md"):
            t = project.read_at(root, base, p)
            if t is not None:
                out.append({"scope": "project", "file": p, "chars": size(t)})
                break
        for p, label in ((os.path.join(home, ".config", "opencode", "AGENTS.md"), "~/.config/opencode/AGENTS.md"),
                         (os.path.join(home, ".claude", "CLAUDE.md"), "~/.claude/CLAUDE.md")):
            g = disk(p)
            if g is not None:
                out.append({"scope": "global", "file": label, "chars": size(g)})
                break
    return out


def _cost(reqs, s, cat, default_model=None):
    """(USD, source): the agent's logged cost if any, else tokens x the exact models.dev price
    for the provider the log names. Without a logged provider there is no price."""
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


def _subagent_def(agent, name, root):
    """Where a subagent type is defined: project / user (read now) / plugin / built-in, or None if unknown."""
    if not name:
        return None
    if ":" in name:
        return "plugin"
    home = os.path.expanduser("~")
    if agent == "claude-code":
        dirs = [("project", os.path.join(root, ".claude", "agents")), ("user", os.path.join(home, ".claude", "agents"))]
        builtin = CLAUDE_BUILTIN_AGENTS
    else:
        dirs = [("project", os.path.join(root, ".opencode", d)) for d in ("agent", "agents")] + \
               [("user", os.path.join(home, ".config", "opencode", d)) for d in ("agent", "agents")]
        builtin = OPENCODE_BUILTIN_AGENTS
    for where, d in dirs:
        if os.path.isfile(os.path.join(d, name + ".md")):
            return where
    return "built-in" if name in builtin else None


def _subagents(s, cat, root):
    out = []
    for sub in s.get("subagents") or []:
        reqs = sub.get("requests") or []
        cost, source = _cost(reqs, s, cat, sub.get("model"))
        start, end = sub.get("start"), sub.get("end")
        out.append({"type": sub.get("name"), "defined": _subagent_def(s["agent"], sub.get("name"), root),
                    "description": sub.get("description"), "model": sub.get("model"),
                    "start": start, "duration": (end - start) if start and end else None,
                    "tool_calls": sub.get("tool_calls", 0),
                    "tokens_in": sum(r["input"] + r["cache_write"] for r in reqs),
                    "tokens_out": sum(r["output"] for r in reqs),
                    "cost": cost, "cost_source": source})
    return out


def _short(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def _context_window(s, root, cat):
    """(tokens, source): from the log, else the agent's model config (read now), else models.dev."""
    model, provider, home = s.get("model"), s.get("provider"), os.path.expanduser("~")
    if not model:
        return None, None
    if s["agent"] == "claude-code":
        if s.get("context_1m"):
            return 1000000, "log: context-1m beta in the API requests"
        for f in (os.path.join(root, ".claude", "settings.local.json"), os.path.join(root, ".claude", "settings.json"),
                  os.path.join(home, ".claude", "settings.json")):
            m = (read_json(f) or {}).get("model")
            if isinstance(m, str) and m.lower().endswith("[1m]") and m[:-4].lower() in model.lower():
                return 1000000, 'config: model "%s" in %s (read now)' % (m, _short(f))
        provider = provider or ("anthropic" if model.startswith("claude-") else None)  # Anthropic's own model ids
    elif provider:
        for f in [os.path.join(root, n) for n in ("opencode.json", "opencode.jsonc")] + \
                 [os.path.join(root, ".opencode", n) for n in ("opencode.json", "opencode.jsonc")] + \
                 [os.path.join(home, ".config", "opencode", n) for n in ("opencode.json", "opencode.jsonc")]:
            cfg = read_jsonc(f) or {}
            m = (((cfg.get("provider") or {}).get(provider) or {}).get("models") or {}).get(model) or {}
            ctx = (m.get("limit") or {}).get("context") if isinstance(m, dict) else None
            if isinstance(ctx, int) and ctx > 0:
                return ctx, "config: provider.%s.models.%s.limit.context in %s (read now)" % (provider, model, _short(f))
    spec = models.find(cat, provider, model)
    ctx = ((spec or {}).get("limit") or {}).get("context")
    return (ctx, "models.dev %s/%s" % (provider, model)) if ctx else (None, None)


def _model_card(s, cat, tok, root):
    spec = models.find(cat, s.get("provider") or "", s.get("model"))
    main = [e for e in s["events"] if e["kind"] == "request"]
    reqs = main + [r for sub in s.get("subagents") or [] for r in sub.get("requests", [])]
    lc = s.get("logged_cost")
    if lc and lc["total"] and not lc["unknown_model_cost"]:
        cost, source = lc["total"], "log"
    else:
        cost, source = _cost(reqs, s, cat)
    provider = s.get("provider")  # from the session log only
    window, window_source = _context_window(s, root, cat)
    return {"id": s.get("model"), "name": (spec or {}).get("name"), "provider": provider,
            "provider_name": models.provider_name(cat, provider) if provider else None,
            "priced_by": "models.dev %s/%s" % (provider, s.get("model")) if spec else None,
            "context_window": window, "context_window_source": window_source,
            "max_output": ((spec or {}).get("limit") or {}).get("output"),
            "peak_context": tok["peak_context"], "tokens": tok, "cost": cost, "cost_source": source}


OUT_SUFFIXES = (".html", ".json", ".pairs.json", ".labels.json", ".label.txt", ".labels.txt")


SLUG_WORDS = 3
_STOP = {"a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "with", "at", "by", "from", "is", "it",
         "this", "that", "be", "as", "into", "via", "lets", "let", "please", "can", "you", "we", "i"}


def slug(text, words=SLUG_WORDS):
    """The first few meaningful words of text, lowercase ASCII, joined by '-'."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    out = [w for w in re.findall(r"[a-z0-9]+", text) if w not in _STOP]
    return "-".join(out[:words])


def _name(agent, session_id, start, ticket_number=None, kind=None, title=None):
    """<start date>-<agent>-<first 8 chars of the session id>-<slug>: unique per Session, readable.

    The slug is ticket-<n>-<kind> when the first prompt references a Ticket, else the Session title."""
    sid = re.sub(r"[^A-Za-z0-9]", "", re.sub(r"^ses_", "", session_id or ""))[:8] or "session"
    day = local_time(start, "%Y-%m-%d") if start else "undated"
    name = "%s-%s-%s" % (day, "claude" if agent == "claude-code" else agent, sid)
    if ticket_number is not None:
        tail = slug("ticket %s %s" % (ticket_number, kind or ""))
    else:
        tail = slug(title)
    return name + ("-" + tail if tail else "")


def _replace_previous(out_dir, session_id):
    """Delete every earlier wrap-up of this Session (any name, labels included); return the names removed."""
    removed = []
    for f in sorted(os.listdir(out_dir)) if os.path.isdir(out_dir) else []:
        if not f.endswith(".json") or f.endswith((".pairs.json", ".labels.json")):
            continue
        rec = read_json(os.path.join(out_dir, f)) or {}
        if isinstance(rec, dict) and (rec.get("session") or {}).get("id") == session_id:
            name = f[:-len(".json")]
            for suffix in OUT_SUFFIXES:
                try:
                    os.remove(os.path.join(out_dir, name + suffix))
                except OSError:
                    pass
            removed.append(name)
    return removed


def collect(args):
    root = gitinfo.repo_root()
    sessions, _, _ = discover(root)
    chosen = select(sessions, args.selector)
    s = _load(chosen["ref"], root)
    analyze.cut_at_wrapup(s)
    notes = []
    branch = s.get("branch") or chosen.get("branch") or gitinfo.current_branch(root)
    t = analyze.timing(s["events"])
    home = _home_of(s.get("cwd"), [root] + gitinfo.worktrees(root))
    base, head, note, range_source = gitinfo.resolve_range(root, branch, args.base, args.head,
                                                           t["start"], t["end"], home)
    if note:
        notes.append(note)
    branches = gitinfo.BranchHistory(home).during(t["start"], t["end"]) if t["start"] else []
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
    if s.get("cut") and s.get("logged_cost"):
        notes.append("cost is the agent's session total and includes the part after /session-wrapup")
    pol, sec, seen, rule_of = _security(s, root, home, base, head, t["start"])
    pairs, qstats = analyze.questions(s["events"])
    edits, tests = analyze.edits_and_tests(s["events"])
    kind = category.classify(edits, tests, _home_of(s.get("cwd"), [root] + gitinfo.worktrees(root)), branch)
    card = features.chips(s)
    out_dir = os.path.join(root, gitinfo.OUT_DIR)
    name = _name(s["agent"], s["session_id"], t["start"], num, (kind or {}).get("kind"),
                 chosen.get("title") or s.get("title") or s.get("first_prompt"))
    replaced = _replace_previous(out_dir, s["session_id"])
    record = {
        "schema": SCHEMA, "generated": time.time(), "name": name,
        "session": {"agent": s["agent"], "agent_version": s.get("agent_version"), "id": s["session_id"],
                    "source": s["source"], "cwd": s.get("cwd"), "branch": branch,
                    "title": chosen.get("title") or s.get("title"),
                    "resumed": bool(s.get("resumed")), "cut_at_wrapup": s.get("cut", False),
                    "first_prompt": s.get("first_prompt", "")},
        "git": {"base": base, "head": head, "range_source": range_source, "branches": branches or [branch],
                "files": files, "diffs": diffs,
                "commits": len(commits), "commit_times": sorted(c["time"] for c in commits),
                "commits_outside_session": outside,
                "uncommitted_files": gitinfo.uncommitted(root)},
        "ticket": tk,
        "kind": kind,
        "project": project.facts(root, base),
        "agent_card": {"name": card["name"], "version": s.get("agent_version"),
                       "version_source": s.get("agent_version_source", "log"), "chips": card["chips"],
                       "features_checked_for": card["checked_version"],
                       "instructions": _instructions(s["agent"], root, base)},
        "model_card": _model_card(s, cat, tok, root),
        "session_card": {"timing": t, "counts": analyze.counts(s), "tests": analyze.test_runs(s["events"])},
        "subagents": _subagents(s, cat, root),
        "permissions": analyze.permissions(s),
        "questions": qstats,
        "timeline": analyze.timeline(s, rule_of),
        "security": sec,
        "policy": pol,
        "notes": notes,
    }
    # No secret value is stored anywhere: everything written (and later read by the labeller) is redacted.
    record, pairs = leaks.redact_tree(record, seen), leaks.redact_tree(pairs, seen)
    write_json(os.path.join(out_dir, name + ".json"), record)
    write_json(os.path.join(out_dir, name + ".pairs.json"), pairs)
    # Kept short on purpose: the agent reads this output.
    print("name: %s" % name)
    needs_kind = bool(kind) and kind["kind"] is None
    todo = labelling.input_text(pairs, record["session"]["first_prompt"] or "" if needs_kind else None)
    if todo:
        rel = os.path.join(gitinfo.OUT_DIR, name)
        with open(os.path.join(out_dir, name + ".label.txt"), "w", encoding="utf-8") as f:
            f.write(todo)
        print("labels: MISSING -> read %s.label.txt, write %s.labels.txt" % (rel, rel))
    else:
        print("labels: none needed")


OPENCODE_RESOURCE = {"grep": ("pattern",), "glob": ("pattern",), "webfetch": ("url",), "websearch": ("query",),
                     "task": ("subagent_type", "agent", "subagent"), "subagent": ("subagent_type", "agent", "subagent")}


def _security(s, root, home, base, head, start):
    """(policy at session time, security findings) for one Session."""
    cwd = s.get("cwd") or home or root
    if s["agent"] == "claude-code":
        pol = policy.claude_code(cwd, base, start)
        extra = lambda name: False
    else:
        pol = policy.opencode(cwd, home or root, base, start, s.get("recorded_permission"), s.get("agents_used"))
        extra = lambda name: name not in opencode.BUILTIN_TOOLS  # MCP tools are named <server>_<tool>

    agent = (s.get("agents_used") or [None])[0]  # OpenCode: the session's own agent (build when unknown)

    def rule_of(ev):
        inp = ev.get("input") or {}
        name = ev.get("name")
        cat = analyze.tool_category(name)
        if cat == "shell":
            target = inp.get("command")
        elif s["agent"] != "claude-code" and name in OPENCODE_RESOURCE:  # what OpenCode checks for these
            target = next((inp.get(k) for k in OPENCODE_RESOURCE[name] if inp.get(k)), None)
        else:
            target = inp.get("file_path") or inp.get("filePath") or inp.get("path")
        return policy.decide(pol, name, target if isinstance(target, str) else None, cwd, agent=agent)

    def policy_of(ev):
        rule = rule_of(ev)
        perm = ev.get("permission")
        how = analyze._decision(perm, ev.get("denied"))
        if how == "auto":
            how = "auto (%s)" % (perm.get("reason") or perm.get("source") or "other")
        return "%s · allowed: %s" % (rule, {"approved": "you approved"}.get(how, how)) if how else rule

    sec, seen = leaks.scan(s, gitinfo.added_lines(root, base, head), roots=[cwd, home, root],
                           outbound_extra=extra, policy_of=policy_of)
    return pol, sec, seen, rule_of


# ---------- CLI ----------

def cmd_list(args):
    root = gitinfo.repo_root()
    sessions, hidden, notes = discover(root)
    numbered = list(enumerate(sessions, 1))
    if args.text:
        numbered = [(i, x) for i, x in numbered if matches(x, args.text)]
    shown = numbered if args.all or args.text else numbered[: args.n]
    if args.json:
        print(json.dumps(leaks.redact_tree([dict(x, n=i) for i, x in shown]), indent=2))
        return
    if not shown:
        print("No sessions found for %s%s" % (root, " matching %r" % args.text if args.text else ""))
    else:
        print("#    kind   last active  dur      agent · model                  branch                   title"
              "                                       id")
        for i, x in shown:
            agent = "%s · %s" % ("claude" if x["agent"] == "claude-code" else x["agent"],
                                 re.sub(r"^claude-", "", x["model"] or "?"))
            last = local_time(x["last"], "%m-%d %H:%M") if x["last"] else "?"
            dur = fmt_duration(x["last"] - x["start"]) if x["last"] and x["start"] else "?"
            title = re.sub(r"\s+", " ", leaks.redact(_label(x)))
            title = title if len(title) <= 42 else title[:41] + "…"
            mark = "★" if x["current_branch"] else " "
            if x["active"]:
                title += " (active now)"
            k = x.get("kind")
            kind = ((category.SHORT[k["kind"]] if k["kind"] else "—") + ("*" if k["source"] == "branch" else "")) \
                if k else "?"
            print("%-3d %s %-6s %-12s %-8s %-30s %-24s %-43s %s" % (
                i, mark, kind, last, dur, agent[:30], (x["branch"] or "—")[:24], title, x["id"][:8] if x["agent"] == "claude-code" else x["id"]))
    rest = []
    if len(numbered) > len(shown):
        rest.append("+ %d more · wrapup list --all" % (len(numbered) - len(shown)))
    if hidden:
        rest.append("%d wrap-up session%s hidden" % (hidden, "" if hidden == 1 else "s"))
    if any(x["current_branch"] for _, x in shown):
        rest.append("★ = on the current branch")
    if any(x.get("kind") and x["kind"]["source"] == "branch" for _, x in shown):
        rest.append("* = kind from branch prefix")
    if any(x.get("kind") and x["kind"]["kind"] is None for _, x in shown):
        rest.append("— = changed nothing; idea / invest / q&a is set when it's wrapped up")
    if rest:
        print(" · ".join(rest))
    for n in notes:
        print("note: " + n)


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
    pl.add_argument("text", nargs="?", help="filter on title, first prompt, branch or session id")
    pl.add_argument("--n", type=int, default=15)
    pl.add_argument("--all", action="store_true")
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
