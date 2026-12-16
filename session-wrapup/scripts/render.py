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


def header(r, labels=None):
    s, g, t, p, tk = r["session"], r["git"], r["session_card"]["timing"], r["project"], r["ticket"]
    title = session_title(r)
    when = ""
    if t["start"]:
        same_day = local_time(t["start"], "%Y%m%d") == local_time(t["end"], "%Y%m%d")
        when = "%s %s–%s" % (local_time(t["start"], "%Y-%m-%d"), local_time(t["start"]),
                             local_time(t["end"], "%H:%M" if same_day else "%m-%d %H:%M"))
    branches = " → ".join(g.get("branches") or [s["branch"] or ""])
    meta = " · ".join(x for x in (when, branches, "%s..%s" % (g["base"][:7], g["head"][:7])) if x)
    flags = []
    if s.get("resumed"):
        flags.append("resumed session")
    if g.get("uncommitted_files"):
        flags.append("%s uncommitted, not included" % _plural(g["uncommitted_files"], "file"))
    if g.get("commits_outside_session"):
        flags.append("%s outside session" % _plural(len(g["commits_outside_session"]), "commit"))
    flag_html = "".join('<span class="flag">%s</span>' % e(f) for f in flags)
    facts = ('<span>stack: %s</span><span>app: %s source files · %s LOC</span><span>tests before: %s</span>'
             % (e(_stack_line(p)), p["source_files"], fmt_tokens(p["loc"]), e(_tests_line(p))))
    ticket_html = ""
    if tk:
        fetched = local_time(tk["fetched"]) if tk.get("fetched") else "?"
        link = '<a href="%s">#%d</a>' % (e(tk["url"]), tk["number"]) if tk.get("url") else "#%d" % tk["number"]
        ticket_html = (
            '<details style="border:1px solid #E2E2DC;border-radius:4px">'
            '<summary style="padding:3px 6px;font-size:12px;color:#3B3E45">%s %s '
            '<span class="mono faint" style="font-size:11px">· %s · fetched %s</span></summary>'
            '<div class="ticket">%s</div></details>'
            % (mono(link), e(tk["title"]), e(tk["source"]), fetched, e(tk["body"].strip() or "(no description)")))
    return (
        '<header><div class="row">%s<h1 style="margin:0;font-size:18px;font-weight:600">%s</h1>%s%s</div>'
        '<div class="facts mono">%s</div>%s'
        '<div style="display:flex;gap:8px;align-items:flex-start">'
        '<span class="mono muted" style="flex:none;font-size:11px;padding-top:2px">prompt</span>'
        '<div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:4px">'
        '<span style="white-space:pre-wrap">%s</span>%s</div></div></header>'
        % (kind_badge(r, labels), e(title), mono(e(meta), "muted") .replace('class="mono muted"', 'class="mono muted" style="font-size:12px"'),
           flag_html, facts, stopped_by(r), e(s["first_prompt"]), ticket_html))


def dot(source):
    return '<span class="dot %s" title="%s"></span>' % (source, SOURCE_TITLE[source])


SOURCE_TITLE = {"model": "the model asked", "harness": "the harness asked or blocked", "you": "you interjected"}


def _modes(perm):
    return " → ".join(perm.get("modes") or []) or "not recorded"


def stopped_by(r):
    """Who interrupted the run: the model (questions), the harness (permissions), you (interjections)."""
    q, perm = r["questions"], r.get("permissions") or {}
    if perm.get("recorded"):
        harness = "harness asked %d · blocked %d" % (perm["asked"], perm["blocked"])
        if perm["calls"] > perm["recorded"]:
            harness += " · %s not recorded" % _plural(perm["calls"] - perm["recorded"], "call")
    else:
        harness = "harness not recorded"
    return ('<div class="stops"><span class="mono muted">stopped by</span>'
            '<span>%s model asked %d</span><span>%s %s</span><span>%s you interjected %d</span>'
            '<span class="mono muted">permission mode: %s</span></div>'
            % (dot("model"), q["agent_questions"], dot("harness"), e(harness), dot("you"),
               q["interjections"], e(_modes(perm))))


# ---------- cards ----------

def agent_card(r):
    a = r["agent_card"]
    chips = "".join('<span class="chip %s">%s</span>' % ("on" if c["used"] else "off", e(c["name"]))
                    for c in a["chips"]) or '<span class="faint" style="font-size:11px">no differing features</span>'
    instr = " · ".join("%s (%s chars%s)" % (i["file"] if i["scope"] == "project" else "global " + i["file"],
                                             fmt_tokens(i["chars"]), "" if i["scope"] == "project" else ", read now")
                       for i in a["instructions"]) or "none"
    version = a.get("version") or ""
    if version and a.get("version_source") == "installed now":
        version += " (installed now)"
    return (
        '<section class="card"><div style="display:flex;justify-content:space-between;align-items:baseline">'
        '<h2>Agent</h2><span class="faint" style="font-size:11px"><span style="display:inline-block;width:8px;'
        'height:8px;border-radius:2px;background:#16181D"></span> used</span></div>'
        '<div class="big">%s %s</div>'
        '<div style="display:flex;flex-wrap:wrap;gap:4px">%s</div>'
        '<div class="mono muted" style="font-size:11px">instructions: %s</div></section>'
        % (e(a["name"]), mono(e(version), "muted").replace(
            'class="mono muted"', 'class="mono muted" style="font-size:13px;font-weight:400"'),
           chips, e(instr)))


def ctx_str(tokens, win):
    """`312k · 31%`, or tokens only when the window is unknown."""
    if tokens is None:
        return "—"
    return "%s · %d%%" % (fmt_tokens(tokens), round(100 * tokens / win)) if win else fmt_tokens(tokens)


CURVE_W, CURVE_H, CURVE_PAD = 300, 56, 3


def context_curve(r, pairs, labels):
    """Sparkline of the Context size per main-session request (request order, not time)."""
    m = r["model_card"]
    c, win = m.get("context") or {}, m.get("context_window")
    curve = c.get("curve") or []
    if len(curve) < 2:
        return ""
    top = max([win or 0] + [t for _, t in curve]) or 1
    n, w, h = len(curve), CURVE_W - 2 * CURVE_PAD, CURVE_H - 2 * CURVE_PAD

    def x(i):
        return CURVE_PAD + w * i / (n - 1)

    def y(t):
        return CURVE_PAD + h * (1 - t / top)

    parts = []
    if win:
        parts.append('<line x1="0" x2="%d" y1="%.1f" y2="%.1f" stroke="#8A8D93" stroke-width=".6" '
                     'stroke-dasharray="1 2"><title>window %s</title></line>'
                     % (CURVE_W, y(win), y(win), fmt_tokens(win)))
    for cp in c.get("compactions") or []:
        cx = x(max(0, min(n - 1, cp["request"])) - (0.5 if 0 < cp["request"] < n else 0))
        parts.append('<line x1="%.1f" x2="%.1f" y1="0" y2="%d" stroke="#55585F" stroke-width=".8" '
                     'stroke-dasharray="3 2"><title>compacted %s %s → %s</title></line>'
                     % (cx, cx, CURVE_H, clock(r, cp["ts"]), fmt_tokens(cp.get("before")),
                        fmt_tokens(cp.get("after"))))
    parts.append('<polyline fill="none" stroke="#2457C5" stroke-width="1.2" stroke-linejoin="round" points="%s"/>'
                 % " ".join("%.1f,%.1f" % (x(i), y(t)) for i, (_, t) in enumerate(curve)))
    by_id = {l.get("id"): l for l in (labels or {}).get("labels", [])}
    for p in pairs:
        if by_id.get(p["id"], {}).get("direction_change") and p.get("context"):
            i = p["context"]["request"]
            parts.append('<circle cx="%.1f" cy="%.1f" r="2.4" fill="#B3261E"><title>direction change %s · %s'
                         '</title></circle>' % (x(i), y(curve[i][1]), clock(r, p["ts"]), ctx_str(curve[i][1], win)))
    # Invisible columns, one per request, so hovering anywhere shows that request.
    step = w / (n - 1)
    for i, (ts, t) in enumerate(curve):
        parts.append('<rect x="%.1f" y="0" width="%.2f" height="%d" fill="transparent"><title>request %d · %s · %s'
                     '</title></rect>' % (x(i) - step / 2, step, CURVE_H, i + 1, clock(r, ts), ctx_str(t, win)))
    return ('<div style="display:flex;flex-direction:column;gap:2px"><span class="muted" style="font-size:12px">'
            'Context per request</span><svg class="curve" viewBox="0 0 %d %d" role="img" '
            'aria-label="Context size per request">%s</svg></div>' % (CURVE_W, CURVE_H, "".join(parts)))


def model_card(r, pairs=(), labels=None):
    m = r["model_card"]
    tok = m["tokens"]
    win, peak = m.get("context_window"), m.get("peak_context") or 0
    if win:
        pct = round(100 * peak / win)
        over = ' <span class="del">above this window</span>' if peak > win else ""
        ctx = ('<div style="display:flex;flex-direction:column;gap:3px"><div style="display:flex;'
               'justify-content:space-between;font-size:12px"><span class="muted">Peak context</span>%s</div>'
               '<div class="bar"><div style="width:%d%%;background:#2457C5;border-radius:3px"></div></div>'
               '<span class="mono faint" style="font-size:11px">window: %s%s</span></div>'
               % (mono("%s / %s · %d%%" % (fmt_tokens(peak), fmt_tokens(win), pct)), min(100, pct),
                  e(m.get("context_window_source") or "?"), over))
    else:
        ctx = ('<div style="display:flex;justify-content:space-between;font-size:12px"><span class="muted">'
               'Peak context</span>%s</div>' % mono("%s / ? (window unknown)" % fmt_tokens(peak)))
    if m.get("cost") is None:
        cost = "—"
    elif m.get("cost_source") == "api-price":
        cost = "≈ $%.2f models.dev price" % m["cost"]
    else:
        cost = "$%.2f" % m["cost"]
    start = (m.get("context") or {}).get("start")
    if start is not None:
        ctx += ('<div style="display:flex;justify-content:space-between;font-size:12px"><span class="muted">'
                'Starting context</span>%s</div>' % mono(ctx_str(start, win)))
    ctx += context_curve(r, pairs, labels)
    via = (' <span style="font-size:12px;font-weight:400" class="muted">via %s</span>' % e(m["provider_name"])
           if m.get("provider_name") else "")
    return (
        '<section class="card"><h2>Model</h2><div class="big">%s%s</div>%s'
        '<div class="kv"><span>Tokens in</span>%s<span>Tokens out</span>%s<span>Cache read</span>%s'
        '<span>Cost</span><span class="mono" style="font-weight:500">%s</span></div></section>'
        % (e(m.get("id") or "unknown"), via, ctx, mono(fmt_tokens(tok["input"])), mono(fmt_tokens(tok["output"])),
           mono(fmt_tokens(tok["cache_read"]) if tok["cache_read"] else "—"), e(cost)))


def _test_row(label, x):
    if x.get("total"):
        ok = x["passed"] == x["total"] and not x.get("exit_code")
        val = "%d/%d" % (x["passed"], x["total"])
    else:
        ok = x.get("exit_code") == 0
        val = "exit %s" % x.get("exit_code")
    return '<span>%s</span>%s' % (e(label), mono(e(val), "add" if ok else "del"))


def session_card(r):
    sc = r["session_card"]
    t, c = sc["timing"], sc["counts"]
    total = t["total"] or 1
    wpct = round(100 * t["working"] / total)
    tools = "%d · %d" % (c["turns"], c["tool_calls"])
    rows = ['<span>Agent working</span>%s' % mono(fmt_duration(t["working"])),
            '<span class="wrow" style="color:#8A4B00">Waiting for you</span>%s'
            % mono(fmt_duration(t["waiting"])).replace('class="mono ', 'class="mono wrow '),
            '<span>Turns · tool calls</span>%s' % mono(tools)]
    if c["subagents"]:
        rows.append('<span>Subagents · their tool calls</span>%s'
                    % mono("%d · %d" % (c["subagents"], c["subagent_tool_calls"])))
    rows.append('<span>Compactions</span>%s' % mono(c["compactions"]))
    for key, name in (("unit", "Unit"), ("e2e", "E2E")):
        x = sc["tests"].get(key)
        if x:
            rows.append(_test_row("%s%s" % (name, " (%s)" % x["runner"] if x.get("runner") else ""), x))
    if not sc["tests"]:
        rows.append('<span>Tests run</span>%s' % mono("none", "faint"))
    # Unticking "waiting for you" (CSS only) shows the total without the time the agent waited on you.
    return (
        '<section class="card sess"><div style="display:flex;justify-content:space-between;align-items:baseline">'
        '<h2>Session</h2><label class="wt"><input type="checkbox" checked> waiting for you</label></div>'
        '<div class="big"><span class="w-on">%s</span><span class="w-off">%s</span> '
        '<span style="font-size:12px;font-weight:400" class="muted"><span class="w-on">total</span>'
        '<span class="w-off">total without waiting</span></span></div>'
        '<div class="bar"><div class="seg-work" style="width:%d%%;background:#16181D"></div>'
        '<div class="seg-wait" style="width:%d%%;background:#E0A458"></div></div><div class="kv">%s</div></section>'
        % (fmt_duration(t["total"]), fmt_duration(t["working"]), wpct, 100 - wpct, "".join(rows)))


def clock(r, ts):
    """HH:MM, or MM-DD HH:MM when the Session spans more than one calendar day."""
    if not ts:
        return ""
    t = r["session_card"]["timing"]
    multi = t["start"] and local_time(t["start"], "%Y%m%d") != local_time(t["end"], "%Y%m%d")
    return local_time(ts, "%m-%d %H:%M" if multi else "%H:%M")


# ---------- questions ----------

def questions(r, pairs, labels):
    st = r["questions"]
    by_id = {l.get("id"): l for l in (labels or {}).get("labels", [])}
    dcs = sum(1 for p in pairs if by_id.get(p["id"], {}).get("direction_change"))
    labelled = bool(labels)
    tiles = ('<div class="qstats">'
             '<div class="tile"><div class="v">%d</div><div class="l">%s agent questions</div>'
             '<div class="s">%d plain yes, counted not shown</div></div>'
             '<div class="tile"><div class="v">%d</div><div class="l">%s your interjections</div>'
             '<div class="s">%d pairs shown below</div></div>'
             '<div class="tile dc"><div class="v">%s</div><div class="l">direction changes</div>'
             '<div class="s">%s</div></div></div>'
             % (st["agent_questions"], dot("model"), st["plain_yes"], st["interjections"], dot("you"), st["shown"],
                dcs if labelled else "—", "of %d pairs" % len(pairs) if labelled else "not labelled"))
    win = r["model_card"].get("context_window")
    items = []
    for cp in (r["model_card"].get("context") or {}).get("compactions") or []:
        items.append((cp["ts"] or 0, '<div class="cmp mono">compacted · %s · %s → %s · %s</div>'
                      % (e(cp.get("trigger") or "trigger not recorded"), fmt_tokens(cp.get("before")),
                         fmt_tokens(cp.get("after")), clock(r, cp["ts"]))))
    for p in sorted(pairs, key=lambda p: p["ts"] or 0):
        if p.get("plain_yes"):
            continue
        lab = by_id.get(p["id"], {})
        qt = lab.get("type") if lab.get("type") in QUESTION_TYPES else None
        dc = bool(lab.get("direction_change"))
        if p["kind"] == "agent_question":
            head = 'Agent: "%s"' % e(p["agent"])
            body = '<div><span class="who">you</span> %s</div>' % e(p["user"])
        else:
            head = 'You said: "%s"' % e(p["user"])
            body = ('<div><span class="who">agent</span> %s</div>' % e(p["agent_reply"])
                    if p.get("agent_reply") else '<div class="faint">no agent reply before the next turn</div>')
        if dc and lab.get("evidence"):
            body += '<div class="faint">evidence: “%s”</div>' % e(lab["evidence"])
        pc = p.get("context")
        size = ('<span class="mono faint qctx" title="Context size">%s</span>' % ctx_str(pc["tokens"], win)
                if pc else "")
        items.append((p["ts"] or 0,
            '<details class="q%s"><summary>%s%s<span style="flex:1;min-width:0">%s</span>%s</summary>'
            '<div class="body">%s</div></details>'
            % (" dc" if dc else "", dot(p.get("source") or ("model" if p["kind"] == "agent_question" else "you")),
               mono(clock(r, p["ts"]), "muted").replace(
                'class="mono muted"', 'class="mono muted" style="flex:none;font-size:11px"'),
               head, size + ('<span class="qtype">%s</span>' % e(qt) if qt else "")
               + ('<span class="badge">Direction change</span>' if dc else ""), body)))
    items = [h for _, h in sorted(items, key=lambda x: x[0])]
    return ('<section style="display:flex;flex-direction:column;gap:8px"><h2>Questions</h2>%s%s%s</section>'
            % (tiles, type_bars(pairs, by_id) if labelled and pairs else "",
               "".join(items) or '<span class="faint" style="font-size:12px">none</span>'))


def type_bars(pairs, by_id):
    """Question pairs per type, split into what the model asked and what you interjected (incl. plain yes)."""
    rows = [(t, sum(1 for p in pairs if by_id.get(p["id"], {}).get("type") == t and p.get("kind") == "agent_question"),
             sum(1 for p in pairs if by_id.get(p["id"], {}).get("type") == t and p.get("kind") != "agent_question"))
            for t in QUESTION_TYPES]
    untyped = sum(1 for p in pairs if by_id.get(p["id"], {}).get("type") not in QUESTION_TYPES)
    top = max([m + y for _, m, y in rows] + [untyped, 1])
    out = []
    for t, m, y in rows + ([("untyped", 0, 0)] if untyped else []):
        total = m + y if t != "untyped" else untyped
        segs = "".join('<span class="seg %s" style="width:%.1f%%" title="%s: %d %s"></span>'
                       % (cls, 100.0 * n / top, t, n, what)
                       for cls, n, what in (("model", m, "the model asked"), ("you", y, "you interjected"),
                                            ("none", untyped if t == "untyped" else 0, "without a type")) if n)
        out.append('<div class="tb"><span class="tl">%s</span><span class="track">%s</span>'
                   '<span class="n"><b>%d</b>%s</span></div>'
                   % (t, segs, total, ' <span class="faint">%d · %d</span>' % (m, y) if m and y else ""))
    return ('<div class="types"><div class="legend"><span>by type</span><span>%s model asked</span>'
            '<span>%s you interjected</span></div>%s</div>' % (dot("model"), dot("you"), "".join(out)))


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


STAGE_TILES = (("exposed", "exposed", "secrets that entered the model's context"),
               ("sent", "sent", "secrets in an outbound call"),
               ("written", "written", "secrets written to a file or committed"),
               ("surface", "surface changes", "changes that can expose secrets when they run"))


def _finding(r, f):
    when = clock(r, f["ts"]) if f.get("ts") else "diff"
    meta = []
    if f["count"] > 1:
        meta.append("×%d" % f["count"])
    if f.get("subagent"):
        meta.append("subagent " + f["subagent"])
    if f.get("seen_ts"):
        meta.append("seen %s" % clock(r, f["seen_ts"]))
    pol = '<span class="pol">policy: %s</span>' % e(f["policy"]) if f.get("policy") and f["stage"] == "exposed" \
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


def security(r):
    sec = r.get("security")
    if not sec:
        return ""
    tiles = []
    for key, label, sub_ in STAGE_TILES:
        n, possible = sec["counts"][key], sec["possible"][key]
        certain = n - possible
        cls = "" if not certain else ("warn" if key == "surface" else "hit")
        tiles.append('<div class="tile %s"><div class="v">%d</div><div class="l">%s</div><div class="s">%s%s</div></div>'
                     % (cls, certain, e(label), e(sub_), " · +%d possible" % possible if possible else ""))
    certain = [f for f in sec["findings"] if f["level"] == "certain"]
    possible = [f for f in sec["findings"] if f["level"] != "certain"]
    items = ""
    if certain:
        items += '<div class="fl">%s</div>' % "".join(_finding(r, f) for f in certain)
    if possible:
        items += ('<details class="q"><summary><span class="st possible">possible</span><span>%s from heuristics '
                  '(secret-like assignments, example keys, secret variables): check by hand</span></summary>'
                  '<div class="fl" style="border:none">%s</div></details>'
                  % (_plural(len(possible), "finding"), "".join(_finding(r, f) for f in possible)))
    if not items:
        items = '<span class="faint" style="font-size:12px">no findings</span>'
    sc = sec.get("scanned") or {}
    note = ("Scanned %s, your prompts and attached files, and %s in the range. Matches known secret formats, "
            "secret files and commands; a secret used without being printed shows only as the file or command. "
            "No secret value is stored: matches are redacted everywhere in this wrap-up."
            % (_plural(sc.get("tool_calls", 0), "tool call"), _plural(sc.get("diff_files", 0), "changed file")))
    return ('<section class="sec"><div class="row"><h2>Security</h2></div><div class="sstats">%s</div>%s%s'
            '<span class="faint" style="font-size:11px">%s</span></section>'
            % ("".join(tiles), items, policy_block(r.get("policy")), e(note)))


def left_column(r, pairs, labels):
    return ('<div style="flex:1 1 520px;min-width:0;display:flex;flex-direction:column;gap:16px">%s%s%s</div>'
            % (subagents(r), questions(r, pairs, labels), permissions(r)))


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
        title=e(title), header=header(record, labels), agent_card=agent_card(record), model_card=model_card(record, pairs, labels),
        session_card=session_card(record), security=security(record), questions=left_column(record, pairs, labels),
        files=files_table(record), diffs=diffs(record), footer=footer(record, labels))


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
