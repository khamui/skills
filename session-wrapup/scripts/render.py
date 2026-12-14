"""Render <name>.json + <name>.pairs.json + <name>.labels.json -> <name>.html."""
import os
import re
from html import escape
from string import Template

import category
import labels as labelling
from analyze import QUESTION_TYPES
from util import fmt_duration, fmt_tokens, local_time, read_json, write_json

TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "template.html")
OPEN_DIFFS = 2


def e(x):
    return escape("" if x is None else str(x))


def mono(x, cls=""):
    return '<span class="mono %s">%s</span>' % (cls, x)


def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


# ---------- header ----------

def _stack_line(p):
    parts = []
    if p.get("languages"):
        parts.append(" · ".join("%s %d%%" % (l["name"], l["share"]) for l in p["languages"]))
    for f in p.get("frameworks") or []:
        parts.append(f["name"] + (" " + f["version"] if f.get("version") else ""))
    for r in p.get("runtimes") or []:
        parts.append(r["name"] + (" " + r["version"] if r.get("version") else ""))
    return " · ".join(parts) or "unknown"


def _tests_line(p):
    u, x = p["unit_tests"], p["e2e_tests"]
    runners = "/".join(u.get("runners") or [])
    if u["files"]:
        s = "%s%s (%s)" % (runners + " " if runners else "", _plural(u["files"], "test file"),
                           _plural(u["cases"], "case"))
    else:
        s = "no unit tests"
    if x["files"] or x["configured"]:
        s += ", E2E: %s%s" % (x["tool"] + " " if x.get("tool") else "",
                              "%s (%s)" % (_plural(x["files"], "file"), _plural(x["cases"], "case")))
    else:
        s += ", no E2E"
    return s


KIND_LABEL = {"implement": "Implement", "spec": "Spec / docs", "idea": "Idea", "investigate": "Investigate",
              "question": "Question", None: "No changes"}


def kind_badge(r, labels=None):
    k = category.with_label(r.get("kind"), labels)
    if not k:
        return ""
    how = {"branch": " · branch", "label": " · labelled"}.get(k["source"], "")
    return ('<span class="kind %s" title="%s">%s</span>'
            % (k["kind"] or "none", e(category.explain(k)), KIND_LABEL.get(k["kind"], k["kind"]) + how))


def session_title(r):
    """What the Session was about: the Ticket, else the Session title (yours, else the agent's), else the first prompt."""
    s, tk = r["session"], r.get("ticket")
    if tk:
        return "#%d · %s" % (tk["number"], tk["title"])
    text = re.sub(r"\s+", " ", s.get("title") or s.get("first_prompt") or "").strip()
    if len(text) > 90:
        text = text[:89].rstrip() + "…"
    return text or s.get("branch") or s["id"]


def clock(r, ts):
    """HH:MM, or MM-DD HH:MM when the Session spans more than one calendar day."""
    if not ts:
        return ""
    return local_time(ts, "%m-%d %H:%M" if _multi_day(r) else "%H:%M")


def _multi_day(r):
    t = r["session_card"]["timing"]
    return bool(t["start"]) and local_time(t["start"], "%Y%m%d") != local_time(t["end"], "%Y%m%d")


def _modes(perm):
    return " → ".join(perm.get("modes") or []) or "not recorded"


# ---------- actors ----------
# Model: the LLM deciding and calling tools. Harness: the agent's gate (mode + your rules) that lets each
# call through, asks you, or blocks it. You.

def actor(who):
    return '<span class="actor %s">%s</span>' % (who, who)


def dot(source):
    return '<span class="dot %s"></span>' % source


# plain words for Question types
YOU_DID = {"scope": "changed the scope", "requirements": "clarified what it should do",
           "design": "said how to build it", "context": "gave missing facts", "review": "asked to check a result",
           "go-ahead": "gave the go-ahead"}
MODEL_ASKED = {"scope": "about scope", "requirements": "about requirements", "design": "about how to build it",
               "context": "for facts it lacked", "review": "for a review", "go-ahead": "for the go-ahead"}
AUTO_WHY = {"classifier": "safety classifier", "mode": "permission mode", "rule": "allow rule",
            "subcommandResults": "per-command checks", None: "reason not recorded"}


# ---------- header ----------

def header(r, labels=None):
    s, g, t, tk, m = r["session"], r["git"], r["session_card"]["timing"], r["ticket"], r["model_card"]
    when = ""
    if t["start"]:
        when = "%s %s – %s" % (local_time(t["start"], "%Y-%m-%d"), local_time(t["start"]),
                               local_time(t["end"], "%m-%d %H:%M" if _multi_day(r) else "%H:%M"))
    if m.get("cost") is None:
        cost = "cost —"
    elif m.get("cost_source") == "api-price":
        cost = "≈ $%.2f models.dev price" % m["cost"]
    else:
        cost = "$%.2f" % m["cost"]
    branches = " → ".join(g.get("branches") or [s["branch"] or ""])
    facts = "".join("<span>%s</span>" % x for x in (
        e(when), "%s total · <b>%s working</b>" % (fmt_duration(t["total"]), fmt_duration(t["working"])), e(cost),
        mono(e(branches)), mono(e("%s..%s" % (g["base"][:7], g["head"][:7])), "faint")) if x)
    flags = []
    if s.get("resumed"):
        flags.append("resumed session")
    if g.get("uncommitted_files"):
        flags.append("%s uncommitted, not included" % _plural(g["uncommitted_files"], "file"))
    if g.get("commits_outside_session"):
        flags.append("%s outside session" % _plural(len(g["commits_outside_session"]), "commit"))
    ticket_html = ""
    if tk:
        fetched = local_time(tk["fetched"]) if tk.get("fetched") else "?"
        link = '<a href="%s">#%d</a>' % (e(tk["url"]), tk["number"]) if tk.get("url") else "#%d" % tk["number"]
        ticket_html = ('<details class="tk"><summary>%s %s <span class="mono faint">· %s · fetched %s</span></summary>'
                       '<div class="ticket">%s</div></details>'
                       % (mono(link), e(tk["title"]), e(tk["source"]), fetched, e(tk["body"].strip() or "(no description)")))
    return ('<header><div class="row"><h1>%s</h1>%s%s</div><div class="facts">%s</div>'
            '<div class="prompt">%s</div>%s%s</header>'
            % (e(session_title(r)), kind_badge(r, labels), "".join('<span class="flag">%s</span>' % e(f) for f in flags),
               facts, e(s["first_prompt"]), ticket_html, legend(r)))


def legend(r):
    """One line naming the three actors."""
    pol, perm = r.get("policy") or {}, r.get("permissions") or {}
    rules = pol.get("rules") or []
    n = lambda k: sum(1 for x in rules if x["effect"] == k)
    version = r["agent_card"].get("version") or ""
    return ('<div class="legend">%s <span class="mono">%s</span> <span class="muted">decides and calls tools</span>'
            '<span class="sep">·</span>%s <span class="mono">%s %s</span> <span class="muted">lets each call through, '
            'asks you, or blocks it · mode %s · your rules: %d deny · %d ask · %d allow</span>'
            '<span class="sep">·</span>%s <span class="muted">prompts, answers, approves or denies</span></div>'
            % (actor("model"), e(r["model_card"].get("id") or "unknown"), actor("harness"),
               e(r["agent_card"]["name"]), e(version), e(_modes(perm)), n("deny"), n("ask"), n("allow"), actor("you")))


# ---------- timeline facts ----------

def _tools(r):
    return [it for t in r.get("timeline") or [] for it in t["items"] if it["kind"] == "tool"]


def _pairs_by_ts(pairs):
    return {p["ts"]: p for p in pairs}


def _ptype(p, by_id):
    t = (by_id.get(p["id"]) or {}).get("type")
    return t if t in QUESTION_TYPES else None


def _asked_first(r, pairs, ts):
    """The answered Agent question that started the turn this call ran in, if any (adjacency, no reading)."""
    turn = None
    for t in r.get("timeline") or []:
        if t["ts"] <= ts:
            turn = t
    if not turn:
        return None
    p = _pairs_by_ts(pairs).get(turn["ts"])
    return p if p and p["kind"] == "agent_question" else None


RULE_SOURCES = {"userSettings": "~/.claude/settings.json", "projectSettings": ".claude/settings.json",
                "localSettings": ".claude/settings.local.json", "policySettings": "managed settings",
                "cliArg": "a command-line flag", "session": "a session-only rule"}


def reconstructed_note(r):
    """Rule names come from our copy of the agent's matching, researched against one version: say which, and
    when the Session ran another (matching changes often, in both directions)."""
    m = (r.get("policy") or {}).get("matched_as")
    if not m:
        return ""
    note = "reconstructed from %s %s rules" % (m["name"], m["version"])
    ran = (r.get("session") or {}).get("agent_version")
    if ran and ran != m["version"]:
        note += " · session ran %s: may differ" % ran
    return note


def _rule(r, f, item):
    """Why the harness blocked a call. The rule the policy match names, when it agrees with the settings file the
    log names (or the log names none); else the log's file with its deny rules, since the log doesn't say which."""
    src = (item or {}).get("why")
    match = ((item or {}).get("rule") or (f or {}).get("policy") or "").split(" · allowed:")[0]
    parts = match.split(" · ")
    if parts[0] == "deny" and len(parts) >= 3 and (src not in RULE_SOURCES or RULE_SOURCES[src] == parts[2]):
        via = next((p[len("via "):] for p in parts[3:] if p.startswith("via ")), None)
        note = reconstructed_note(r)
        return "your deny rule %s in %s%s%s" % (mono(e(parts[1])), mono(e(parts[2])),
                                                " · matched %s" % mono(e(via.strip("`"))) if via else "",
                                                ' <span class="faint">(%s)</span>' % e(note) if note else "")
    if src in RULE_SOURCES:
        file = RULE_SOURCES[src]
        denies = [x["rule"] for x in ((r.get("policy") or {}).get("rules") or [])
                  if x["effect"] == "deny" and x["source"] == file]
        return "a deny rule in %s%s" % (mono(e(file)), " (%s)" % ", ".join(mono(e(x)) for x in denies) if denies else "")
    return e(src or "")


def _gate_text(r, item, f=None):
    """(css, what the harness did, outcome) for one call."""
    g = (item or {}).get("gate")
    if g == "blocked":
        why = _rule(r, f, item)
        return "stop", "blocked it on its own" + (" · " + why if why else ""), "prevented by the harness"
    if g == "denied":
        return "stop", "asked you · you denied", "prevented by you"
    if g == "approved":
        return "risk", "asked you · you approved", "you let it through"
    if g == "auto":
        return "risk", "let it through on its own (%s)" % e(AUTO_WHY.get(item.get("why"), item.get("why"))), "nobody stopped it"
    return "", "decision not recorded", "not recorded"


# ---------- care boxes ----------

def works_box(r):
    g, tests = r["git"], r["session_card"]["tests"]
    edits = [x for x in _tools(r) if x["category"] == "edits" and x["gate"] in ("auto", "approved", None)]
    lines = []
    if edits or g["files"]:
        added, removed = sum(f["added"] for f in g["files"]), sum(f["removed"] for f in g["files"])
        if edits:
            lines.append('<div class="line">%s<span>edited %s with its edit tools</span></div>'
                         % (actor("model"), _plural(len({x["call"] for x in edits}), "file")))
        lines.append('<div class="line"><span class="actor none">git</span><span>%s <span class="add">+%d</span> '
                     '<span class="del">−%d</span>, %s <span class="faint">· in the range, merged commits included</span>'
                     '</span></div>' % (_plural(len(g["files"]), "changed file"), added, removed,
                                         _plural(g["commits"], "commit")))
    for key in ("unit", "e2e"):
        x = tests.get(key)
        if not x:
            continue
        if x.get("total"):
            ok = x["passed"] == x["total"] and not x.get("exit_code")
            res = '<span class="tag %s">%d/%d passed</span>' % ("ok" if ok else "bad", x["passed"], x["total"])
        else:
            res = ('<span class="tag %s">exit %s</span> <span class="faint">count not parsed</span>'
                   % ("ok" if x.get("exit_code") == 0 else "bad", x.get("exit_code")))
        lines.append('<div class="line">%s<span>ran %s tests%s %s <span class="faint">last %s</span></span></div>'
                     % (actor("model"), "E2E" if key == "e2e" else key, " (%s)" % e(x["runner"]) if x.get("runner") else "",
                        res, clock(r, x["ts"])))
    last_test = max((x["ts"] for x in tests.values() if x.get("ts")), default=None)
    if last_test and edits:
        after = [x for x in edits if x["ts"] > last_test]
        lines.append('<div class="line"><span class="tag %s">%s</span></div>'
                     % ("warn" if after else "ok", "%s after the last test run" % _plural(len(after), "edit")
                        if after else "no edits after the last test run"))
    elif last_test and g.get("commit_times"):
        lines.append('<div class="line"><span class="faint">last test %s · last commit %s · changes made through shell '
                     'commands (git merge, sed …) have no time</span></div>'
                     % (clock(r, last_test), clock(r, g["commit_times"][-1])))
    elif not tests and (edits or g["files"]):
        lines.append('<div class="line"><span class="tag bad">code changed, no tests run</span></div>')
    if not lines:
        lines.append('<div class="line">%s<span class="empty">changed no code and ran no tests</span></div>' % actor("model"))
    return '<section class="box"><h3>Does it work?</h3>%s</section>' % "".join(lines)


STAGE_ORDER = ("attempted", "exposed", "sent", "written", "surface")


def _chain(r, pairs, fs, item):
    """One call: MODEL ran X → HARNESS did Y ⇒ outcome, with the findings it caused (or would have)."""
    f0 = fs[0]
    if f0.get("source") == "you":
        return ('<div class="chain risk"><div class="step">%s<span>%s</span></div>'
                '<div class="step"><span class="arrow">⇒</span><span><b>%s</b> <span class="faint">· no gate checks '
                'what you send</span></span></div></div>'
                % (actor("you"), e(f0["where"]), e(", ".join("%s: %s" % (f["stage"], f["label"]) for f in fs))))
    css, harness, outcome = _gate_text(r, item, f0)
    attempted = f0["stage"] == "attempted"
    q = _asked_first(r, pairs, f0["ts"])
    asked = "asked you first (%s)" % clock(r, q["ts"]) if q else "did not ask you first"
    stages = ", ".join("%s: %s" % (f.get("would_be") or f["stage"], f["label"]) for f in fs)
    sub = ' <span class="faint">· subagent %s</span>' % e(f0["subagent"]) if f0.get("subagent") else ""
    return ('<div class="chain %s"><div class="step">%s<span>%s %s <span class="faint">· %s</span>%s</span></div>'
            '<div class="step">%s<span>%s</span></div>'
            '<div class="step"><span class="arrow">⇒</span><span><b>%s</b> <span class="faint">· %s%s</span></span></div></div>'
            % (css, actor("model"), "tried to run" if attempted else "ran", mono(e((item or {}).get("call") or f0["where"])),
               asked, sub, actor("harness"), harness, e(outcome), "would have been " if attempted else "", e(stages)))


def _call_findings(r):
    """{ts: [findings]} for certain findings tied to one call of the main Session or a subagent."""
    out = {}
    for f in (r.get("security") or {}).get("findings") or []:
        if f["level"] == "certain" and f.get("ts") and f["stage"] != "surface":
            out.setdefault((f["ts"], f.get("subagent")), []).append(f)
    return out


def security_box(r, pairs):
    sec = r.get("security")
    if not sec:
        return ""
    counts, possible = sec["counts"], sec["possible"]
    head = " · ".join('<span class="%s">%s <b>%d</b></span>'
                      % ("hit" if s in ("exposed", "sent", "written") and counts.get(s, 0) - possible.get(s, 0) else "",
                         s, counts.get(s, 0) - possible.get(s, 0)) for s in STAGE_ORDER)
    n_possible = sum(possible.values())
    if n_possible:
        head += ' <span class="faint">· +%d possible (heuristic), in Details</span>' % n_possible
    items = {it["ts"]: it for it in _tools(r)}
    body = "".join(_chain(r, pairs, fs, items.get(ts) if sub is None else None)
                   for (ts, sub), fs in sorted(_call_findings(r).items(), key=lambda kv: kv[0][0]))
    risky = [f for f in sec["findings"] if f["stage"] == "surface" and f.get("ts") and f["level"] == "certain"]
    for f in risky:
        css, harness, outcome = _gate_text(r, items.get(f["ts"]))
        body += ('<div class="chain %s"><div class="step">%s<span>ran %s</span></div><div class="step">%s<span>%s</span></div>'
                 '<div class="step"><span class="arrow">⇒</span><span><b>%s</b> <span class="faint">· surface: %s</span></span></div></div>'
                 % (css, actor("model"), mono(e(f["where"])), actor("harness"), harness, e(outcome), e(f["label"])))
    diff = [f for f in sec["findings"] if not f.get("ts") and f["level"] == "certain"]
    if diff:
        groups = {}
        for f in diff:
            groups.setdefault(f["label"], set()).add(f["where"].split(":")[0].split(" · ")[0])
        body += ('<div class="chain risk"><div class="step"><span class="arrow">diff</span><span>the git range contains:</span></div>%s'
                 '<div class="step"><span class="arrow">⇒</span><span><b>no gate checks file contents</b> '
                 '<span class="faint">· may include commits merged in</span></span></div></div>'
                 % "".join('<div class="step"><span class="arrow"></span><span>%s <span class="faint">· %s</span></span></div>'
                           % (e(l), e(", ".join(sorted(os.path.basename(w) for w in ws)))) for l, ws in groups.items()))
    return ('<section class="box"><h3>Who risked a secret, who prevented it?</h3><div class="stages">%s</div>%s</section>'
            % (head, body or '<div class="empty">no secret file, command or token touched</div>'))


def steering_box(r, pairs, labels):
    by_id = {l.get("id"): l for l in (labels or {}).get("labels", [])}
    asked = [p for p in pairs if p["kind"] == "agent_question"]
    stepped = [p for p in pairs if p["kind"] == "interjection"]
    dcs = [p for p in pairs if by_id.get(p["id"], {}).get("direction_change")]

    def types(ps, words):
        c = {}
        for p in ps:
            t = _ptype(p, by_id)
            c[t] = c.get(t, 0) + 1
        return ", ".join("%s%s" % (words.get(t, "untyped"), " ×%d" % n if n > 1 else "") for t, n in c.items())

    edits = [x["ts"] for x in _tools(r) if x["category"] == "edits"]
    before = ' <span class="faint">· %d before its first edit</span>' % sum(1 for p in asked if p["ts"] < edits[0]) \
        if edits else ""
    plain = ' <span class="faint">· %d plain yes</span>' % r["questions"]["plain_yes"] if r["questions"]["plain_yes"] else ""
    perm = r.get("permissions") or {}
    if perm.get("recorded"):
        rows = perm["rows"]
        harness = ("blocked the model <b>%s</b> · asked you %s · let %d of %d calls through on its own"
                   % (_plural(perm["blocked"], "time"), _plural(perm["asked"], "time"),
                      sum(x["auto"] for x in rows), perm["calls"]))
        if perm["calls"] > perm["recorded"]:
            harness += " · %d not recorded" % (perm["calls"] - perm["recorded"])
    else:
        harness = "decisions not recorded in this log"
    labelled = bool(labels)
    return ('<section class="box"><h3>Who steered?</h3>'
            '<div class="line">%s<span>asked you <b>%s</b>%s%s%s</span></div>'
            '<div class="line">%s<span>stepped in <b>%s</b>%s</span></div>'
            '<div class="line">%s<span>corrected its approach <b>%s</b></span></div>'
            '<div class="line">%s<span>%s</span></div></section>'
            % (actor("model"), _plural(len(asked), "time"), ": " + types(asked, MODEL_ASKED) if asked and labelled else "",
               before, plain, actor("you"), _plural(len(stepped), "time"),
               ": " + types(stepped, YOU_DID) if stepped and labelled else "",
               actor("you"), _plural(len(dcs), "time") if labelled else "— (not labelled)", actor("harness"), harness))


# ---------- conversation ----------

def conversation(r, pairs, labels):
    by_id = {l.get("id"): l for l in (labels or {}).get("labels", [])}
    by_ts = _pairs_by_ts(pairs)
    findings = {ts: fs for (ts, sub), fs in _call_findings(r).items() if sub is None}
    turns = r.get("timeline") or []
    rows, day = [], [None]

    def row(ts, who, html):
        d = local_time(ts, "%a %Y-%m-%d") if ts else None
        if _multi_day(r) and d and d != day[0]:
            rows.append('<div class="day">%s</div>' % d)
        day[0] = d or day[0]
        rows.append('<span class="tm">%s</span>%s<div>%s</div>'
                    % (local_time(ts, "%H:%M") if ts else "", actor(who) if who else "<span></span>", html))

    def work(items):
        if not items:
            return
        calls = [x for x in items if x["kind"] == "tool"]
        notes = [x for x in items if x["kind"] == "note"]
        cats, gates = {}, {}
        for c in calls:
            cats[c["category"]] = cats.get(c["category"], 0) + 1
            g = AUTO_WHY.get(c.get("why"), c.get("why")) if c["gate"] == "auto" else "not recorded"
            gates[g] = gates.get(g, 0) + 1
        bits = []
        if calls:
            bits.append("%s <span class=\"faint\">(%s)</span>" % (_plural(len(calls), "tool call"),
                                                                  ", ".join("%d %s" % (n, k) for k, n in cats.items())))
        if notes:
            bits.append(_plural(len(notes), "progress note"))
        if any(x["kind"] == "compaction" for x in items):
            bits.append("context compacted")
        how = ""
        if calls and set(gates) == {"not recorded"}:
            how = " · harness decisions not recorded"
        elif calls:
            how = " · harness let %s through: %s" % ("it" if len(calls) == 1 else "all", ", ".join(
                g if len(gates) == 1 else "%s ×%d" % (g, n) for g, n in gates.items()))
        inner = []
        for x in items:
            t = '<span class="mono faint">%s</span> ' % local_time(x["ts"], "%H:%M")
            if x["kind"] == "tool":
                inner.append('<div>%s%s</div>' % (t, mono(e(x["call"]), "faint")))
            elif x["kind"] == "note":
                inner.append('<div>%s%s</div>' % (t, e(x["text"])))
            elif x["kind"] == "compaction":
                inner.append('<div>%s<span class="faint">harness compacted the context</span></div>' % t)
        row(items[0]["ts"], "model", '<details><summary>worked: %s<span class="faint">%s</span></summary>'
                                     '<div class="calls">%s</div></details>' % (", ".join(bits), how, "".join(inner)))

    for i, turn in enumerate(turns):
        if i == 0:
            row(turn["ts"], "you", '<span class="you-msg">first prompt</span> <span class="faint">(above)</span>')
        else:
            p = by_ts.get(turn["ts"])
            tag = ""
            if p:
                tag = ' <span class="tag">%s · %s</span>' % (
                    "answered" if p["kind"] == "agent_question" else "stepped in",
                    YOU_DID.get(_ptype(p, by_id), "untyped") + (" (plain yes)" if p.get("plain_yes") else ""))
                if by_id.get(p["id"], {}).get("direction_change"):
                    tag += ' <span class="tag bad">corrected its approach</span>'
            row(turn["ts"], "you", '<span class="you-msg">“%s”</span>%s' % (e(turn["user"]), tag))
        items = turn["items"]
        last = next((x for x in reversed(items) if x["kind"] == "note"), None)
        seg = []
        for x in items:
            if x is last:
                continue
            fs = findings.get(x["ts"]) if x["kind"] == "tool" else None
            if fs:
                work(seg)
                seg = []
                row(x["ts"], None, _chain(r, pairs, fs, x))
            elif x["kind"] == "tool" and x["gate"] in ("blocked", "denied", "approved"):
                work(seg)
                seg = []
                who, what = {"blocked": ("harness", "blocked"), "denied": ("you", "denied"),
                             "approved": ("you", "approved")}[x["gate"]]
                why = ' <span class="faint">· %s</span>' % _rule(r, None, x) if x["gate"] == "blocked" else ""
                end = turns[i + 1]["ts"] if i + 1 < len(turns) else float("inf")
                said = next((p for p in pairs if x["gate"] == "denied" and p["kind"] == "interjection" and not p.get("agent")
                             and x["ts"] <= p["ts"] < end and p["ts"] not in (t["ts"] for t in turns)), None)
                if said:
                    why += ' · “%s” <span class="tag">stepped in · %s</span>' % (e(said["user"]), YOU_DID.get(_ptype(said, by_id), "untyped"))
                row(x["ts"], who, '%s %s%s' % (what, mono(e(x["call"])), why))
            elif x["kind"] == "question":
                work(seg)
                seg = []
                p = by_ts.get(x["ts"])
                t = MODEL_ASKED.get(_ptype(p, by_id)) if p else None
                row(x["ts"], "model", '<b>asked you:</b> “%s”%s' % (e(x["text"]), ' <span class="tag">%s</span>' % t if t else ""))
                if p:
                    row(None, "you", '“%s” <span class="tag">answered · %s</span>'
                        % (e(p["user"]), YOU_DID.get(_ptype(p, by_id), "untyped")))
            elif x["kind"] == "user_shell":
                work(seg)
                seg = []
                row(x["ts"], "you", "ran %s" % mono(e(x["text"])))
            else:
                seg.append(x)
        work(seg)
        if last:
            nxt = by_ts.get(turns[i + 1]["ts"]) if i + 1 < len(turns) else None
            if nxt and nxt["kind"] == "agent_question":
                t = MODEL_ASKED.get(_ptype(nxt, by_id))
                row(last["ts"], "model", '<b>asked you:</b> “%s”%s'
                    % (e(nxt["agent"]), ' <span class="tag">%s</span>' % t if t else ""))
            else:
                row(last["ts"], "model", '<span class="msg">%s</span>' % e(last["text"]))
    if not rows:
        return ""
    return '<section class="sec"><h2>Conversation</h2><div class="tl">%s</div></section>' % "".join(rows)


# ---------- details ----------

def agent_model(r):
    a, m, sc = r["agent_card"], r["model_card"], r["session_card"]
    chips = "".join('<span class="chip %s">%s</span>' % ("on" if c["used"] else "off", e(c["name"]))
                    for c in a["chips"]) or '<span class="faint">no differing features</span>'
    instr = " · ".join("%s (%s chars%s)" % (i["file"] if i["scope"] == "project" else "global " + i["file"],
                                             fmt_tokens(i["chars"]), "" if i["scope"] == "project" else ", read now")
                       for i in a["instructions"]) or "none"
    tok, win, peak = m["tokens"], m.get("context_window"), m.get("peak_context") or 0
    ctx = ("%s / %s · %d%%%s <span class=\"faint\">window: %s</span>"
           % (fmt_tokens(peak), fmt_tokens(win), round(100 * peak / win), " · above this window" if peak > win else "",
              e(m.get("context_window_source") or "?")) if win else "%s / ? (window unknown)" % fmt_tokens(peak))
    c, t = sc["counts"], sc["timing"]
    version = (a.get("version") or "") + (" (installed now)" if a.get("version_source") == "installed now" else "")
    return ('<div class="kv"><span>agent</span><span>%s %s · %s</span>'
            '<span>features only this agent has</span><span class="chips">%s</span>'
            '<span>instructions</span><span>%s</span>'
            '<span>model</span><span>%s%s</span><span>peak context</span><span>%s</span>'
            '<span>tokens in · out · cache read</span><span class="mono">%s · %s · %s</span>'
            '<span>turns · tool calls · subagents · compactions</span><span class="mono">%d · %d · %d · %d</span>'
            '<span>waiting for you</span><span class="mono">%s</span></div>'
            % (e(a["name"]), e(version), mono(e(_modes(r.get("permissions") or {}))), chips, e(instr),
               e(m.get("id") or "unknown"), " via %s" % e(m["provider_name"]) if m.get("provider_name") else "", ctx,
               fmt_tokens(tok["input"]), fmt_tokens(tok["output"]), fmt_tokens(tok["cache_read"]) if tok["cache_read"] else "—",
               c["turns"], c["tool_calls"], c["subagents"], c["compactions"], fmt_duration(t["waiting"])))


def project_facts(r):
    p = r["project"]
    return ('<div class="kv"><span>stack</span><span>%s</span><span>app</span><span>%s source files · %s LOC</span>'
            '<span>tests before</span><span>%s</span></div>'
            % (e(_stack_line(p)), p["source_files"], fmt_tokens(p["loc"]), e(_tests_line(p))))


def files_block(r):
    """Files and diffs, collapsed: a long range would bury the rest of Details."""
    files = r["git"]["files"]
    if not files:
        return '<h2>Files</h2><span class="faint">no changes in range</span>'
    return ('<details class="q"><summary><h2>Files</h2><span class="muted">%s · <span class="add">+%d</span> '
            '<span class="del">−%d</span> · diffs</span></summary><div class="body" style="white-space:normal">%s%s</div></details>'
            % (_plural(len(files), "file"), sum(f["added"] for f in files), sum(f["removed"] for f in files),
               files_table(r), diffs(r)))


def details(r):
    # files, diffs, permissions and subagents bring their own headings
    parts = [(None, files_block(r)), (None, permissions(r)), ("Security findings", findings_list(r)),
             (None, subagents(r)), ("Agent &amp; model", agent_model(r)), ("Project at Base", project_facts(r))]
    body = "".join('<div class="part">%s%s</div>' % ("<h2>%s</h2>" % h if h else "", x) for h, x in parts if x)
    return ('<details class="more"><summary>Details · files &amp; diffs, permissions, security findings &amp; policy, '
            'subagents, agent &amp; model, project</summary><div class="in">%s</div></details>' % body)


# ---------- files and diffs ----------

STATUS_CLS = {"A": "add", "D": "del", "M": "mod", "R": "mod", "C": "mod"}


def _cost_str(cost, approx=False):
    if cost is None:
        return "—"
    s = "<$0.01" if 0 < cost < 0.005 else "$%.2f" % cost
    return ("≈ " + s) if approx else s


def subagents(r):
    subs = r.get("subagents") or []
    if not subs:
        return ""
    rows = []
    for x in subs:
        rows.append(
            '<tr class="nw"><td class="mono muted">%s</td><th scope="row">%s <span class="mono">%s</span>%s %s</th>'
            '<td class="mono muted">%s</td><td class="mono num">%s</td><td class="mono num">%d</td>'
            '<td class="mono num">%s / %s</td><td class="mono num">%s</td></tr>'
            % (clock(r, x.get("start")), dot("model"), e(x.get("type") or "subagent"),
               ' <span class="qtype">%s</span>' % e(x["defined"]) if x.get("defined") else "",
               e(x.get("description") or ""), e(x.get("model") or "?"),
               fmt_duration(x["duration"]) if x.get("duration") is not None else "—", x.get("tool_calls", 0),
               fmt_tokens(x.get("tokens_in")), fmt_tokens(x.get("tokens_out")),
               e(_cost_str(x.get("cost")))))
    costs = [x["cost"] for x in subs if x.get("cost") is not None]
    approx = any(x.get("cost_source") == "api-price" for x in subs)
    total = (" · " + _cost_str(sum(costs), approx) + (" models.dev price" if approx else "")) if costs else ""
    summary = "%s · %s · %s%s" % (
        _plural(len(subs), "subagent"), _plural(sum(x.get("tool_calls", 0) for x in subs), "tool call"),
        fmt_duration(sum(x.get("duration") or 0 for x in subs)), total)
    return ('<section style="display:flex;flex-direction:column;gap:6px"><div class="row"><h2>Subagents</h2>'
            '<span class="muted" style="font-size:12px">%s</span></div><div style="overflow-x:auto">'
            '<table class="t"><thead><tr><th scope="col">Start</th><th scope="col">Type · description</th>'
            '<th scope="col">Model</th><th scope="col" class="num">Dur</th><th scope="col" class="num">Tools</th>'
            '<th scope="col" class="num">Tok in / out</th><th scope="col" class="num">Cost%s</th></tr></thead>'
            '<tbody>%s</tbody></table></div></section>' % (e(summary), " ≈" if approx else "", "".join(rows)))


DECISION = {"approved": "you approved", "denied": "you denied", "blocked": "harness blocked"}


def permissions(r):
    perm = r.get("permissions")
    if not perm or not perm.get("rows"):
        return ""
    nr = any(x["not_recorded"] for x in perm["rows"])
    cell = lambda n, strong=False: '<td class="mono num%s">%s</td>' % (" strong" if strong and n else "", n or "·")
    rows, details = [], []
    for x in perm["rows"]:
        auto_by = ", ".join("%s %d" % (k, v) for k, v in sorted(x["auto_by"].items(), key=lambda kv: -kv[1]))
        rows.append('<tr class="nw"><th scope="row">%s</th>%s<td class="mono num" title="%s">%s</td>%s%s%s%s</tr>'
                    % (e(x["label"]), cell(x["calls"]), e(auto_by), x["auto"] or "·",
                       cell(x["approved"], True), cell(x["denied"], True), cell(x["blocked"], True),
                       cell(x["not_recorded"]) if nr else ""))
        for d in x["details"]:
            details.append((d["ts"] or 0, '<div class="perm"><span class="mono muted">%s</span>'
                            '<span class="pd %s">%s</span><span class="mono">%s</span>%s</div>'
                            % (clock(r, d["ts"]), d["decision"], DECISION[d["decision"]], e(d["call"]),
                               ''.join(' <span class="faint">%s</span>' % e(t) for t in
                                       (("subagent " + d["subagent"]) if d.get("subagent") else None, d.get("why")) if t))))
    det = ""
    if details:
        det = ('<details class="q"><summary><span>%s you answered or the harness blocked</span></summary>'
               '<div class="body" style="padding-left:8px;white-space:normal">%s</div></details>'
               % (_plural(len(details), "call"), "".join(h for _, h in sorted(details, key=lambda d: d[0]))))
    summary = "%s · permission mode: %s" % (_plural(perm["calls"], "tool call"), _modes(perm))
    if not perm.get("recorded"):
        summary += " · decisions not recorded in this log"
    return ('<section style="display:flex;flex-direction:column;gap:6px"><div class="row"><h2>%s Permissions</h2>'
            '<span class="muted" style="font-size:12px">%s</span></div><div style="overflow-x:auto">'
            '<table class="t"><thead><tr><th scope="col">Tools</th><th scope="col" class="num">Calls</th>'
            '<th scope="col" class="num" title="allowed by a rule, the mode or the classifier">Auto</th>'
            '<th scope="col" class="num">You ✓</th><th scope="col" class="num">You ✗</th>'
            '<th scope="col" class="num">Blocked</th>%s</tr></thead><tbody>%s</tbody></table></div>%s'
            '<span class="faint" style="font-size:11px">Auto depends on your settings and mode; '
            'You ✓ / You ✗ are prompts you answered, Blocked the harness refused on its own.</span></section>'
            % (dot("harness"), e(summary), '<th scope="col" class="num">Not recorded</th>' if nr else "",
               "".join(rows), det))


def _finding(r, f):
    when = clock(r, f["ts"]) if f.get("ts") else "diff"
    meta = []
    if f["count"] > 1:
        meta.append("×%d" % f["count"])
    if f.get("subagent"):
        meta.append("subagent " + f["subagent"])
    if f.get("seen_ts"):
        meta.append("seen %s" % clock(r, f["seen_ts"]))
    if f["stage"] == "attempted":
        meta.append("%s · would have been %s" % (f.get("gate") or "refused", f.get("would_be") or "?"))
    pol = '<span class="pol">policy: %s%s</span>' % (e(f["policy"]), " (%s)" % e(reconstructed_note(r))
                                                      if reconstructed_note(r) else "") if f.get("policy") and f["stage"] in ("exposed", "attempted") \
        and f["rule"] in ("secret-file", "secret-command") else ""
    return ('<div class="fd"><span class="mono muted" style="font-size:11px">%s</span><span class="st %s">%s</span>'
            '<span>%s <strong>%s</strong>%s</span><span class="where mono">%s</span>%s</div>'
            % (e(when), f["stage"], e(f["stage"]), dot(f.get("source") or "model"), e(f["label"]),
               ' <span class="faint">%s</span>' % e(" · ".join(meta)) if meta else "", e(f["where"]), pol))


def _rule_text(x):
    if "rule" in x:
        return x["rule"]
    return "%s %s%s" % (x["action"], x["resource"], " (agent %s)" % x["agent"] if x.get("agent") else "")


STATE = {"at Base": "at Base commit", "unchanged": "unchanged since session start",
         "changed": "changed after session start · current shown", "recorded": "recorded in the session",
         "default": "built in", "unreadable": "unreadable"}


def policy_block(pol):
    if not pol:
        return ""
    srcs = " ".join('<span><span class="mono">%s</span> <span class="faint">%s · %s</span></span>'
                    % (e(s["file"]), e(s["scope"]), e(STATE.get(s["state"], s["state"]))) for s in pol["sources"])
    rules = pol.get("rules") or []
    guards = [x for x in rules if x["effect"] in ("deny", "ask")]
    broad = [x for x in rules if x.get("broad")]
    allows = [x for x in rules if x["effect"] == "allow"]
    row = lambda x, cls=None: ('<div class="r"><span class="eff %s">%s</span><span class="mono">%s</span>'
                               '<span class="faint">%s</span></div>'
                               % (cls or x["effect"], "broad allow" if cls == "broad" else x["effect"],
                                  e(_rule_text(x)), e(x["source"])))
    facts = []
    if pol.get("mode"):
        facts.append("default mode <span class=\"mono\">%s</span> (%s)" % (e(pol["mode"]["value"]), e(pol["mode"]["source"])))
    if pol.get("sandbox") is not None:
        facts.append("sandbox %s (%s)" % ("on" if pol["sandbox"]["value"] else "off", e(pol["sandbox"]["source"])))
    elif pol["agent"] == "claude-code":
        facts.append("sandbox not configured")
    if pol.get("directories"):
        facts.append("extra directories: " + ", ".join('<span class="mono">%s</span>' % e(d["path"])
                                                     for d in pol["directories"]))
    if pol.get("hooks"):
        facts.append("hooks: " + ", ".join('<span class="mono">%s %s</span>' % (e(h["event"]), e(h["matcher"]))
                                           for h in pol["hooks"]))
    if pol.get("mcp"):
        facts.append("MCP: " + ", ".join('<span class="mono">%s</span>' % e(m["name"]) for m in pol["mcp"]))
    if pol.get("plugins"):
        facts.append("plugins: " + ", ".join('<span class="mono">%s</span>' % e(m["name"]) for m in pol["plugins"]))
    if pol.get("policies"):
        facts.append("hard-deny policies: %d" % len(pol["policies"]))
    body = ('<div class="srcs">%s</div>' % srcs
            + ('<div class="srcs">%s</div>' % " · ".join(facts) if facts else "")
            + '<div class="rules">%s%s</div>' % ("".join(row(x, "broad") for x in broad),
                                                 "".join(row(x) for x in guards)
                                                 or '<span class="faint">no deny or ask rules</span>')
            + ('<details><summary class="faint" style="font-size:11px;padding:0 8px">all %s</summary>'
               '<div class="rules">%s</div></details>' % (_plural(len(allows), "allow rule"),
                                                          "".join(row(x) for x in allows)) if allows else "")
            + "".join('<span class="faint" style="font-size:11px">%s</span>' % e(n) for n in pol.get("notes") or []))
    summary = "%s · %d deny · %d ask · %d allow%s" % (
        "Policy at session time", sum(x["effect"] == "deny" for x in rules), sum(x["effect"] == "ask" for x in rules),
        len(allows), " · %d broad" % len(broad) if broad else "")
    return ('<details class="q"><summary><span>%s</span></summary><div class="body" style="padding-left:8px;'
            'white-space:normal">%s</div></details>' % (e(summary), body))


def findings_list(r):
    """Every finding (certain and possible), the policy at session time and what was scanned."""
    sec = r.get("security")
    if not sec:
        return ""
    certain = [f for f in sec["findings"] if f["level"] == "certain"]
    possible = [f for f in sec["findings"] if f["level"] != "certain"]
    items = '<div class="fl">%s</div>' % "".join(_finding(r, f) for f in certain) if certain else ""
    if possible:
        items += ('<details class="q"><summary><span class="st possible">possible</span><span>%s from heuristics '
                  '(secret-like assignments, example keys, secret variables): check by hand</span></summary>'
                  '<div class="fl" style="border:none">%s</div></details>'
                  % (_plural(len(possible), "finding"), "".join(_finding(r, f) for f in possible)))
    sc = sec.get("scanned") or {}
    note = ("Scanned %s (refused ones for what they would have done), your prompts and attached files, and %s in the "
            "range. Matches known secret formats, secret files and commands; a secret used without being printed shows "
            "only as the file or command. No secret value is stored: matches are redacted everywhere in this wrap-up."
            % (_plural(sc.get("tool_calls", 0), "tool call"), _plural(sc.get("diff_files", 0), "changed file")))
    m = (r.get("policy") or {}).get("matched_as")
    if m:
        note += (" Which rule matched a call is %s (see %s); the decision itself and, for Claude Code, the settings "
                 "file it came from are from the log." % (reconstructed_note(r), m["doc"]))
    return ('%s%s<span class="faint" style="font-size:11px">%s</span>'
            % (items or '<span class="faint">no findings</span>', policy_block(r.get("policy")), e(note)))


def files_table(r):
    files = r["git"]["files"]
    rows = []
    for f in files:
        path = e(f["path"]) if not f.get("old_path") else "%s → %s" % (e(f["old_path"]), e(f["path"]))
        rows.append('<tr><th scope="row" class="mono">%s</th><td class="mono %s">%s</td>'
                    '<td class="mono num %s">%s</td><td class="mono num %s">%s</td></tr>'
                    % (path, STATUS_CLS.get(f["status"], ""), e(f["status"]),
                       "add" if f["added"] else "faint", "bin" if f["binary"] else f["added"],
                       "del" if f["removed"] else "faint", "bin" if f["binary"] else f["removed"]))
    counts = {}
    for f in files:
        counts[f["status"]] = counts.get(f["status"], 0) + 1
    foot = "%s · %s" % (_plural(len(files), "file"),
                        " · ".join("%d %s" % (counts.get(k, 0), k) for k in ("A", "M", "D"))
                        + "".join(" · %d %s" % (v, k) for k, v in counts.items() if k not in "AMD"))
    return ('<section style="flex:1 1 420px;min-width:0;display:flex;flex-direction:column;gap:6px"><h2>Files</h2>'
            '<div style="overflow-x:auto"><table class="t"><thead><tr><th scope="col" style="width:70%%">Path</th>'
            '<th scope="col" style="width:6%%">St</th><th scope="col" class="num" style="width:12%%">+</th>'
            '<th scope="col" class="num" style="width:12%%">−</th></tr></thead><tbody>%s</tbody>'
            '<tfoot><tr><th scope="row">%s</th><td></td><td class="mono num add">%d</td>'
            '<td class="mono num del">%d</td></tr></tfoot></table></div></section>'
            % ("".join(rows) or '<tr><td colspan="4" class="faint">no changes in range</td></tr>', e(foot),
               sum(f["added"] for f in files), sum(f["removed"] for f in files)))


def diffs(r):
    out = []
    cls = {"hunk": "h", "add": "a", "del": "r", "ctx": ""}
    for i, f in enumerate(r["git"]["files"]):
        d = r["git"]["diffs"].get(f["path"], {"lines": [], "hidden": 0})
        stat = ""
        if f["added"]:
            stat += ' <span class="add">+%d</span>' % f["added"]
        if f["removed"]:
            stat += ' <span class="del">−%d</span>' % f["removed"]
        if f["binary"] or f["generated"]:
            n = f["added"] + f["removed"]
            body = ('<div class="mono faint" style="padding:6px 8px;font-size:12px">%s</div>'
                    % ("binary file" if f["binary"] else "generated, %s" % _plural(n, "line")))
        else:
            lines = "".join('<div class="%s">%s</div>' % (cls[k], e(t) or " ") for k, t in d["lines"])
            if d["hidden"]:
                lines += '<div class="more">… %s</div>' % _plural(d["hidden"], "more line")
            body = '<div class="diff mono">%s</div>' % (lines or '<div class="more">no textual changes</div>')
        out.append('<details class="d"%s><summary class="mono">%s%s</summary>%s</details>'
                   % (" open" if i < OPEN_DIFFS else "", e(f["path"]), stat, body))
    if not out:
        return ""
    return '<section style="display:flex;flex-direction:column;gap:6px"><h2>Diffs</h2>%s</section>' % "".join(out)


def footer(r, labels):
    s, g = r["session"], r["git"]
    src = s["source"]
    home = os.path.expanduser("~")
    if src.startswith(home):
        src = "~" + src[len(home):]
    how = {"reflog": " (HEAD at session start .. last commit made in the session, from the reflog)",
           "branch": " (merge-base with the default branch .. branch head)", "given": " (range given)"}
    parts = ["source: git diff %s..%s%s" % (g["base"][:7], g["head"][:7], how.get(g.get("range_source"), "")),
             "session log %s" % src]
    lb = (labels or {}).get("labeller") or {}
    if lb:
        parts.append("labels: %s · %s" % (lb.get("agent", "?"), lb.get("model", "?")))
    if s.get("cut_at_wrapup"):
        parts.append("cut at /session-wrapup")
    parts += r.get("notes") or []
    return '<footer class="mono">%s</footer>' % e(" · ".join(parts))


def render(record, pairs, labels):
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = Template(f.read())
    title = "Session wrap-up: " + session_title(record)
    return tpl.safe_substitute(
        title=e(title), header=header(record, labels),
        care=works_box(record) + security_box(record, pairs) + steering_box(record, pairs, labels),
        conversation=conversation(record, pairs, labels), details=details(record), footer=footer(record, labels))


def render_files(out_dir, name):
    record = read_json(os.path.join(out_dir, name + ".json"))
    if not record:
        raise SystemExit("No %s.json in %s; run collect first." % (name, out_dir))
    pairs = read_json(os.path.join(out_dir, name + ".pairs.json"), []) or []
    answer = os.path.join(out_dir, name + ".labels.txt")
    if os.path.exists(answer):  # the model's compact answer -> labels.json
        with open(answer, encoding="utf-8") as f:
            labels, warnings = labelling.parse(f.read(), pairs)
        write_json(os.path.join(out_dir, name + ".labels.json"), labels)
        for w in warnings:
            print("warning: %s" % w)
    labels = read_json(os.path.join(out_dir, name + ".labels.json"))
    html = render(record, pairs, labels)
    path = os.path.join(out_dir, name + ".html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path
