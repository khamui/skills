"""Derive the Session card, Question pairs and test results from a normalized Session."""
import re

WRAPUP_CMD = "/session-wrapup"
QUESTION_TYPES = ("scope", "requirements", "design", "context", "review", "go-ahead")
PLAIN_YES = re.compile(
    r"^(y|yes|yep|yeah|yup|ok|okay|k|sure|go|go ahead|go for it|do it|proceed|continue|"
    r"sounds good|looks good|lgtm|perfect|great|fine|alright|right|correct|exactly|agreed|"
    r"yes please|ok go|ok go ahead|yes go ahead|yes do it|yes to all|yes to both|yes to everything|"
    r"ja|jo|passt|👍|✅)$")


def cut_at_wrapup(session):
    """Drop everything from a /session-wrapup call inside the recorded Session."""
    events = session["events"]
    for i, ev in enumerate(events):
        if i and ev["kind"] == "user" and (ev.get("wrapup") or ev["text"].lstrip().startswith(WRAPUP_CMD)):
            session["events"] = events[:i]
            session["cut"] = True
            return session
    session["cut"] = False
    return session


def is_plain_yes(text):
    t = re.sub(r"[\s!.,]+", " ", text.strip().lower()).strip()
    return len(t.split()) <= 5 and bool(PLAIN_YES.match(t))


# ---------- timing ----------

def timing(events):
    """Total duration, waiting time, working time (seconds)."""
    times = [ev["ts"] for ev in events] + [ev["end_ts"] for ev in events if ev.get("end_ts")]
    if not times:
        return {"start": None, "end": None, "total": 0, "waiting": 0, "working": 0}
    start, end = min(times), max(times)
    waiting, last = 0.0, None
    seen_user = False
    for ev in events:
        if ev["kind"] in ("attachment", "user_shell"):  # arrive with your turn; not agent activity
            continue
        if ev["kind"] == "user":
            if seen_user and last is not None and ev["ts"] > last:
                waiting += ev["ts"] - last
            seen_user = True
        if ev["kind"] == "question" and ev.get("end_ts"):
            waiting += max(0.0, ev["end_ts"] - ev["ts"])
        last = max(last or 0, ev.get("end_ts") or ev["ts"])
    total = end - start
    waiting = min(waiting, total)
    return {"start": start, "end": end, "total": total, "waiting": waiting, "working": total - waiting}


# ---------- counts ----------

def counts(session):
    ev = session["events"]
    subs = session.get("subagents") or []
    return {
        "turns": sum(1 for e in ev if e["kind"] == "user"),
        "tool_calls": sum(1 for e in ev if e["kind"] in ("tool", "question")),
        "subagents": len(subs),
        "subagent_tool_calls": sum(s.get("tool_calls", 0) for s in subs),
        "compactions": sum(1 for e in ev if e["kind"] == "compaction"),
        "interrupts": sum(1 for e in ev if e["kind"] == "interrupt"),
    }


def tokens(session):
    main = [e for e in session["events"] if e["kind"] == "request"]
    sub = [r for s in session.get("subagents") or [] for r in s.get("requests", [])]
    allr = main + sub
    peak = max((r["input"] + r["cache_read"] + r["cache_write"] for r in main), default=0)
    return {
        "requests": len(main), "subagent_requests": len(sub),
        "input": sum(r["input"] + r["cache_write"] for r in allr),
        "input_uncached": sum(r["input"] for r in allr),
        "cache_write": sum(r["cache_write"] for r in allr),
        "cache_read": sum(r["cache_read"] for r in allr),
        "output": sum(r["output"] for r in allr),
        "peak_context": peak,
    }


# ---------- questions ----------

def _last_question(text):
    """The trailing question of an agent message, or None if it doesn't end with one."""
    t = re.sub(r"[\s*_`)\]]+$", "", text.strip())
    if not t.endswith("?"):
        return None
    paras = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    q = paras[-1] if paras else t
    return _clip(q, 400)


def _clip(text, n):
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def questions(events):
    """Return (pairs, stats). Pairs are Agent questions and Interjections; Plain yes answers are
    flagged `plain_yes` (labelled for their type, never shown). A Plain yes without a question is no pair."""
    pairs, stats = [], {"agent_questions": 0, "plain_yes": 0, "interjections": 0}
    last_agent_text, first_user_seen, pending_reply = None, False, None

    def add(kind, ts, agent, user, plain):
        # Shown pairs are q1, q2, …; plain yes pairs y1, y2, … so q ids stay stable across versions.
        n = sum(1 for x in pairs if x["plain_yes"] == plain) + 1
        p = {"id": ("y%d" if plain else "q%d") % n, "kind": kind, "ts": ts,
             "agent": agent, "user": user, "agent_reply": None, "plain_yes": plain,
             "source": "model" if kind == "agent_question" else "you"}
        pairs.append(p)
        if plain:
            stats["plain_yes"] += 1
            return None
        return p

    for ev in events:
        k = ev["kind"]
        if k == "assistant":
            if pending_reply is not None and pending_reply["agent_reply"] is None:
                pending_reply["agent_reply"] = _clip(ev["text"], 400)
            last_agent_text = ev["text"]
        elif k == "question":
            if ev.get("rejected"):
                if ev.get("reject_reason"):
                    stats["interjections"] += 1
                    pending_reply = add("interjection", ev["end_ts"] or ev["ts"], None,
                                        _clip(ev["reject_reason"], 600), False)
                continue
            for q in ev.get("questions", []):
                ans = (ev.get("answers") or {}).get(q["question"])
                if ans is None:
                    continue
                stats["agent_questions"] += 1
                add("agent_question", ev["ts"], _clip(q["question"], 400), _clip(ans, 600),
                    is_plain_yes(ans))
            last_agent_text, pending_reply = None, None
        elif k == "tool" and ev.get("denied") and ev.get("deny_reason"):
            stats["interjections"] += 1
            pending_reply = add("interjection", ev.get("end_ts") or ev["ts"], None,
                                _clip(ev["deny_reason"], 600), False)
            last_agent_text = None
        elif k == "user":
            if not first_user_seen:
                first_user_seen = True
                last_agent_text = None
                continue
            q = _last_question(last_agent_text) if last_agent_text else None
            if q:
                stats["agent_questions"] += 1
                add("agent_question", ev["ts"], q, _clip(ev["text"], 600), is_plain_yes(ev["text"]))
                pending_reply = None
            elif is_plain_yes(ev["text"]):
                stats["plain_yes"] += 1
                pending_reply = None
            else:
                stats["interjections"] += 1
                pending_reply = add("interjection", ev["ts"], None, _clip(ev["text"], 600), False)
            last_agent_text = None
    stats["shown"] = sum(1 for p in pairs if not p["plain_yes"])
    return pairs, stats


# ---------- tests ----------

# A test run = a command segment that starts a test runner (after optional env vars, `time`, `timeout N`).
_SEGMENTS = re.compile(r"&&|\|\||[;|\n]")
_PREFIX = re.compile(r"^(?:\w+=\S*\s+|time\s+|timeout\s+\S+\s+|exec\s+)*")
TEST_START = re.compile(
    r"^(?:(?:npx|bunx|pnpm\s+(?:exec|dlx)|yarn|uvx|poetry\s+run|uv\s+run)\s+)?"
    r"(?:playwright\s+test|vitest|jest|karma\s+start|cypress\s+run|pytest|python3?\s+-m\s+pytest|"
    r"ng\s+(?:test|e2e)|go\s+test|cargo\s+test|mvn\s+\S*\s*test|\./gradlew\s+test|gradle\s+test|"
    r"dotnet\s+test|mix\s+test|rspec|phpunit|vendor/bin/phpunit|make\s+(?:test|check)|"
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|e2e)[\w:-]*)\b")


def _runner(cmd, out):
    o, c = out or "", cmd.lower()
    if re.search(r"playwright", c) or re.search(r"Running \d+ tests? using \d+ workers?", o):
        return "Playwright"
    if "cypress" in c:
        return "Cypress"
    if re.search(r"\bTest Files\b", o) or "vitest" in c:
        return "Vitest"
    if re.search(r"^Tests:\s", o, re.M) or "jest" in c:
        return "Jest"
    if re.search(r"Executed \d+ of \d+", o) or "karma" in c or re.search(r"\bng test\b", c):
        return "Karma"
    if "pytest" in c or re.search(r"=+ .*\b(passed|failed)\b.* in [\d.]+s", o):
        return "pytest"
    if re.search(r"\bgo test\b", c):
        return "go test"
    if re.search(r"\bcargo test\b", c):
        return "cargo test"
    return None


def _num(pat, text):
    m = re.findall(pat, text)
    return int(m[-1]) if m else 0


def _parse(runner, out):
    """(passed, total) or None."""
    o = re.sub(r"\x1b\[[0-9;]*m", "", out or "")
    if runner == "Playwright":
        p, f, fl = _num(r"(\d+) passed", o), _num(r"(\d+) failed", o), _num(r"(\d+) flaky", o)
        return (p, p + f + fl) if p + f + fl else None
    if runner == "Vitest":
        m = re.findall(r"Tests\s+(.*?)\((\d+)\)", o)
        if m:
            return _num(r"(\d+) passed", m[-1][0]), int(m[-1][1])
    if runner == "Jest":
        m = re.findall(r"^Tests:\s+(.*)$", o, re.M)
        if m:
            return _num(r"(\d+) passed", m[-1]), _num(r"(\d+) total", m[-1])
    if runner == "Karma":
        m = re.findall(r"Executed (\d+) of (\d+)(.*)", o)
        if m:
            done, total, rest = int(m[-1][0]), int(m[-1][1]), m[-1][2]
            failed = _num(r"(\d+) FAILED", rest)
            return done - failed, total
    if runner == "pytest":
        m = re.findall(r"=+ (.*?\b(?:passed|failed|error)\b.*?) in [\d.]+s", o)
        if m:
            p, f, e = _num(r"(\d+) passed", m[-1]), _num(r"(\d+) failed", m[-1]), _num(r"(\d+) errors?", m[-1])
            return p, p + f + e
    if runner == "go test":
        p, f = len(re.findall(r"^--- PASS", o, re.M)), len(re.findall(r"^--- FAIL", o, re.M))
        return (p, p + f) if p + f else None
    if runner == "cargo test":
        m = re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed", o)
        if m:
            p = sum(int(a) for a, _ in m)
            return p, p + sum(int(b) for _, b in m)
    return None


def is_test_command(cmd):
    """A shell command that starts a test runner in one of its segments, judged from the command alone."""
    if not isinstance(cmd, str):
        return False
    for seg in _SEGMENTS.split(cmd):
        seg = _PREFIX.sub("", seg.strip())
        if TEST_START.match(seg):
            return True
    return False


def edits_and_tests(events):
    """(edited file paths, number of test commands) from tool events."""
    import category
    edits, tests = [], 0
    for ev in events:
        if ev["kind"] != "tool" or ev.get("denied") or ev.get("blocked"):
            continue
        edits += category.edited_paths(ev.get("name"), ev.get("input"))
        if is_test_command((ev.get("input") or {}).get("command")):
            tests += 1
    return edits, tests


def test_runs(events):
    """Last run per suite: {"unit": {...}, "e2e": {...}}."""
    suites = {}
    for ev in events:
        if ev["kind"] != "tool" or ev.get("denied") or ev.get("blocked"):
            continue
        cmd = (ev.get("input") or {}).get("command")
        if not is_test_command(cmd):
            continue
        runner = _runner(cmd, ev.get("output"))
        result = _parse(runner, ev.get("output")) if runner else None
        suite = "e2e" if runner in ("Playwright", "Cypress") or "e2e" in cmd.lower() else "unit"
        suites[suite] = {"runner": runner, "command": cmd[:200], "exit_code": ev.get("exit_code"),
                         "passed": result[0] if result else None,
                         "total": result[1] if result else None, "ts": ev["ts"]}
    return suites


# ---------- permissions ----------

TOOL_CATEGORIES = (
    ("edits", "File edits", {"Edit", "MultiEdit", "Write", "NotebookEdit", "edit", "multiedit", "write", "patch"}),
    ("shell", "Shell", {"Bash", "bash", "shell"}),
    ("read", "Read & search", {"Read", "Grep", "Glob", "LS", "read", "grep", "glob", "list", "ls"}),
    ("web", "Web", {"WebFetch", "WebSearch", "webfetch", "websearch"}),
    ("mcp", "MCP & connectors", set()),
    ("delegate", "Subagents & skills", {"Agent", "Task", "Skill", "task", "subagent", "skill"}),
    ("other", "Other", set()),
)


def tool_category(name):
    name = name or ""
    if name.startswith("mcp__"):
        return "mcp"
    for key, _, names in TOOL_CATEGORIES:
        if name in names:
            return key
    return "other"


def _call_label(name, inp):
    inp = inp or {}
    for k in ("command", "file_path", "filePath", "notebook_path", "path", "url", "query", "pattern",
              "skill", "description"):
        if isinstance(inp.get(k), str) and inp[k].strip():
            return _clip("%s: %s" % (name, inp[k]), 160)
    return name or "?"


def _decision(perm, denied):
    """auto | approved | denied | blocked | None (not recorded), from the logged decision only."""
    if perm:
        user = (perm.get("source") or "").startswith("user")
        if perm.get("decision") == "accept":
            return "approved" if user else "auto"
        if perm.get("decision") == "reject":
            return "denied" if user else "blocked"
    return "denied" if denied else None


def _note(text, n=240):
    """The first paragraph of an agent message, markdown marks dropped."""
    para = re.split(r"\n\s*\n", (text or "").strip())[0]
    return _clip(re.sub(r"[*`#]+", "", para), n)


def timeline(session, rule_of=None):
    """The main Session as turns: each user message with what followed it until the next one.

    Items: note (agent text), tool (call + gate: auto / approved / denied / blocked / None = not recorded,
    and why; with rule_of, also the rule that governs the call), question (a question dialog or plan approval),
    compaction, user_shell (your ! command)."""
    turns = []
    for ev in session["events"]:
        k = ev["kind"]
        if k == "user":
            turns.append({"ts": ev["ts"], "user": _clip(ev.get("text"), 400), "items": []})
            continue
        if not turns:
            continue
        items = turns[-1]["items"]
        if k == "assistant":
            items.append({"kind": "note", "ts": ev["ts"], "text": _note(ev.get("text"))})
        elif k == "tool":
            perm = ev.get("permission") or {}
            gate = _decision(perm, ev.get("denied"))
            if ev.get("blocked") and gate is None:
                gate = "blocked"
            items.append({"kind": "tool", "ts": ev["ts"], "name": ev.get("name"),
                          "category": tool_category(ev.get("name")), "call": _call_label(ev.get("name"), ev.get("input")),
                          "gate": gate, "why": perm.get("reason") if gate == "auto" else
                          (perm.get("rule_source") or perm.get("category") or perm.get("reason"))})
            rule = rule_of(ev) if rule_of else None
            if rule and rule.split(" · ")[0] in ("deny", "ask", "allow"):
                items[-1]["rule"] = rule
        elif k == "question":
            qs = [q["question"] for q in ev.get("questions") or []] or ["plan approval" if ev.get("plan") else "question"]
            items.append({"kind": "question", "ts": ev["ts"], "text": _clip(" / ".join(qs), 300)})
        elif k == "compaction":
            items.append({"kind": "compaction", "ts": ev["ts"]})
        elif k == "user_shell":
            items.append({"kind": "user_shell", "ts": ev["ts"], "text": _clip(ev.get("text"), 160)})
    return turns


def permissions(session):
    """Tool calls of the Session and its subagents per tool category, split by who allowed them.

    Question dialogs are not tool calls here: they are Agent questions."""
    calls = [(e["name"], e.get("input"), e["ts"], e.get("permission"), e.get("denied"), None)
             for e in session["events"] if e["kind"] == "tool"]
    for sub in session.get("subagents") or []:
        calls += [(c["name"], c.get("input"), c.get("ts"), c.get("permission"), c.get("denied"), sub.get("name"))
                  for c in sub.get("tools") or []]
    rows = {key: {"key": key, "label": label, "calls": 0, "auto": 0, "approved": 0, "denied": 0, "blocked": 0,
                  "not_recorded": 0, "auto_by": {}, "details": []} for key, label, _ in TOOL_CATEGORIES}
    for name, inp, ts, perm, denied, sub in calls:
        row = rows[tool_category(name)]
        row["calls"] += 1
        d = _decision(perm, denied)
        if d is None:
            row["not_recorded"] += 1
            continue
        row[d] += 1
        if d == "auto":
            why = (perm.get("reason") or perm.get("source") or "other")
            if why == "rule" and perm.get("rule_source"):
                why = "rule (%s)" % perm["rule_source"]
            row["auto_by"][why] = row["auto_by"].get(why, 0) + 1
        else:
            row["details"].append({"ts": ts, "decision": d, "call": _call_label(name, inp), "subagent": sub,
                                   "why": (perm or {}).get("category") or (perm or {}).get("rule_source")
                                   or (perm or {}).get("reason")})
    out = [r for r in rows.values() if r["calls"]]
    total = lambda k: sum(r[k] for r in out)
    return {"modes": session.get("permission_modes") or [], "rows": out,
            "asked": total("approved") + total("denied"), "blocked": total("blocked"),
            "recorded": total("calls") - total("not_recorded"), "calls": total("calls")}
