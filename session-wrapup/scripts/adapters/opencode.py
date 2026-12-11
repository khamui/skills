"""OpenCode adapter: reads sessions only through `opencode session list/export`.

Export shape (v1 and v2): {"info": {...session}, "messages": [{"info": {...}, "parts": [...]}]}.
Timestamps are epoch milliseconds. Tool names differ by version (v1 bash/task, v2 shell/subagent).
"""
import json

from util import try_run

AGENT = "opencode"
SUBAGENT_TOOLS = ("subagent", "task")
WRAPUP_SKILL = "session-wrapup"
BUILTIN_AGENTS = {"build", "plan", "general", "explore", "compaction", "title", "summary"}
BUILTIN_TOOLS = {"read", "glob", "grep", "edit", "write", "patch", "shell", "bash", "webfetch",
                 "websearch", "codesearch", "generate_image", "question", "skill", "subagent", "task",
                 "execute", "todowrite", "todoread", "list", "lsp", "invalid", "batch",
                 "opencode_session_rename", "opencode_session_move",
                 "worktree_create", "worktree_list", "worktree_remove"}


def _json(out):
    if out is None:
        return None
    out = out.strip()
    start = min([i for i in (out.find("["), out.find("{")) if i >= 0] or [0])
    try:
        return json.loads(out[start:])
    except ValueError:
        return None


def list_sessions(cwd, n=15):
    """Raw session list entries for the project at cwd, newest first ([] if unavailable)."""
    data = _json(try_run(["opencode", "session", "list", "--format", "json", "-n", str(n)],
                         cwd=cwd, timeout=60))
    if isinstance(data, dict):
        data = data.get("sessions") or data.get("data") or []
    return [d for d in data or [] if isinstance(d, dict)]


def export(session_id, cwd=None):
    return _json(try_run(["opencode", "session", "export", session_id], cwd=cwd, timeout=120))


def version():
    out = try_run(["opencode", "--version"], timeout=30) or ""
    return out.strip().lstrip("v") or None


def _ms(v):
    return v / 1000.0 if isinstance(v, (int, float)) else None


def _tokens(t, cost):
    t = t or {}
    cache = t.get("cache") or {}
    return {"input": t.get("input") or 0, "output": (t.get("output") or 0) + (t.get("reasoning") or 0),
            "cache_read": cache.get("read") or 0, "cache_write": cache.get("write") or 0,
            "cost": cost if cost else None}


def _qtext(q):
    return q.get("question") or q.get("header") or ""


def load(data, source=None, child_loader=None):
    """Normalize one exported OpenCode session. child_loader(id) -> export dict (for subagents)."""
    info = data.get("info") or {}
    s = {"agent": AGENT, "agent_version": info.get("version"), "session_id": info.get("id"),
         "source": source or ("opencode session " + str(info.get("id"))),
         "cwd": info.get("directory"), "branch": None, "model": None, "provider": None,
         "resumed": bool(info.get("parentID")), "agents_used": [], "tools_used": []}
    events, children, models = [], [], []
    for m in data.get("messages") or []:
        mi, parts = m.get("info") or {}, m.get("parts") or []
        created = _ms((mi.get("time") or {}).get("created"))
        if mi.get("role") == "user":
            text = "\n".join(p.get("text", "") for p in parts
                             if p.get("type") == "text" and not p.get("synthetic") and not p.get("ignored"))
            if text.strip():
                events.append({"kind": "user", "ts": created, "text": text.strip(),
                               "command": text.lstrip().startswith("/")})
            if any(p.get("type") == "compaction" for p in parts):
                events.append({"kind": "compaction", "ts": created})
            continue
        if mi.get("role") != "assistant":
            continue
        if mi.get("agent") and mi["agent"] not in s["agents_used"]:
            s["agents_used"].append(mi["agent"])
        if mi.get("summary") is True or mi.get("mode") == "compaction":
            events.append({"kind": "compaction", "ts": created})
        if mi.get("modelID"):
            models.append((mi.get("providerID"), mi["modelID"]))
        steps = 0
        for p in parts:
            t = p.get("type")
            pt = _ms((p.get("time") or {}).get("start")) or created
            if t == "text" and p.get("text", "").strip() and not p.get("synthetic"):
                events.append({"kind": "assistant", "ts": pt, "text": p["text"].strip()})
            elif t == "step-finish":
                steps += 1
                r = _tokens(p.get("tokens"), p.get("cost"))
                r.update(kind="request", ts=pt, model=mi.get("modelID"))
                events.append(r)
            elif t == "tool":
                st = p.get("state") or {}
                tm = st.get("time") or {}
                start, end = _ms(tm.get("start")) or created, _ms(tm.get("end"))
                name, inp, meta = p.get("tool"), st.get("input") or {}, st.get("metadata") or {}
                if name not in s["tools_used"]:
                    s["tools_used"].append(name)
                err = st.get("error") or ""
                rejected = st.get("status") == "error" and any(
                    w in str(err).lower() for w in ("rejected", "dismissed", "denied"))
                if name == "question":
                    qs = [q for q in inp.get("questions") or [] if isinstance(q, dict)]
                    answers = {}
                    for i, a in enumerate(meta.get("answers") or []):
                        if i < len(qs):
                            answers[_qtext(qs[i])] = ", ".join(a) if isinstance(a, list) else str(a)
                    events.append({"kind": "question", "ts": start, "end_ts": end,
                                   "questions": [{"question": _qtext(q),
                                                  "options": [o.get("label", "") for o in q.get("options") or []]}
                                                 for q in qs],
                                   "answers": answers, "rejected": rejected})
                    continue
                if name == "skill" and WRAPUP_SKILL in json.dumps(inp):
                    for ev in reversed(events):
                        if ev["kind"] == "user":
                            ev["wrapup"] = True
                            break
                if name in SUBAGENT_TOOLS and meta.get("sessionId"):
                    children.append({"id": meta["sessionId"], "start": start, "end": end,
                                     "type": inp.get("agent") or inp.get("subagent_type") or inp.get("subagent"),
                                     "description": inp.get("description") or st.get("title")})
                exit_code = meta.get("exit")
                is_error = st.get("status") == "error"
                if exit_code is None and name in ("shell", "bash"):
                    exit_code = 1 if is_error else 0
                events.append({"kind": "tool", "ts": start, "end_ts": end, "name": name, "input": inp,
                               "output": st.get("output") or str(err or ""), "exit_code": exit_code,
                               "is_error": is_error, "denied": rejected,
                               "deny_reason": None})
        if not steps and mi.get("tokens"):
            r = _tokens(mi.get("tokens"), mi.get("cost"))
            r.update(kind="request", ts=created, model=mi.get("modelID"))
            events.append(r)

    events.sort(key=lambda e: e["ts"] or 0)
    if models:
        top = max(set(models), key=models.count)
        s["provider"], s["model"] = top
    s["events"] = events
    s["subagents"] = []
    for call in children:
        child = child_loader(call["id"]) if child_loader else None
        if not child:
            continue
        cs = load(child, child_loader=child_loader)
        times = [e["ts"] for e in cs["events"] if e.get("ts")] + \
                [e["end_ts"] for e in cs["events"] if e.get("end_ts")]
        s["subagents"].append({
            "name": call["type"] or (cs.get("agents_used") or ["subagent"])[0],
            "description": call["description"] or (child.get("info") or {}).get("title"),
            "start": min(times) if times else call["start"],
            "end": max(times) if times else call["end"],
            "model": cs.get("model"),
            "requests": [e for e in cs["events"] if e["kind"] == "request"]
                        + [r for sub in cs["subagents"] for r in sub["requests"]],
            "tool_calls": sum(1 for e in cs["events"] if e["kind"] in ("tool", "question")),
        })
    s["subagents"].sort(key=lambda x: x["start"] or 0)
    first = next((ev for ev in events if ev["kind"] == "user"), None)
    s["first_prompt"] = first["text"] if first else ""
    return s
