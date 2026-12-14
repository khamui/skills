"""The agent's permission policy as it was when the Session ran, rebuilt from its settings files.

Neither agent logs its rule set, so each file is read and given a state saying whether it can be trusted
for the Session: "at Base" (tracked in git, read at the Base commit), "unchanged" (its mtime is before the
Session started), "changed" (modified after the Session started; the current version is shown) or
"recorded" (stored in the session itself). Rule values are only patterns; settings values such as env,
hook commands or MCP server commands are never read out.
"""
import os
import re
import sys

from util import parse_jsonc, read_jsonc, try_run

CLAUDE_TOOLS = {"read": ("Read", "Grep", "Glob", "LS", "NotebookRead"),
                "edit": ("Edit", "MultiEdit", "Write", "NotebookEdit")}
OPENCODE_DEFAULTS = [("*", "*", "allow"), ("read", "*.env", "ask"), ("read", "*.env.*", "ask"),
                     ("read", "*.env.example", "allow")]
BROAD = {"Bash", "Bash(*)", "Bash(*:*)", "Edit", "Edit(*)", "Edit(**)", "Write", "Write(*)", "WebFetch", "Read",
         "Read(**)", "Read(//**)", "MultiEdit"}


def _source(label, scope, state):
    return {"file": label, "scope": scope, "state": state}


def _from_disk(path, label, scope, start):
    """(data, source) for a settings file on disk, or (None, None) when it does not exist."""
    if not os.path.isfile(path):
        return None, None
    data = read_jsonc(path)
    if data is None:
        return None, _source(label, scope, "unreadable")
    try:
        changed = start is not None and os.path.getmtime(path) > start
    except OSError:
        changed = True
    return data, _source(label, scope, "changed" if changed else "unchanged")


def _project_file(cwd, rel, base, label, scope, start):
    """A project file: from git at Base when it was tracked there, else from disk."""
    if base:
        text = try_run(["git", "show", "%s:./%s" % (base, rel)], cwd=cwd)
        if text is not None:
            data = parse_jsonc(text)
            return data, _source(label, scope, "at Base" if data is not None else "unreadable")
    return _from_disk(os.path.join(cwd, rel), label, scope, start)


def _home():
    return os.path.expanduser("~")


def _label(path):
    h = _home()
    return "~" + path[len(h):] if path.startswith(h + os.sep) else path


# ---------- Claude Code ----------

def _claude_managed():
    if sys.platform == "darwin":
        return "/Library/Application Support/ClaudeCode/managed-settings.json"
    return "/etc/claude-code/managed-settings.json"


def claude_code(cwd, base, start):
    files = [  # lowest precedence first
        (lambda: _from_disk(os.path.join(_home(), ".claude", "settings.json"), "~/.claude/settings.json", "user", start)),
        (lambda: _project_file(cwd, ".claude/settings.json", base, ".claude/settings.json", "project", start)),
        (lambda: _from_disk(os.path.join(cwd, ".claude", "settings.local.json"), ".claude/settings.local.json",
                            "local", start)),
        (lambda: _from_disk(_claude_managed(), _label(_claude_managed()), "managed", start)),
    ]
    out = {"agent": "claude-code", "sources": [], "rules": [], "mode": None, "sandbox": None, "hooks": [],
           "mcp": [], "directories": [], "notes": []}
    for load in files:
        data, src = load()
        if not src:
            continue
        out["sources"].append(src)
        if not isinstance(data, dict):
            continue
        perms = data.get("permissions") or {}
        for effect in ("allow", "ask", "deny"):
            for r in perms.get(effect) or []:
                if isinstance(r, str):
                    out["rules"].append({"effect": effect, "rule": r, "source": src["file"],
                                         "broad": effect == "allow" and r.replace(" ", "") in BROAD})
        if perms.get("defaultMode"):
            out["mode"] = {"value": perms["defaultMode"], "source": src["file"]}
        for d in perms.get("additionalDirectories") or []:
            out["directories"].append({"path": d, "source": src["file"]})
        sb = data.get("sandbox")
        if isinstance(sb, dict) and "enabled" in sb:
            out["sandbox"] = {"value": bool(sb["enabled"]), "source": src["file"]}
        for event, groups in (data.get("hooks") or {}).items() if isinstance(data.get("hooks"), dict) else []:
            for g in groups if isinstance(groups, list) else []:
                if isinstance(g, dict):
                    out["hooks"].append({"event": event, "matcher": g.get("matcher") or "*", "source": src["file"]})
        if data.get("enableAllProjectMcpServers"):
            out["mcp"].append({"name": "all project servers enabled", "source": src["file"]})
    mcp, src = _project_file(cwd, ".mcp.json", base, ".mcp.json", "project", start)
    if src:
        out["sources"].append(src)
        for name in ((mcp or {}).get("mcpServers") or {}):
            out["mcp"].append({"name": name, "source": ".mcp.json"})
    user = read_jsonc(os.path.join(_home(), ".claude.json")) or {}
    names = list((user.get("mcpServers") or {}).keys())
    names += list((((user.get("projects") or {}).get(cwd) or {}).get("mcpServers") or {}).keys())
    for name in names:
        out["mcp"].append({"name": name, "source": "~/.claude.json (current)"})
    out["notes"].append("command-line flags, plugins and rules you allowed only for the session are not in any file")
    return out


def _glob_re(pattern, star_slash):
    """Glob -> regex. star_slash: whether * also matches '/' (OpenCode) or not (gitignore style)."""
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern[i:i + 3] == "**/":
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern[i:i + 2] == "**":
            out += ".*"
            i += 2
            continue
        out += (".*" if star_slash else "[^/]*") if c == "*" else ("." if star_slash else "[^/]") if c == "?" \
            else re.escape(c)
        i += 1
    return re.compile("^%s$" % out)


def _claude_path_re(pat, cwd):
    if pat.startswith("//"):
        full = pat[1:]
    elif pat.startswith("~/"):
        full = _home() + pat[1:]
    elif pat.startswith("/"):
        full = cwd.rstrip("/") + pat
    elif pat.startswith("./"):
        full = cwd.rstrip("/") + pat[1:]
    elif "/" not in pat.rstrip("/"):
        full = "**/" + pat
    else:
        full = cwd.rstrip("/") + "/" + pat
    return _glob_re(full, False)


def _claude_rule_matches(rule, tool, target, cwd):
    m = re.match(r"^([\w-]+)(?:\((.*)\))?$", rule.strip())
    if not m:
        return False
    rtool, spec = m.group(1), m.group(2)
    if rtool == "Bash":
        if tool != "Bash":
            return False
        if spec is None or spec in ("*", ""):
            return True
        if spec.endswith(":*"):
            return target.strip().startswith(spec[:-2])
        return bool(re.match("^%s$" % ".*".join(re.escape(p) for p in spec.split("*")), target.strip()))
    group = next((g for g, names in CLAUDE_TOOLS.items() if rtool in names), None)
    if rtool != tool and not (group and tool in CLAUDE_TOOLS[group]):
        return False
    if spec is None:
        return True
    if not target:
        return False
    path = target if os.path.isabs(target) else os.path.join(cwd, target)
    return bool(_claude_path_re(spec, cwd).match(os.path.normpath(path)))


# ---------- OpenCode ----------

def _v1_rules(perm, source, agent=None):
    rules = []
    if isinstance(perm, str):
        return [{"action": "*", "resource": "*", "effect": perm, "source": source, "agent": agent}]
    for action, val in (perm or {}).items() if isinstance(perm, dict) else []:
        if isinstance(val, str):
            rules.append({"action": action, "resource": "*", "effect": val, "source": source, "agent": agent})
        elif isinstance(val, dict):
            for res, eff in val.items():
                if isinstance(eff, str):
                    rules.append({"action": action, "resource": res, "effect": eff, "source": source, "agent": agent})
    return rules


def _v2_rules(perms, source, agent=None):
    return [{"action": r.get("action") or "*", "resource": r.get("resource") or "*", "effect": r.get("effect"),
             "source": source, "agent": agent}
            for r in perms or [] if isinstance(r, dict) and r.get("effect") in ("allow", "ask", "deny")]


def _opencode_rules(data, source, agents_used):
    rules = _v2_rules(data.get("permissions"), source) if isinstance(data.get("permissions"), list) else []
    rules += _v1_rules(data.get("permission"), source)
    for tool, on in (data.get("tools") or {}).items() if isinstance(data.get("tools"), dict) else []:
        if on is False:
            rules.append({"action": tool, "resource": "*", "effect": "deny", "source": source + " (tools)",
                          "agent": None})
    for key in ("agents", "agent"):
        for name, cfg in (data.get(key) or {}).items() if isinstance(data.get(key), dict) else []:
            if not isinstance(cfg, dict) or (agents_used and name not in agents_used):
                continue
            if isinstance(cfg.get("permissions"), list):
                rules += _v2_rules(cfg["permissions"], source, name)
            rules += _v1_rules(cfg.get("permission"), source, name)
    return rules


def _opencode_files(cwd, root):
    """Project config files, lowest precedence first: direct files farthest->closest, then .opencode ones."""
    dirs, d = [], os.path.abspath(cwd)
    stop = os.path.abspath(root or cwd)
    while True:
        dirs.append(d)
        if d == stop or os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    dirs.reverse()
    direct = [os.path.join(x, n) for x in dirs for n in ("opencode.json", "opencode.jsonc")]
    nested = [os.path.join(x, ".opencode", n) for x in dirs for n in ("opencode.json", "opencode.jsonc")]
    return direct + nested


def opencode(cwd, root, base, start, recorded=None, agents_used=()):
    out = {"agent": "opencode", "sources": [_source("OpenCode defaults (current docs)", "default", "default")],
           "rules": [{"action": a, "resource": r, "effect": e, "source": "defaults", "agent": None}
                     for a, r, e in OPENCODE_DEFAULTS],
           "policies": [], "mcp": [], "plugins": [], "notes": []}
    cfg_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config")
    loads = [lambda p=os.path.join(cfg_home, "opencode", n): _from_disk(p, _label(p), "global", start)
             for n in ("opencode.json", "opencode.jsonc")]
    for p in _opencode_files(cwd, root):
        rel = os.path.relpath(p, cwd)
        loads.append(lambda p=p, rel=rel: _project_file(cwd, rel, base, rel, "project", start)
                     if not rel.startswith("..") else _from_disk(p, _label(p), "project", start))
    managed = "/Library/Application Support/opencode" if sys.platform == "darwin" else "/etc/opencode"
    loads += [lambda p=os.path.join(managed, n): _from_disk(p, p, "managed", start)
              for n in ("opencode.json", "opencode.jsonc")]
    for load in loads:
        data, src = load()
        if not src:
            continue
        out["sources"].append(src)
        if not isinstance(data, dict):
            continue
        out["rules"] += _opencode_rules(data, src["file"], agents_used)
        out["policies"] += [{"action": p.get("action"), "resource": p.get("resource"), "source": src["file"]}
                            for p in data.get("policies") or [] if isinstance(p, dict)]
        out["mcp"] += [{"name": n, "source": src["file"]} for n in (data.get("mcp") or {})
                       if isinstance(data.get("mcp"), dict)]
        out["plugins"] += [{"name": str(n), "source": src["file"]} for n in data.get("plugin") or []
                           if isinstance(data.get("plugin"), list)]
    if recorded:
        out["sources"].append(_source("session export", "session", "recorded"))
        rules = _v2_rules(recorded, "session") if isinstance(recorded, list) else _v1_rules(recorded, "session")
        out["rules"] += rules
    for r in out["rules"]:
        r["broad"] = r["effect"] == "allow" and r["resource"] in ("*", "**") and \
            r["action"] in ("*", "shell", "bash", "edit", "webfetch", "external_directory")
    if sys.platform == "darwin":
        out["notes"].append("macOS managed preferences (plist) are not read")
    out["notes"].append("environment overrides and \"always\" approvals saved by OpenCode are not read")
    return out


OPENCODE_ACTIONS = {"read": ("read",), "grep": ("grep", "read"), "glob": ("glob", "read"), "list": ("list", "read"),
                    "shell": ("shell", "bash"), "bash": ("bash", "shell"), "edit": ("edit",), "write": ("edit",),
                    "patch": ("edit",), "webfetch": ("webfetch",), "websearch": ("websearch",)}


def _opencode_match(pol, tool, target, agent):
    actions = OPENCODE_ACTIONS.get(tool, (tool,))
    hit = None
    for r in pol["rules"]:
        if r.get("agent") and r["agent"] != agent:
            continue
        if r["action"] != "*" and r["action"] not in actions:
            continue
        res = r["resource"]
        ok = res in ("*", "**") or bool(target) and (
            _glob_re(res, True).match(target) or _glob_re(res, True).match(os.path.basename(target))
            or res.endswith(" *") and target.strip() == res[:-2])
        if ok:
            hit = r  # last match wins
    return hit


def decide(pol, tool, target, cwd, agent=None):
    """'<effect> · <rule> · <file>' for the rule that governs this call, or 'no rule matched'."""
    if not pol:
        return None
    if pol["agent"] == "claude-code":
        for effect in ("deny", "ask", "allow"):
            for r in pol["rules"]:
                if r["effect"] == effect and _claude_rule_matches(r["rule"], tool, target, cwd):
                    return "%s · %s · %s" % (effect, r["rule"], r["source"])
        if tool == "Bash" and target:  # a file rule does not govern the shell: say so when one would have
            for tok in re.split(r"[\s;&|<>'\"]+", target):
                for r in pol["rules"]:
                    if tok and r["effect"] == "deny" and _claude_rule_matches(r["rule"], "Read", tok, cwd):
                        return "no Bash rule matched · %s denies the file only to the Read tool" % r["rule"]
        return "no rule matched"
    hit = _opencode_match(pol, tool, target, agent)
    if not hit:
        return "no rule matched (asks)"
    return "%s · %s %s · %s" % (hit["effect"], hit["action"], hit["resource"], hit["source"])
