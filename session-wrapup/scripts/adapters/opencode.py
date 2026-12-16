"""OpenCode adapter: reads sessions only through `opencode session list/export`.

Two export shapes exist:
  v1: {"info": {...}, "messages": [{"info": {"role", "modelID", "tokens", ...}, "parts": [...]}]}
      tools "bash"/"task", per-request tokens in "step-finish" parts, tool state.output/time.start
  v2: {"info": {...}, "messages": [{"type": "user"|"assistant"|"compaction"|..., "content": [...]}]}
      assistant: agent, model{id, providerID}, cost, tokens; tool parts {name, state{status, input,
      content[], metadata, error}, time{created, ran, completed}}; tools "shell"/"subagent"
Timestamps are epoch milliseconds in both.
"""
import json
import re
import subprocess

AGENT = "opencode"
SUBAGENT_TOOLS = ("subagent", "task")
WRAPUP_SKILL = "session-wrapup"
BUILTIN_AGENTS = {"build", "plan", "general", "explore", "compaction", "title", "summary"}
BUILTIN_TOOLS = {"read", "glob", "grep", "edit", "write", "patch", "shell", "bash", "webfetch",
                 "websearch", "codesearch", "generate_image", "question", "skill", "subagent", "task",
                 "execute", "todowrite", "todoread", "list", "lsp", "invalid", "batch",
                 "opencode_session_rename", "opencode_session_move",
                 "worktree_create", "worktree_list", "worktree_remove"}


class OpenCodeError(Exception):
    pass


def _cli(args, cwd=None, timeout=120):
    """Run the opencode CLI; return stdout, raise OpenCodeError with a readable reason."""
    try:
        p = subprocess.run(["opencode"] + args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, universal_newlines=True, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise OpenCodeError("opencode not on PATH")
    except subprocess.TimeoutExpired:
        raise OpenCodeError("`opencode %s` timed out after %ds" % (" ".join(args), timeout))
    if p.returncode != 0:
        msg = (p.stderr.strip() or p.stdout.strip()).splitlines()
        raise OpenCodeError("`opencode %s` failed: %s" % (" ".join(args), msg[-1] if msg else "exit %d" % p.returncode))
    return p.stdout


def _json(out):
    out = (out or "").strip()
    starts = [i for i in (out.find("["), out.find("{")) if i >= 0]
    if not starts:
        return None
    try:
        return json.loads(out[min(starts):])
    except ValueError:
        return None


def _ms(v):
    return v / 1000.0 if isinstance(v, (int, float)) else None


def list_sessions(cwd, n=100):
    """Session list metadata for the project at cwd (no export). Raises OpenCodeError."""
    data = _json(_cli(["session", "list", "--format", "json", "-n", str(n)], cwd=cwd, timeout=60))
    if isinstance(data, dict):
        data = data.get("data") or data.get("sessions") or []
    if not isinstance(data, list):
        raise OpenCodeError("`opencode session list` returned no JSON list")
    out = []
    for d in data:
        if not isinstance(d, dict) or d.get("parentID"):
            continue
        t = d.get("time") or {}
        out.append({"id": d.get("id"), "title": d.get("title"),
                    "start": _ms(d.get("created") or t.get("created")),
                    "last": _ms(d.get("updated") or t.get("updated")),
                    "directory": d.get("directory") or (d.get("location") or {}).get("directory")})
    return [s for s in out if s["id"]]


def export(session_id, cwd=None, timeout=120):
    data = _json(_cli(["session", "export", session_id], cwd=cwd, timeout=timeout))
    if not isinstance(data, dict) or "messages" not in data:
        raise OpenCodeError("`opencode session export %s` returned no session JSON" % session_id)
    return data


def version():
    try:
        return _cli(["--version"], timeout=30).strip().lstrip("v") or None
    except OpenCodeError:
        return None


def _tokens(t, cost):
    t = t or {}
    cache = t.get("cache") or {}
    return {"input": t.get("input") or 0, "output": (t.get("output") or 0) + (t.get("reasoning") or 0),
            "cache_read": cache.get("read") or 0, "cache_write": cache.get("write") or 0,
            "cost": cost if cost else None}


def _trigger(x):
    """OpenCode marks a compaction it started on its own with `auto`; one you asked for has auto false."""
    a = x.get("auto")
    return None if not isinstance(a, bool) else ("auto" if a else "manual")


def _qtext(q):
    return q.get("question") or q.get("header") or ""


def _text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def _as_obj(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return v if isinstance(v, dict) else {}


_ANSWER = re.compile(r'"([^"]+)"="([^"]*)"')


class _Builder:
    """Accumulates normalized events from either export shape."""

    def __init__(self, s):
        self.s, self.events, self.children, self.models = s, [], [], []

    def user(self, ts, text):
        if text.strip():
            self.events.append({"kind": "user", "ts": ts, "text": text.strip(),
                                "command": text.lstrip().startswith("/")})

    def mark_wrapup(self):
        for ev in reversed(self.events):
            if ev["kind"] == "user":
                ev["wrapup"] = True
                return

    def agent(self, name):
        if name and name not in self.s["agents_used"]:
            self.s["agents_used"].append(name)

    def tool(self, name, status, inp, output, meta, error, start, end):
        inp, meta = _as_obj(inp), meta if isinstance(meta, dict) else {}
        if name not in self.s["tools_used"]:
            self.s["tools_used"].append(name)
        err = json.dumps(error) if isinstance(error, (dict, list)) else str(error or "")
        rejected = status == "error" and any(w in err.lower() for w in ("rejected", "dismissed", "denied", "cancel"))
        if name == "question":
            qs = [q for q in inp.get("questions") or [] if isinstance(q, dict)]
            answers = {}
            for i, a in enumerate(meta.get("answers") or []):
                if i < len(qs):
                    answers[_qtext(qs[i])] = ", ".join(a) if isinstance(a, list) else str(a)
            if not answers:  # fall back to the tool's text result: "question"="answer"
                for q, a in _ANSWER.findall(output or ""):
                    answers[q] = a
            self.events.append({"kind": "question", "ts": start, "end_ts": end,
                                "questions": [{"question": _qtext(q),
                                               "options": [o.get("label", "") for o in q.get("options") or []
                                                           if isinstance(o, dict)]} for q in qs],
                                "answers": answers, "rejected": rejected})
            return
        if name == "skill" and WRAPUP_SKILL in json.dumps(inp):
            self.mark_wrapup()
        if name in SUBAGENT_TOOLS:
            cid = meta.get("sessionId") or meta.get("sessionID") or meta.get("session_id")
            if cid:
                self.children.append({"id": cid, "start": start, "end": end,
                                      "type": inp.get("agent") or inp.get("subagent_type") or inp.get("subagent"),
                                      "description": inp.get("description")})
        exit_code = meta.get("exit", meta.get("exitCode", meta.get("exit_code")))
        is_error = status == "error"
        if exit_code is None and name in ("shell", "bash"):
            exit_code = 1 if is_error else 0
        self.events.append({"kind": "tool", "ts": start, "end_ts": end, "name": name, "input": inp,
                            "output": output or err, "exit_code": exit_code, "is_error": is_error,
                            "denied": rejected, "deny_reason": None, "permission": None, "blocked": False})

    def request(self, ts, tokens, cost, model):
        r = _tokens(tokens, cost)
        r.update(kind="request", ts=ts, model=model)
        self.events.append(r)


def _load_v1(b, messages):
    for m in messages:
        mi, parts = m.get("info") or {}, m.get("parts") or []
        created = _ms((mi.get("time") or {}).get("created"))
        if mi.get("role") == "user":
            b.user(created, "\n".join(p.get("text", "") for p in parts if p.get("type") == "text"
                                      and not p.get("synthetic") and not p.get("ignored")))
            for p in parts:
                if p.get("type") == "file":  # an attached file: its text went into the context
                    src = p.get("source") or {}
                    b.events.append({"kind": "attachment", "ts": created, "source": "you",
                                     "path": src.get("path") or p.get("filename") or p.get("url"),
                                     "text": ((src.get("text") or {}).get("value") or "")
                                     if isinstance(src.get("text"), dict) else ""})
            comp = next((p for p in parts if p.get("type") == "compaction"), None)
            if comp is not None:
                b.events.append({"kind": "compaction", "ts": created, "trigger": _trigger(comp)})
            continue
        if mi.get("role") != "assistant":
            continue
        b.agent(mi.get("agent"))
        if mi.get("summary") is True or mi.get("mode") == "compaction":
            b.events.append({"kind": "compaction", "ts": created, "trigger": None})
        if mi.get("modelID"):
            b.models.append((mi.get("providerID"), mi["modelID"]))
        steps = 0
        for p in parts:
            t = p.get("type")
            pt = _ms((p.get("time") or {}).get("start")) or created
            if t == "text" and p.get("text", "").strip() and not p.get("synthetic"):
                b.events.append({"kind": "assistant", "ts": pt, "text": p["text"].strip()})
            elif t == "step-finish":
                steps += 1
                b.request(pt, p.get("tokens"), p.get("cost"), mi.get("modelID"))
            elif t == "tool":
                st = p.get("state") or {}
                tm = st.get("time") or {}
                b.tool(p.get("tool"), st.get("status"), st.get("input"), st.get("output"), st.get("metadata"),
                       st.get("error"), _ms(tm.get("start")) or created, _ms(tm.get("end")))
        if not steps and mi.get("tokens"):
            b.request(created, mi.get("tokens"), mi.get("cost"), mi.get("modelID"))


def _load_v2(b, messages):
    for m in messages:
        t = m.get("type")
        tm = m.get("time") or {}
        created = _ms(tm.get("created"))
        if t == "user":
            b.user(created, m.get("text") if isinstance(m.get("text"), str) else _text_of(m.get("content")))
            if WRAPUP_SKILL in json.dumps(m.get("skills") or []):
                b.mark_wrapup()
        elif t == "skill":
            if WRAPUP_SKILL in json.dumps(m):
                b.mark_wrapup()
        elif t == "compaction":
            b.events.append({"kind": "compaction", "ts": created, "trigger": _trigger(m)})
        elif t == "agent-switched":
            b.agent(m.get("agent"))
        elif t == "assistant":
            b.agent(m.get("agent"))
            model = m.get("model") or {}
            if isinstance(model, dict) and model.get("id"):
                b.models.append((model.get("providerID"), model["id"]))
            mid = model.get("id") if isinstance(model, dict) else None
            for p in m.get("content") or []:
                if not isinstance(p, dict):
                    continue
                pt = p.get("time") or {}
                if p.get("type") == "text" and (p.get("text") or "").strip():
                    b.events.append({"kind": "assistant", "ts": _ms(pt.get("created")) or created,
                                     "text": p["text"].strip()})
                elif p.get("type") == "tool":
                    st = p.get("state") or {}
                    b.tool(p.get("name"), st.get("status"), st.get("input"), _text_of(st.get("content")),
                           st.get("metadata"), st.get("error"),
                           _ms(pt.get("ran")) or _ms(pt.get("created")) or created, _ms(pt.get("completed")))
            if m.get("tokens") or m.get("cost"):
                b.request(_ms(tm.get("completed")) or created, m.get("tokens"), m.get("cost"), mid)


def load(data, source=None, child_loader=None):
    """Normalize one exported OpenCode session. child_loader(id) -> export dict (for subagents)."""
    info = data.get("info") or {}
    location = info.get("location") or {}
    s = {"agent": AGENT, "agent_version": info.get("version"), "session_id": info.get("id"),
         "source": source or ("opencode session " + str(info.get("id"))),
         "cwd": info.get("directory") or location.get("directory"), "branch": None, "model": None,
         "provider": None, "title": info.get("title"),
         "resumed": bool(info.get("parentID") or info.get("fork")), "agents_used": [], "tools_used": []}
    messages = [m for m in data.get("messages") or [] if isinstance(m, dict)]
    b = _Builder(s)
    if any("info" in m and "parts" in m for m in messages):
        _load_v1(b, messages)
    else:
        _load_v2(b, messages)
    events = b.events
    events.sort(key=lambda e: e["ts"] or 0)
    if b.models:
        s["provider"], s["model"] = max(set(b.models), key=b.models.count)
    s["events"] = events
    s["subagents"] = []
    s["permission_modes"] = []  # not read from the export; unknown whether OpenCode records them
    s["recorded_permission"] = info.get("permission") or info.get("permissions")
    for call in b.children:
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
            "tools": [{"name": e["name"], "input": e["input"], "ts": e["ts"], "permission": None,
                       "denied": e["denied"], "output": e["output"]} for e in cs["events"] if e["kind"] == "tool"],
        })
    s["subagents"].sort(key=lambda x: x["start"] or 0)
    first = next((ev for ev in events if ev["kind"] == "user"), None)
    s["first_prompt"] = first["text"] if first else ""
    return s
