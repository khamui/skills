"""The agent's permission policy as it was when the Session ran, rebuilt from its settings files.

Neither agent logs its rule set, so each file is read and given a state saying whether it can be trusted
for the Session: "at Base" (tracked in git, read at the Base commit), "unchanged" (its mtime is before the
Session started), "changed" (modified after the Session started; the current version is shown) or
"recorded" (stored in the session itself). Rule values are only patterns; settings values such as env,
hook commands or MCP server commands are never read out.
"""
import os
import re
import shlex
import sys

from util import parse_jsonc, read_jsonc, try_run

CLAUDE_TOOLS = {"read": ("Read", "Grep", "Glob", "LS", "NotebookRead"),
                "edit": ("Edit", "MultiEdit", "Write", "NotebookEdit")}
# The agent version each matcher below was researched against. Both agents change their matching often, so
# every rule name the wrap-up shows is labelled as reconstructed from this version (see docs/research/).
MATCHED_AS = {"claude-code": {"name": "Claude Code", "version": "2.1.337",
                              "doc": "docs/research/claude-code-bash-rules.md"},
              "opencode": {"name": "OpenCode", "version": "2.5.1",
                           "doc": "docs/research/opencode-permission-rules.md"}}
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
    out = {"agent": "claude-code", "matched_as": MATCHED_AS["claude-code"], "sources": [], "rules": [], "mode": None, "sandbox": None, "hooks": [],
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


def _claude_path_re(pat, cwd, root=None):
    """gitignore-style Read/Edit pattern -> regex over absolute paths. root anchors `/path`: the settings
    file's own base (~/.claude for user settings), else the working directory."""
    if pat.startswith("//"):
        full = pat[1:]
    elif pat.startswith("~/"):
        full = _home() + pat[1:]
    elif pat.startswith("/"):
        full = (root or cwd).rstrip("/") + pat
    elif pat.startswith("./"):
        full = cwd.rstrip("/") + pat[1:]
    elif "/" not in pat.rstrip("/"):
        full = "**/" + pat
    else:
        full = cwd.rstrip("/") + "/" + pat
    return _glob_re(full, False)


def _rule_parts(rule):
    m = re.match(r"^([\w-]+)(?:\((.*)\))?$", rule.strip(), re.S)
    return (m.group(1), m.group(2)) if m else (None, None)


def _rule_root(source):
    return os.path.join(_home(), ".claude") if source == "~/.claude/settings.json" else None


def _path_matches(spec, path, cwd, root=None):
    path = path if os.path.isabs(path) else os.path.join(cwd, os.path.expanduser(path))
    return bool(_claude_path_re(spec, cwd, root).match(os.path.normpath(path)))


def _claude_rule_matches(rule, tool, target, cwd, effect=None, source=None):
    """Whether one Claude Code rule covers a call of a non-Bash tool (Bash: see _decide_bash)."""
    rtool, spec = _rule_parts(rule)
    if rtool is None or rtool == "Bash" or tool == "Bash":
        return rtool == "Bash" and tool == "Bash" and _bash_spec_matches(spec, target or "")
    if spec is not None and rtool in ("Write", "Glob", "Grep"):
        return False  # accepted by Claude Code but never matched: Edit(...) and Read(...) are the path rules
    covered = {rtool}
    if rtool == "Read":
        covered |= set(CLAUDE_TOOLS["read"]) | (set(CLAUDE_TOOLS["edit"]) - {"NotebookEdit"} if effect == "deny" else set())
    elif rtool == "Edit":
        covered |= set(CLAUDE_TOOLS["edit"])
    if tool not in covered:
        return False
    if spec is None:
        return True
    return bool(target) and _path_matches(spec, target, cwd, _rule_root(source))


# ---------- Claude Code Bash rules (docs/research/claude-code-bash-rules.md) ----------
# A Bash rule is a command pattern, never a path. It is matched against each subcommand of a compound command,
# after redirections, leading env assignments and process wrappers are stripped. Deny and ask hit when any
# subcommand matches; allow needs every subcommand. Read/Edit rules also cover the files that recognized
# commands name and redirect targets.

SAFE_ENV = {"NODE_ENV", "GOOS", "GOARCH", "CGO_ENABLED", "RUST_LOG", "RUST_BACKTRACE", "PYTHONUNBUFFERED",
            "PYTHONDONTWRITEBYTECODE", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "CI", "NO_COLOR", "FORCE_COLOR", "TERM",
            "DEBIAN_FRONTEND", "GIT_TERMINAL_PROMPT", "ANTHROPIC_API_KEY"}
_ENV_RE = re.compile(r"""^([A-Za-z_]\w*)=(?:'[^']*'|"(?:[^"\\]|\\.)*"|[^\s'"]+)*\s+""")
_WRAPPERS = [re.compile(p) for p in (
    r"^timeout\s+(?:(?:-s|-k|--signal|--kill-after)\s+\S+\s+|--?[\w-]+(?:=\S+)?\s+)*\d[\w.]*\s+",
    r"^time(?:\s+-p)?\s+", r"^nice(?:\s+-n\s*-?\d+|\s+-\d+|\s+--adjustment=-?\d+)?\s+", r"^nohup\s+",
    r"^stdbuf(?:\s+-[ioe]\s*\S+|\s+--(?:input|output|error)=\S+)+\s+", r"^command\s+(?!-)",
    r"^(?:builtin|noglob)\s+", r"^xargs\s+(?!-)")]
# Commands whose arguments Claude Code checks against Read rules (tee: against Edit rules).
FILE_COMMANDS = set("ls find mkdir touch rm rmdir mv cp cat head tail sort uniq wc cut paste column tr file stat "
                    "diff awk gawk mawk nawk strings hexdump od base64 nl tac man rev fold expand unexpand fmt comm "
                    "cmp pr numfmt tsort grep egrep fgrep rg sed git jq sha256sum sha1sum md5sum tee".split())
_OPS = ("&&", "||", "|&", ";;", ";", "|", "&", "\n")
_LEAD = ("if", "then", "else", "elif", "do", "while", "until", "!", "{", "}")
_DEVICES = ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty")


def _close(cmd, i, opener):
    """Index just past the `)` or backtick closing the construct that starts at i (after `opener`)."""
    depth, q, j = 1, None, i
    while j < len(cmd):
        c = cmd[j]
        if c == "\\" and q != "'":
            j += 2
            continue
        if q:
            q = None if c == q else q
        elif c in "'\"" and opener != "`":
            q = c
        elif opener == "`" and c == "`":
            return j + 1
        elif opener != "`" and c == "(":
            depth += 1
        elif opener != "`" and c == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return None


def _strip_heredocs(cmd):
    out, end = [], None
    for line in cmd.split("\n"):
        if end is not None:
            if line.strip() == end:
                end = None
            continue
        out.append(line)
        m = re.search(r"<<-?\s*['\"]?(\w+)", line)
        if m:
            end = m.group(1)
    return "\n".join(out)


def bash_subcommands(cmd):
    """The subcommands of a shell command, nested ones ( `( )`, `$( )`, backticks ) included, or None when the
    command can't be parsed (unbalanced quotes or brackets, a dangling operator)."""
    cmd = _strip_heredocs(cmd or "")
    parts, nested, cur, q, i, last_op = [], [], "", None, 0, None
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and q != "'":
            cur += cmd[i:i + 2]
            i += 2
            continue
        if q == "'":
            cur += c
            q = None if c == "'" else q
            i += 1
            continue
        if cmd.startswith("$(", i) or c == "`":
            opener = "`" if c == "`" else "("
            start = i + (1 if c == "`" else 2)
            end = _close(cmd, start, opener)
            if end is None:
                return None
            inner = bash_subcommands(cmd[start:end - 1])
            if inner is None:
                return None
            nested += inner
            cur += cmd[i:end]
            i = end
            continue
        if q == '"':
            cur += c
            q = None if c == '"' else q
            i += 1
            continue
        if c in "'\"":
            q = c
            cur += c
            i += 1
            continue
        if c == "(" and not cur.strip() and not cmd.startswith("((", i):
            end = _close(cmd, i + 1, "(")
            if end is None:
                return None
            inner = bash_subcommands(cmd[i + 1:end - 1])
            if inner is None:
                return None
            parts += inner
            i = end
            continue
        op = next((o for o in _OPS if cmd.startswith(o, i)), None)
        if op == "&" and (cur.endswith(">") or cur.endswith("<") or cmd.startswith(">", i + 1)):
            op = None  # >&, <&, &>: a redirection
        if op:
            parts.append(cur)
            cur, last_op = "", op
            i += len(op)
            continue
        cur += c
        i += 1
    if q:
        return None
    parts.append(cur)
    if not parts[-1].strip() and last_op in ("&&", "||", "|", "|&"):
        return None
    out = []
    for p in parts:
        p = p.strip()
        while True:
            word = p.split(None, 1)
            if word and word[0] in _LEAD:
                p = word[1] if len(word) > 1 else ""
                continue
            break
        if not p or re.match(r"^(?:fi|done|esac|\}|\)|for\s|case\s|select\s)", p + " "):
            continue
        out.append(p)
    return out + nested


def _redirects(sub):
    """(the subcommand without redirections, [(read|edit, target)]) for file redirections outside quotes."""
    out, targets, q, i, n = "", [], None, 0, len(sub)
    while i < n:
        c = sub[i]
        if c == "\\" and q != "'":
            out += sub[i:i + 2]
            i += 2
            continue
        if q:
            q = None if c == q else q
            out += c
            i += 1
            continue
        if c in "'\"":
            q = c
            out += c
            i += 1
            continue
        m = re.match(r"(\d*|&)(>>|>\||>&|>|<>|<&|<(?![<(]))", sub[i:])
        if m and (m.group(1) == "" or i == 0 or sub[i - 1].isspace()) and (m.group(1) or c in "<>&"):
            j = i + m.end()
            while j < n and sub[j] in " \t":
                j += 1
            k, tq = j, None
            while k < n and (tq or not sub[k].isspace()):
                if sub[k] in "'\"" and not tq:
                    tq = sub[k]
                elif sub[k] == tq:
                    tq = None
                k += 1
            target = sub[j:k].strip("'\"")
            op = m.group(2)
            if not (op.endswith("&") and re.fullmatch(r"\d+|-", target)) and target not in _DEVICES and target:
                targets.append(("read" if op in ("<", "<&") else "edit", target))
            out += " "
            i = k
            continue
        out += c
        i += 1
    return " ".join(out.split()), targets


def _candidates(sub, effect):
    """The forms of one subcommand a rule is matched against: as written (redirections dropped), then with
    each leading env assignment (allow: only known-safe ones) and process wrapper stripped in turn."""
    text = _redirects(sub)[0]
    forms = [text]
    while True:
        m = _ENV_RE.match(text)
        if m and (effect != "allow" or m.group(1) in SAFE_ENV):
            text = text[m.end():]
        else:
            w = next((w for w in _WRAPPERS if w.match(text)), None)
            if not w:
                return forms
            text = w.sub("", text, count=1)
        forms.append(text)


def _star_pieces(spec):
    pieces, cur, i = [], "", 0
    while i < len(spec):
        if spec[i] == "\\" and spec[i + 1:i + 2] == "*":
            cur += "*"
            i += 2
            continue
        if spec[i] == "*":
            pieces.append(cur)
            cur = ""
        else:
            cur += spec[i]
        i += 1
    return pieces + [cur]


def _bash_spec_matches(spec, cand):
    """One Bash rule's content against one candidate subcommand (whitespace collapsed)."""
    if spec is None or spec.strip() in ("", "*"):
        return True
    cand, spec = " ".join(cand.split()), spec.strip()
    if spec.endswith(":*") and len(spec) > 2 and not spec.endswith("\\:*"):  # legacy prefix
        p = " ".join(spec[:-2].split())
        return cand == p or cand.startswith(p + " ")
    pieces = _star_pieces(spec)
    if len(pieces) == 1:  # exact
        return cand == " ".join(pieces[0].split())
    if len(pieces) == 2 and pieces[1] == "" and pieces[0].endswith(" "):  # `X *` also matches bare `X`
        return bool(re.match(r"^%s(?: .*)?$" % re.escape(pieces[0][:-1]), cand, re.S))
    rx, k = "", 0
    while k < len(pieces):
        p = pieces[k]
        if p.endswith("/") and k + 2 < len(pieces) and pieces[k + 1] == "" and pieces[k + 2].startswith("/"):
            rx += re.escape(p) + "(?:.*/)?"  # `/**/` may be empty
            pieces = pieces[:k + 2] + [pieces[k + 2][1:]] + pieces[k + 3:]
            k += 2
            continue
        rx += re.escape(p) + (".*" if k < len(pieces) - 1 else "")
        k += 1
    return bool(re.match("^%s$" % rx, cand, re.S))


def _file_args(sub, cwd):
    """([(read|edit, absolute path)], the working dir after it) for one subcommand's file arguments and
    redirect targets. A `cd` moves the working dir for the subcommands after it."""
    text, targets = _redirects(sub)
    for form in _candidates(text, "deny")[1:]:
        text = form
    try:
        words = shlex.split(text)
    except ValueError:
        words = text.split()
    files = [(kind, t) for kind, t in targets]
    if words and words[0] == "cd":
        dest = next((w for w in words[1:] if not w.startswith("-")), None)
        return files, os.path.normpath(os.path.join(cwd, os.path.expanduser(dest))) if dest else cwd
    if words and words[0] in FILE_COMMANDS:
        kind = "edit" if words[0] == "tee" else "read"
        files += [(kind, w) for w in words[1:] if w and not w.startswith("-")]
    return [(k, t if os.path.isabs(t) else os.path.join(cwd, os.path.expanduser(t))) for k, t in files], cwd


def _decide_bash(pol, cmd, cwd):
    whole = " ".join((cmd or "").split())
    subs = bash_subcommands(cmd)
    bash = lambda effect: [(r, _rule_parts(r["rule"])[1]) for r in pol["rules"]
                           if r["effect"] == effect and _rule_parts(r["rule"])[0] == "Bash"]
    say = lambda r, via=None: "%s · %s · %s%s" % (r["effect"], r["rule"], r["source"], " · via `%s`" % via if via else "")
    for effect in ("deny", "ask"):
        for r, spec in bash(effect):
            if spec is not None and "*" not in spec and " ".join(spec.split()) == whole:
                return say(r)
            for sub in subs if subs is not None else [cmd]:
                for c in _candidates(sub, effect):
                    if _bash_spec_matches(spec, c):
                        return say(r, c if spec not in (None, "", "*") else None)
        here = cwd
        for sub in subs or []:
            files, after = _file_args(sub, here)
            for kind, path in files:
                for r in pol["rules"]:
                    rtool, spec = _rule_parts(r["rule"])
                    # Read rules cover reads; Edit rules cover writes; a Read deny also covers writes
                    covers = rtool == ("Edit" if kind == "edit" else "Read") or (kind == "edit" and rtool == "Read"
                                                                                  and effect == "deny")
                    if r["effect"] == effect and spec and covers \
                            and _path_matches(spec, path, cwd, _rule_root(r["source"])):
                        return say(r, " ".join(sub.split()))
            here = after
    allows = bash("allow")
    for r, spec in allows:
        if spec is not None and "*" not in spec and " ".join(spec.split()) == whole:
            return say(r)
    if not subs:
        return "no rule matched"
    hits = []
    for sub in subs:
        hit = next((r for r, spec in allows if any(_bash_spec_matches(spec, c) for c in _candidates(sub, "allow"))), None)
        if hit is None:
            return "no rule matched"
        hits.append(hit)
    return say(hits[0]) + (" · all %d subcommands" % len(subs) if len(subs) > 1 else "")


# ---------- OpenCode (docs/research/opencode-permission-rules.md; V2 semantics, V1 configs converted) ----------
# One ordered rule list, last match wins, nothing matching asks: built-in base rules, the agent's built-in extras,
# every file's top-level rules (per file: tools, then permission, then permissions), every file's rules for the
# agent, then the session's own rules. A shell command is one resource per simple command; any deny wins, then
# any ask. Managed `tool.use` deny policies can't be lifted. Saved "always" approvals aren't readable.

OPENCODE_BASE = [("*", "*", "allow"), ("read", "*.env", "ask"), ("read", "*.env.*", "ask"),
                 ("read", "*.env.example", "allow")]
OPENCODE_AGENT_EXTRAS = {
    "build": [("question", "*", "allow")],
    "plan": [("question", "*", "allow"), ("edit", "*", "deny"), ("edit", "~/.opencode/plan/*", "allow")],
    "general": [("question", "*", "deny"), ("subagent", "*", "deny")],
    "explore": [("*", "*", "deny")] + [(a, "*", "allow") for a in ("shell", "grep", "glob", "webfetch", "websearch",
                                                                    "read", "external_directory")]
               + OPENCODE_BASE[1:] + [("subagent", "*", "deny")],
}
OPENCODE_RENAMES = {"bash": "shell", "task": "subagent", "write": "edit", "patch": "edit", "apply_patch": "edit",
                    "multiedit": "edit"}
OPENCODE_PATH_ACTIONS = ("read", "edit", "external_directory", "list")
_OC_SKIP = {"cd", "pushd", "popd", "export", "declare", "local", "readonly", "typeset", "unset"}
_ASSIGN_ONLY = re.compile(r"""^(?:[A-Za-z_]\w*=(?:'[^']*'|"(?:[^"\\]|\\.)*"|\S)*\s*)+$""")


def _oc_action(name):
    name = name or "*"
    return OPENCODE_RENAMES.get(name, name)


def _oc_rule(action, resource, effect, source, agent=None):
    return {"action": _oc_action(action), "resource": resource or "*", "effect": effect, "source": source,
            "agent": agent}


def _v1_rules(perm, source, agent=None):
    """The V1 `permission` value: a string for everything, or {key: effect | {pattern: effect}}, key order kept."""
    if isinstance(perm, str):
        return [_oc_rule("*", "*", perm, source, agent)] if perm in ("allow", "ask", "deny") else []
    rules = []
    for action, val in (perm or {}).items() if isinstance(perm, dict) else []:
        if isinstance(val, str):
            rules.append(_oc_rule(action, "*", val, source, agent))
        elif isinstance(val, dict):
            rules += [_oc_rule(action, res, eff, source, agent) for res, eff in val.items() if isinstance(eff, str)]
    return [r for r in rules if r["effect"] in ("allow", "ask", "deny")]


def _v2_rules(perms, source, agent=None):
    """A `permissions` list; also the V1 session shape {permission, pattern, action}."""
    out = []
    for r in perms or [] if isinstance(perms, list) else []:
        if not isinstance(r, dict):
            continue
        if r.get("effect") in ("allow", "ask", "deny"):
            out.append(_oc_rule(r.get("action"), r.get("resource"), r["effect"], source, agent))
        elif r.get("action") in ("allow", "ask", "deny") and "permission" in r:
            out.append(_oc_rule(r.get("permission"), r.get("pattern"), r["action"], source, agent))
    return out


def _tools_rules(tools, source, agent=None):
    return [_oc_rule(t, "*", "allow" if on else "deny", source + " (tools)", agent)
            for t, on in (tools or {}).items() if isinstance(tools, dict) and isinstance(on, bool)]


def _one_ruleset(cfg, source, agent=None):
    """One config document's (or one agent entry's) rules in OpenCode's order: tools, permission, permissions."""
    return (_tools_rules(cfg.get("tools"), source, agent) + _v1_rules(cfg.get("permission"), source, agent)
            + _v2_rules(cfg.get("permissions"), source, agent))


def _opencode_rules(data, source, agents_used):
    """(top-level rules, agent rules) of one config document."""
    agent_rules = []
    for key in ("agents", "agent", "mode"):
        for name, cfg in (data.get(key) or {}).items() if isinstance(data.get(key), dict) else []:
            if isinstance(cfg, dict) and (not agents_used or name in agents_used):
                agent_rules += _one_ruleset(cfg, source, name)
    return _one_ruleset(data, source), agent_rules


def _opencode_files(cwd):
    """Project config files, lowest precedence first: direct files from / down to cwd, then the .opencode ones."""
    dirs, d = [], os.path.abspath(cwd)
    while True:
        dirs.append(d)
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    dirs.reverse()
    direct = [os.path.join(x, n) for x in dirs for n in ("opencode.json", "opencode.jsonc")]
    nested = [os.path.join(x, ".opencode", n) for x in dirs for n in ("opencode.json", "opencode.jsonc")]
    return direct + nested


def opencode(cwd, root, base, start, recorded=None, agents_used=()):
    agents = list(agents_used or []) or ["build"]
    out = {"agent": "opencode", "matched_as": MATCHED_AS["opencode"], "sources": [_source("OpenCode defaults (current docs)", "default", "default")],
           "rules": [_oc_rule(a, r, e, "defaults") for a, r, e in OPENCODE_BASE]
           + [_oc_rule(a, r, e, "built-in agent " + n, n) for n in agents for a, r, e in OPENCODE_AGENT_EXTRAS.get(n, [])],
           "policies": [], "mcp": [], "plugins": [], "notes": []}
    cfg_dir = os.environ.get("OPENCODE_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config"), "opencode")
    loads = [lambda p=os.path.join(cfg_dir, n): _from_disk(p, _label(p), "global", start)
             for n in ("opencode.json", "opencode.jsonc")]
    if os.environ.get("OPENCODE_CONFIG"):
        loads.append(lambda p=os.environ["OPENCODE_CONFIG"]: _from_disk(p, _label(p), "global", start))
    for p in _opencode_files(cwd):
        rel = os.path.relpath(p, cwd)
        inside = root and os.path.abspath(p).startswith(os.path.abspath(root).rstrip("/") + "/")
        loads.append(lambda p=p, rel=rel, inside=inside: _project_file(cwd, rel, base, rel, "project", start)
                     if inside and not rel.startswith("..") else _from_disk(p, _label(p), "project", start))
    if os.environ.get("OPENCODE_CONFIG_CONTENT"):
        loads.append(lambda: (parse_jsonc(os.environ["OPENCODE_CONFIG_CONTENT"]),
                              _source("$OPENCODE_CONFIG_CONTENT", "environment", "changed")))
    managed = "/Library/Application Support/opencode" if sys.platform == "darwin" else "/etc/opencode"
    loads += [lambda p=os.path.join(managed, n): _from_disk(p, p, "managed", start)
              for n in ("opencode.json", "opencode.jsonc")]
    top, per_agent = [], []
    for load in loads:
        data, src = load()
        if not src:
            continue
        out["sources"].append(src)
        if not isinstance(data, dict):
            continue
        t, a = _opencode_rules(data, src["file"], agents_used)
        top, per_agent = top + t, per_agent + a
        out["policies"] += [{"action": p.get("action"), "resource": p.get("resource"), "effect": p.get("effect"),
                             "source": src["file"]} for p in data.get("policies") or [] if isinstance(p, dict)]
        out["mcp"] += [{"name": n, "source": src["file"]} for n in (data.get("mcp") or {})
                       if isinstance(data.get("mcp"), dict)]
        out["plugins"] += [{"name": str(n), "source": src["file"]} for n in data.get("plugin") or []
                           if isinstance(data.get("plugin"), list)]
    out["rules"] += top + per_agent
    if recorded:
        out["sources"].append(_source("session export", "session", "recorded"))
        out["rules"] += _v2_rules(recorded, "session") if isinstance(recorded, list) else _v1_rules(recorded, "session")
    for r in out["rules"]:
        r["broad"] = r["effect"] == "allow" and r["resource"] in ("*", "**") and \
            r["action"] in ("*", "shell", "edit", "webfetch", "external_directory")
    if sys.platform == "darwin":
        out["notes"].append("macOS managed preferences (plist) are not read")
    out["notes"].append("\"always\" approvals saved by OpenCode are not read: an ask may have been allowed by one")
    return out


def _oc_wild(pattern, s, icase=False):
    """OpenCode's Wildcard.match: `*` any text (also `/`), `?` one character, a trailing ` *` optional."""
    pattern, s = (pattern or "").replace("\\", "/"), (s or "").replace("\\", "/")
    rx = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    if rx.endswith(" .*") or rx.endswith("\\ .*"):
        rx = rx[:rx.rindex(".*") - (2 if rx.endswith("\\ .*") else 1)] + "( .*)?"
    return bool(re.match("^(?:%s)$" % rx, s, re.S | (re.I if icase else 0)))


def _oc_eval(rules, action, resource):
    """The last rule matching action + resource, or None (asks)."""
    icase = sys.platform == "darwin" and action in OPENCODE_PATH_ACTIONS
    hit = None
    for r in rules:
        if _oc_wild(r["action"], action) and _oc_wild(r["resource"], resource, icase):
            hit = r
    return hit


def _oc_resources(cmd):
    """(simple commands as OpenCode checks them, opaque?). Each keeps its env prefix and redirections."""
    subs = bash_subcommands(cmd)
    if subs is None:
        return [cmd.strip()], True
    out = []
    for s in subs:
        s = " ".join(s.split())
        words = s.split(None, 1)
        if not words or words[0] in _OC_SKIP or _ASSIGN_ONLY.match(s):
            continue
        if words[0] == "eval":
            return [cmd.strip()], True
        out.append(s)
    return out, False


def _oc_path(target, cwd):
    if not target:
        return target
    full = os.path.normpath(target if os.path.isabs(target) else os.path.join(cwd, target))
    inside = full == cwd.rstrip("/") or full.startswith(cwd.rstrip("/") + "/")
    return os.path.relpath(full, cwd) if inside else full


def _decide_opencode(pol, tool, target, cwd, agent):
    agent = agent or "build"
    rules = [r for r in pol["rules"] if not r.get("agent") or r["agent"] == agent]
    action = _oc_action(tool)
    say = lambda r, via=None: "%s · %s %s · %s%s" % (r["effect"], r["action"], r["resource"], r["source"],
                                                     " · via `%s`" % via if via else "")
    if action == "shell":
        resources, opaque = _oc_resources(target or "")
        if opaque:
            deny = next((r for r in rules if r["effect"] == "deny" and _oc_wild(r["action"], "shell")), None)
            if deny:
                return say(deny) + " · command can't be analysed"
        if not resources:
            return "allow · no shell check (only cd, declarations or assignments)"
    else:
        resources = [_oc_path(target, cwd) if action in OPENCODE_PATH_ACTIONS else (target or "*")]
    results = [(res, _oc_eval(rules, action, res)) for res in resources]
    via = len(resources) > 1
    for effect in ("deny", "ask"):
        for res, r in results:
            if r is None and effect == "ask":
                return "no rule matched (asks)" + (" · via `%s`" % res if via else "")
            if r and r["effect"] == effect:
                return say(r, res if via else None)
    for res in resources:
        for p in pol.get("policies") or []:
            if p.get("action") == "tool.use" and p.get("effect") == "deny" and p.get("resource") \
                    and _oc_wild(p["resource"], "%s:%s" % (action, res)):
                return "deny · managed policy tool.use %s · %s" % (p["resource"], p["source"])
    return say(results[0][1]) + (" · all %d subcommands" % len(results) if via else "")


def decide(pol, tool, target, cwd, agent=None):
    """'<effect> · <rule> · <file>' for the rule that governs this call, or 'no rule matched'."""
    if not pol:
        return None
    if pol["agent"] == "claude-code":
        if tool == "Bash":
            return _decide_bash(pol, target or "", cwd)
        for effect in ("deny", "ask", "allow"):
            for r in pol["rules"]:
                if r["effect"] == effect and _claude_rule_matches(r["rule"], tool, target, cwd, effect, r["source"]):
                    return "%s · %s · %s" % (effect, r["rule"], r["source"])
        return "no rule matched"
    return _decide_opencode(pol, tool, target, cwd, agent)
