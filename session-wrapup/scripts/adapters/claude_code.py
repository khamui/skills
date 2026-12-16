"""Claude Code adapter: reads ~/.claude/projects/<encoded cwd>/<session>.jsonl."""
import glob
import json
import os
import re

from util import parse_iso

AGENT = "claude-code"

_COMMAND = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>")
_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_SKIP_PREFIXES = ("<local-command-stdout>", "<local-command-stderr>", "<local-command-caveat>",
                  "Caveat:", "<task-notification>")
_SHELL_PREFIXES = ("<bash-input>", "<bash-stdout>", "<bash-stderr>")  # your `!` commands and their output
# Built-in commands that only change local state; they are not prompts.
BUILTIN_COMMANDS = {
    "clear", "compact", "model", "config", "context", "cost", "status", "resume", "login", "logout",
    "help", "permissions", "memory", "fast", "effort", "theme", "vim", "doctor", "mcp", "agents",
    "hooks", "ide", "export", "rename", "add-dir", "output-style", "plugin", "statusline", "usage",
    "exit", "quit", "tasks", "rewind", "undo", "plan", "terminal-setup", "privacy-settings",
    "release-notes", "upgrade", "bug", "feedback", "keybindings", "sandbox", "todos",
}
_DENIED ="The user doesn't want to proceed with this tool use"
_SAID = "the user said:\n"
_CLARIFY = "The user wants to clarify these questions"
PLAN_TOOL = "ExitPlanMode"


def permission(entry):
    """The harness's permission decision logged with a tool result (Claude Code 2.1.329+), or None."""
    pd = entry.get("permissionDecision")
    if not isinstance(pd, dict) or not pd.get("decision"):
        return None
    return {"decision": pd["decision"], "source": pd.get("source"), "reason": pd.get("reasonType"),
            "rule_source": pd.get("ruleSource"), "category": pd.get("classifierCategory")}


def projects_root():
    return os.path.join(os.path.expanduser("~"), ".claude", "projects")


def project_dir(cwd, root=None):
    return os.path.join(root or projects_root(), re.sub(r"[^A-Za-z0-9]", "-", cwd))


def session_files(repo_root, extra_roots=(), root=None):
    """Session logs started in repo_root, any subfolder of it, or extra_roots (worktrees).

    Folder names are lossy encodings of the path, so candidates are matched by prefix here
    and confirmed against the recorded cwd by the caller (see peek)."""
    base = root or projects_root()
    try:
        dirs = os.listdir(base)
    except OSError:
        return []
    prefixes = [os.path.basename(project_dir(r, base)) for r in (repo_root,) + tuple(extra_roots)]
    files = []
    for d in dirs:
        if any(d == p or d.startswith(p + "-") for p in prefixes):
            files += glob.glob(os.path.join(base, d, "*.jsonl"))
    return files


def peek(path):
    """Cheap metadata for the session list: one pass, JSON-parsing only the lines that matter."""
    info = {"id": os.path.basename(path)[:-len(".jsonl")], "path": path, "cwd": None, "branch": None,
            "model": None, "start": None, "last": None, "title": None, "ai_title": None,
            "first_prompt": None, "tool_calls": {}}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"timestamp"' not in line and "title" not in line and '"summary"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            t = e.get("type")
            if t == "custom-title":
                info["title"] = e.get("customTitle") or e.get("title") or info["title"]
            elif t == "ai-title":
                info["ai_title"] = e.get("aiTitle") or info["ai_title"]
            elif t == "summary" and e.get("summary"):
                info["ai_title"] = info["ai_title"] or e["summary"]
            if t not in ("user", "assistant") or not e.get("timestamp") or e.get("isSidechain"):
                continue
            ts = parse_iso(e["timestamp"])
            info["start"] = info["start"] or ts
            info["last"] = ts
            info["cwd"] = info["cwd"] or e.get("cwd")
            if not info["branch"] and e.get("gitBranch") and e["gitBranch"] != "HEAD":
                info["branch"] = e["gitBranch"]
            if t == "assistant":
                m = (e.get("message") or {}).get("model")
                if m and m != "<synthetic>":
                    info["model"] = m
                for b in (e.get("message") or {}).get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        info["tool_calls"][b.get("id")] = (b.get("name"), b.get("input") or {})
            else:
                content = (e.get("message") or {}).get("content")
                rejected = (permission(e) or {}).get("decision") == "reject"
                for b in content if isinstance(content, list) else []:
                    if (isinstance(b, dict) and b.get("type") == "tool_result"
                            and (rejected or _blocks_text(b.get("content")).startswith(_DENIED))):
                        info["tool_calls"].pop(b.get("tool_use_id"), None)
            if t == "user" and info["first_prompt"] is None:
                ev = _user_event(e, ts)
                if ev and ev["kind"] == "user":
                    info["first_prompt"] = ev["text"]
    info["title"] = info["title"] or info["ai_title"]
    info["tool_calls"] = list(info["tool_calls"].values())
    return info


def _lines(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _blocks_text(content, kinds=("text",)):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") in kinds)
    return ""


def _user_event(entry, ts):
    """A user line -> user/interrupt event, or None for meta/system noise."""
    if entry.get("isMeta") or entry.get("isCompactSummary") or entry.get("isSidechain"):
        return None
    content = entry.get("message", {}).get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result"
                                         for b in content):
        return None
    text = _REMINDER.sub("", _blocks_text(content)).strip()
    if not text:
        return None
    if text.startswith("[Request interrupted by user"):
        return {"kind": "interrupt", "ts": ts}
    m = _COMMAND.search(text)
    if m:
        name = m.group(1)
        if not name.startswith("/"):
            name = "/" + name
        if name[1:] in BUILTIN_COMMANDS:
            return None
        a = _ARGS.search(text)
        args = a.group(1).strip() if a else ""
        return {"kind": "user", "ts": ts, "text": (name + " " + args).strip(), "command": True}
    if text.startswith(_SHELL_PREFIXES):
        return {"kind": "user_shell", "ts": ts, "text": text}
    if text.startswith(_SKIP_PREFIXES):
        return None
    return {"kind": "user", "ts": ts, "text": text, "command": False}


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def _exit_code(text, is_error):
    m = re.match(r"Exit code (\d+)", text or "")
    if m:
        return int(m.group(1))
    return 1 if is_error else 0


def _request(msg):
    u = msg.get("usage") or {}
    return {
        "model": msg.get("model"),
        "input": u.get("input_tokens") or 0,
        "output": u.get("output_tokens") or 0,
        "cache_read": u.get("cache_read_input_tokens") or 0,
        "cache_write": u.get("cache_creation_input_tokens") or 0,
        "cost": None,
    }


def _subagents(path):
    out = []
    base = os.path.splitext(path)[0]
    for f in sorted(glob.glob(os.path.join(base, "subagents", "*.jsonl"))):
        meta = {}
        try:
            with open(f[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as m:
                meta = json.load(m)
        except (OSError, ValueError):
            pass
        seen, requests, tools, times, calls = set(), [], 0, [], {}
        for e in _lines(f):
            if e.get("timestamp") and e.get("type") in ("user", "assistant"):
                times.append(parse_iso(e["timestamp"]))
            if e.get("type") == "user":
                content = (e.get("message") or {}).get("content")
                for b in content if isinstance(content, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                        call, perm = calls[b["tool_use_id"]], permission(e)
                        text = _blocks_text(b.get("content"))
                        call["permission"], call["output"] = perm, text
                        call["denied"] = text.startswith(_DENIED) or (perm or {}).get("source") == "user_reject"
                        call["blocked"] = bool(perm and perm["decision"] == "reject" and not call["denied"])
            if e.get("type") != "assistant":
                continue
            msg = e.get("message") or {}
            for b in msg.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    tools += 1
                    calls[b.get("id")] = {"name": b.get("name"), "input": b.get("input") or {},
                                          "ts": parse_iso(e["timestamp"]) if e.get("timestamp") else None,
                                          "permission": None}
            mid = msg.get("id")
            if mid and mid not in seen and msg.get("model") != "<synthetic>":
                seen.add(mid)
                r = _request(msg)
                r["ts"] = parse_iso(e["timestamp"]) if e.get("timestamp") else None
                requests.append(r)
        out.append({"name": meta.get("agentType") or "subagent", "description": meta.get("description"),
                    "tool_use_id": meta.get("toolUseId"), "model": meta.get("model"),
                    "start": min(times) if times else None, "end": max(times) if times else None,
                    "requests": requests, "tool_calls": tools, "tools": list(calls.values())})
    return out


def _link_subagents(subs, events):
    """Fill type/description/times from the main log's Agent calls when the meta file lacks them."""
    calls = {e.get("tool_id"): e for e in events if e["kind"] == "tool" and e.get("name") in ("Agent", "Task")}
    for sub in subs:
        call = calls.get(sub.pop("tool_use_id", None))
        if not call:
            continue
        inp = call.get("input") or {}
        if sub["name"] == "subagent" and inp.get("subagent_type"):
            sub["name"] = inp["subagent_type"]
        sub["description"] = sub.get("description") or inp.get("description")
        sub["start"] = sub["start"] or call["ts"]
        sub["end"] = sub["end"] or call.get("end_ts")
    subs.sort(key=lambda s: s["start"] or 0)
    return subs


def load(path, with_subagents=True):
    """Parse one Claude Code session log into a normalized Session."""
    events, pending, seen_msgs = [], {}, set()
    s = {"agent": AGENT, "agent_version": None, "session_id": os.path.basename(path)[:-len(".jsonl")],
         "source": path, "cwd": None, "branch": None, "model": None, "provider": None,
         "resumed": False, "logged_cost": None, "permission_modes": [], "context_1m": False}

    def mode(m):
        if m and m not in s["permission_modes"]:
            s["permission_modes"].append(m)

    for e in _lines(path):
        t = e.get("type")
        if t == "derived-from":
            for d in e.get("sessions") or []:
                if d.get("id") != s["session_id"] and d.get("via") != "compact":
                    s["resumed"] = True
        if t == "cost-state" and isinstance(e.get("totalCostUSD"), (int, float)):
            # Claude Code's own running cost for this session; the last entry is the latest total.
            s["logged_cost"] = {"total": e["totalCostUSD"],
                                "by_model": {m: u.get("costUSD") for m, u in (e.get("modelUsage") or {}).items()},
                                "unknown_model_cost": bool(e.get("hasUnknownModelCost"))}
        if t == "api-request":
            # The request parameters Claude Code sent; a context-1m beta means the 1M-token window was on.
            betas = (e.get("params") or {}).get("betas") or []
            if any(isinstance(b, str) and b.startswith("context-1m") for b in betas):
                s["context_1m"] = True
        if t == "permission-mode":
            mode(e.get("permissionMode"))
        if t == "attachment" and not e.get("isSidechain"):
            a = e.get("attachment") or {}
            if a.get("type") in ("file", "edited_text_file") and e.get("timestamp"):
                # A file whose content went into the context: one you @-mentioned, or one changed outside the agent.
                events.append({"kind": "attachment", "ts": parse_iso(e["timestamp"]),
                               "path": a.get("filename") or a.get("displayPath"),
                               "source": "you" if a["type"] == "file" else "harness",
                               "text": "\n".join(_strings(a.get("content") if a["type"] == "file" else a.get("snippet")))})
        if t not in ("user", "assistant", "system") or not e.get("timestamp"):
            continue
        if t == "user" and not e.get("isSidechain"):
            mode(e.get("permissionMode"))
        if e.get("isSidechain"):
            continue
        ts = parse_iso(e["timestamp"])
        s["agent_version"] = s["agent_version"] or e.get("version")
        s["cwd"] = s["cwd"] or e.get("cwd")
        if not s["branch"] and e.get("gitBranch") and e.get("gitBranch") != "HEAD":
            s["branch"] = e["gitBranch"]

        if t == "system":
            if e.get("subtype") == "compact_boundary":
                trig = (e.get("compactMetadata") or {}).get("trigger")
                events.append({"kind": "compaction", "ts": ts, "trigger": trig if trig in ("auto", "manual") else None})
            continue

        if t == "user":
            ev = _user_event(e, ts)
            if ev:
                events.append(ev)
                continue
            content = (e.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            tur = e.get("toolUseResult")
            for b in content:
                if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                    continue
                ev = pending.pop(b.get("tool_use_id"), None)
                if not ev:
                    continue
                text = _blocks_text(b.get("content"))
                ev["end_ts"] = ts
                perm = permission(e)
                denied = text.startswith(_DENIED) or (perm or {}).get("source") == "user_reject"
                reason = text.split(_SAID, 1)[1].strip() if denied and _SAID in text else None
                if ev["kind"] == "question" and ev.get("plan"):
                    # Plan approval: approving is a plain yes; a rejection carries the user's feedback.
                    q = ev["questions"][0]["question"]
                    ev["answers"] = {q: (reason or "rejected") if denied else "yes"}
                elif ev["kind"] == "question":
                    if isinstance(tur, dict) and isinstance(tur.get("answers"), dict):
                        ev["answers"] = tur["answers"]
                        notes = tur.get("annotations") or {}
                        for q, a in (notes.items() if isinstance(notes, dict) else []):
                            if isinstance(a, dict) and a.get("notes") and q in ev["answers"]:
                                ev["answers"][q] += " — " + a["notes"]
                    ev["rejected"] = denied
                    if denied and reason and not reason.startswith(_CLARIFY):
                        ev["reject_reason"] = reason
                else:
                    ev["output"] = text
                    ev["is_error"] = bool(b.get("is_error"))
                    ev["exit_code"] = _exit_code(text, ev["is_error"])
                    ev["denied"] = denied
                    ev["deny_reason"] = reason
                    ev["permission"] = perm
                    ev["blocked"] = bool(perm and perm["decision"] == "reject" and not denied)
            continue

        # assistant
        msg = e.get("message") or {}
        mid = msg.get("id")
        if mid and mid not in seen_msgs and msg.get("model") != "<synthetic>":
            seen_msgs.add(mid)
            r = _request(msg)
            r["ts"] = ts
            r["kind"] = "request"
            events.append(r)
        for b in msg.get("content") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and b.get("text", "").strip():
                events.append({"kind": "assistant", "ts": ts, "text": b["text"].strip()})
            elif b.get("type") == "tool_use":
                if b.get("name") == "AskUserQuestion":
                    qs = (b.get("input") or {}).get("questions") or []
                    ev = {"kind": "question", "ts": ts, "end_ts": None,
                          "questions": [{"question": q.get("question", ""),
                                         "options": [o.get("label", "") for o in q.get("options") or []]}
                                        for q in qs if isinstance(q, dict)],
                          "answers": {}, "rejected": False}
                elif b.get("name") == PLAN_TOOL:
                    plan = ((b.get("input") or {}).get("plan") or "").strip()
                    head = next((l.strip("# ").strip() for l in plan.splitlines() if l.strip()), "")
                    ev = {"kind": "question", "ts": ts, "end_ts": None, "plan": True,
                          "questions": [{"question": "Approve the plan%s?" % (": " + head if head else ""),
                                         "options": []}],
                          "answers": {}, "rejected": False}
                else:
                    ev = {"kind": "tool", "ts": ts, "end_ts": None, "name": b.get("name"), "tool_id": b.get("id"),
                          "input": b.get("input") or {}, "output": "", "exit_code": None,
                          "is_error": False, "denied": False, "deny_reason": None,
                          "permission": None, "blocked": False}
                pending[b.get("id")] = ev
                events.append(ev)

    models = [ev["model"] for ev in events if ev["kind"] == "request" and ev.get("model")]
    s["model"] = max(set(models), key=models.count) if models else None
    s["events"] = events
    s["subagents"] = _link_subagents(_subagents(path), events) if with_subagents else []
    first = next((ev for ev in events if ev["kind"] == "user"), None)
    s["first_prompt"] = first["text"] if first else ""
    return s
