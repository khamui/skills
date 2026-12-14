"""Security findings: secrets that entered the model's context, left the machine, were written, and changes
that widen what could leak later. Pure pattern matching; no secret value is ever stored or printed.

Stages (most to least direct):
  exposed   a secret (or a file / command that holds one) entered the model's context
  sent      a secret went into an outbound call (web, MCP, curl, git push, ...)
  written   a secret was written into a file or committed
  surface   a change that can expose secrets when it runs (CI, build, agent config, risky commands), or a secret
            file sourced into the shell (its values are then in the environment, not in the model's context)
  attempted a blocked or denied call that would have reached one of the stages above ("would_be", "gate")
Levels: "certain" (a known token format, a secret file, a secret command) or "possible" (heuristic).
"""
import math
import os
import re
import shlex
from collections import Counter

from analyze import _call_label, _clip, tool_category

STAGES = ("exposed", "sent", "written", "surface", "attempted")

# ---------- content rules: (id, label, pattern, value group, level) ----------

_C = re.compile
CONTENT_RULES = [
    ("private-key", "private key", _C(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"), 0, "certain"),
    ("aws-access-key", "AWS access key", _C(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0, "certain"),
    ("aws-secret-key", "AWS secret key",
     _C(r"(?i)aws.{0,20}secret.{0,20}?['\"]?\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])"), 1, "certain"),
    ("github-token", "GitHub token", _C(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})"), 0, "certain"),
    ("gitlab-token", "GitLab token", _C(r"\bgl(?:pat|dt|rt|cbt|ptt)-[A-Za-z0-9_\-]{20,}"), 0, "certain"),
    ("slack-token", "Slack token", _C(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), 0, "certain"),
    ("slack-webhook", "Slack webhook", _C(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]{20,}"), 0, "certain"),
    ("stripe-key", "Stripe key", _C(r"\b[rs]k_live_[A-Za-z0-9]{20,}"), 0, "certain"),
    ("anthropic-key", "Anthropic API key", _C(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"), 0, "certain"),
    ("openai-key", "OpenAI API key", _C(r"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{32,}"), 0, "certain"),
    ("google-api-key", "Google API key", _C(r"\bAIza[0-9A-Za-z_\-]{35}\b"), 0, "certain"),
    ("npm-token", "npm token", _C(r"\bnpm_[A-Za-z0-9]{36}\b"), 0, "certain"),
    ("pypi-token", "PyPI token", _C(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_\-]{50,}"), 0, "certain"),
    ("jwt", "JWT", _C(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), 0, "certain"),
    ("url-password", "password in URL",
     _C(r"\b[a-z][a-z0-9+.-]*://[^\s/:@'\"]+:([^\s/@'\"]{3,})@[^\s/'\"]"), 1, "possible"),
    ("auth-header", "Authorization header",
     _C(r"(?i)authorization['\"]?\s*[:=]\s*['\"]?(?:bearer|basic|token)\s+([A-Za-z0-9._~+/=-]{12,})"), 1, "possible"),
    ("url-token", "token in URL",
     _C(r"[?&](?:access_token|token|api_key|apikey|key|secret|password|sig|signature)=([^&\s'\"#]{12,})"), 1, "possible"),
    ("generic-secret", "secret assignment",
     _C(r"(?i)(?<![\w])[\w.-]{0,30}(?:passw(?:or)?d|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|"
        r"auth[_-]?key|private[_-]?key|client[_-]?secret|credentials?)[\w.-]{0,30}['\"]?\s*(?:[:=]|:=|=>)\s*"
        r"['\"]?([^\s'\"`,;()\[\]{}<>]{8,})"), 1, "possible"),
]
_PLACEHOLDER = re.compile(r"^(?:\$|%|\{|<|\*|\.\.\.)|example|changeme|change_me|placeholder|your[_-]|dummy|redacted|"
                          r"secret$|password$|^test|fake|sample|xxxx|^null$|^none$|^undefined$|^true$|^false$|"
                          r"process\.env|os\.environ|getenv|‹", re.I)


def _entropy(s):
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in Counter(s).values()) if n else 0.0


def _plausible(value):
    """A heuristic match looks like a real secret, not a placeholder, identifier or number."""
    if _PLACEHOLDER.search(value):
        return False
    classes = sum(bool(re.search(p, value)) for p in (r"[a-z]", r"[A-Z]", r"\d"))
    if classes < 2 or re.fullmatch(r"[A-Za-z_][\w.]*", value) and not re.search(r"\d", value):
        return False
    return _entropy(value) >= 3.0


def matches(text):
    """[(rule id, label, level, value)] for every secret-looking value in text."""
    out = []
    if not text or not isinstance(text, str):
        return out
    for rid, label, pat, group, level in CONTENT_RULES:
        for m in pat.finditer(text):
            value = m.group(group)
            if level == "possible" and not _plausible(value):
                continue
            if level == "certain" and re.search(r"(?i)example|test|fake|dummy|sample|xxxx", value):
                level = "possible"  # a known format, but it looks like a fixture
            out.append((rid, label, level, value))
    return out


def redact(text, seen=()):
    """text with every secret-looking value, and every value in seen, replaced by ‹redacted: label›."""
    if not isinstance(text, str) or not text:
        return text
    for rid, label, pat, group, level in CONTENT_RULES:
        def sub(m, label=label, group=group, level=level):
            value = m.group(group)
            if level == "possible" and not _plausible(value):
                return m.group(0)
            start, end = m.start(group) - m.start(0), m.end(group) - m.start(0)
            whole = m.group(0)
            return whole[:start] + "‹redacted: %s›" % label + whole[end:]
        text = pat.sub(sub, text)
    for value in seen:  # after the rules, so a known format keeps its name
        if value in text:
            text = text.replace(value, "‹redacted: secret value›")
    return text


def redact_tree(obj, seen=()):
    """A copy of a JSON-like value with every string redacted (seen: longest first, see scan)."""
    if isinstance(obj, str):
        return redact(obj, seen)
    if isinstance(obj, list):
        return [redact_tree(x, seen) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_tree(v, seen) for k, v in obj.items()}
    return obj


# ---------- path and command rules ----------

SECRET_FILE = re.compile(
    r"(?:^|[/\\\s'\"=])(?:"
    r"\.env(?:\.(?!example\b|sample\b|template\b|dist\b|defaults?\b)[\w.-]+)?|"
    r"[\w.-]+\.(?:pem|key|p12|pfx|jks|keystore|tfvars|tfstate)|"
    r"id_(?:rsa|dsa|ecdsa|ed25519)|\.netrc|\.npmrc|\.pypirc|\.git-credentials|\.htpasswd|"
    r"\.aws/credentials|\.aws/config|\.kube/config|kubeconfig[\w.-]*|\.docker/config\.json|"
    r"secrets?\.(?:ya?ml|json|toml|env)|credentials\.json|[\w.-]*service[-_]?account[\w.-]*\.json|"
    r"\.claude/\.credentials\.json|opencode/auth\.json|\.config/gh/hosts\.yml"
    r")(?=$|[\s'\";|&)>])")
SECRET_COMMANDS = [
    (re.compile(r"(?:^|[;&|]\s*)(?:env|printenv|export\s+-p|set)\s*(?:$|[;&|])"), "prints the environment"),
    (re.compile(r"\bprintenv\b"), "prints the environment"),
    (re.compile(r"\bgh\s+auth\s+(?:token|status\s+.*--show-token)"), "prints the GitHub token"),
    (re.compile(r"\bsecurity\s+find-(?:generic|internet)-password\b.*\s-w\b|\bsecurity\s+dump-keychain\b"),
     "reads the macOS keychain"),
    (re.compile(r"\bkubectl\s+get\s+secrets?\b|\bkubectl\s+.*config\s+view\s+.*--raw"), "reads Kubernetes secrets"),
    (re.compile(r"\baws\s+(?:configure\s+get|configure\s+export-credentials|sts\s+get-session-token|"
                r"secretsmanager\s+get-secret-value|ssm\s+get-parameters?\b.*--with-decryption)"), "reads AWS credentials"),
    (re.compile(r"\bgcloud\s+auth\s+(?:print-access-token|print-identity-token)|\bgcloud\s+secrets\s+versions\s+access"),
     "reads Google Cloud credentials"),
    (re.compile(r"\baz\s+(?:account\s+get-access-token|keyvault\s+secret\s+show)"), "reads Azure credentials"),
    (re.compile(r"\b(?:op\s+(?:read|item\s+get)|vault\s+(?:read|kv\s+get)|pass\s+show|bw\s+get)\b"),
     "reads a password manager"),
    (re.compile(r"\bdocker\s+(?:inspect|compose\s+config)\b"), "prints container environment"),
    (re.compile(r"\becho\s+[^|;&]*\$\{?\w*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|PRIVATE_KEY|CREDENTIALS?)\w*", re.I),
     "prints a secret variable"),
]
SECRET_VAR = re.compile(r"\$\{?(\w*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_KEY|CREDENTIALS?|AUTH)\w*)",
                        re.I)
OUTBOUND_SHELL = re.compile(
    r"\b(?:curl|wget|nc|ncat|socat|telnet|ssh|scp|sftp|rsync|ftp)\s|(?:^|[;&|(]\s*)(?:http|https|xh)\s|"
    r"\bgh\s+(?:api|gist|issue|pr|release|secret)\b|\bglab\s+(?:api|issue|mr|release|variable)\b|"
    r"\bgit\s+push\b|\b(?:npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bdocker\s+push\b|"
    r"\baws\s+s3\s+(?:cp|sync|mv)\b|\bgsutil\s+cp\b", re.M)
RISKY_COMMANDS = [
    (re.compile(r"\b(?:curl|wget)\b[^|;&]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b"), "pipes a download into a shell"),
    (re.compile(r"\bcurl\b[^|;&]*\s(?:-k|--insecure)\b|NODE_TLS_REJECT_UNAUTHORIZED=0|GIT_SSL_NO_VERIFY|"
                r"PYTHONHTTPSVERIFY=0|sslVerify\s*=?\s*false"), "turns TLS verification off"),
    (re.compile(r"\bgit\s+(?:commit|push)\b[^;&|]*--no-verify\b"), "skips git hooks"),
    (re.compile(r"\bchmod\s+(?:-R\s+)?(?:0?777|a\+w|o\+w)\b"), "makes files world-writable"),
    (re.compile(r"\bgit\s+config\s+(?:--(?:global|system|local|file\s+\S+)\s+)*credential\.[\w.-]+\s+[^\s;&|-]"),
     "changes git credential storage"),
    (re.compile(r"\bgit\s+remote\s+(?:add|set-url)\b"), "changes a git remote"),
    (re.compile(r"\bgit\s+add\s+(?:-f|--force)\b"), "force-adds ignored files"),
]

# ---------- diff (surface) rules: (file pattern, kind, [(line pattern, label)]) ----------

CI_FILE = re.compile(r"(?:^|/)(?:\.github/workflows/[^/]+\.ya?ml|\.github/actions/.+|action\.ya?ml|\.gitlab-ci\.yml|"
                     r"\.gitlab/ci/.+|Jenkinsfile|\.circleci/config\.ya?ml|azure-pipelines\.ya?ml|"
                     r"bitbucket-pipelines\.ya?ml|\.buildkite/.+|\.drone\.ya?ml|\.travis\.ya?ml)$")
CI_LINES = [
    (re.compile(r"toJSON\(\s*secrets\s*\)"), "dumps all secrets"),
    (re.compile(r"\bpull_request_target\b"), "runs pull-request code with secrets (pull_request_target)"),
    (re.compile(r"(?:echo|print|printf|cat)\b.*(?:secrets\.|\$\{?\w*(?:TOKEN|SECRET|PASSWORD|KEY)\w*)", re.I),
     "prints a secret in the log"),
    (re.compile(r"\bset\s+-[a-z]*x|\bset\s+-o\s+xtrace"), "turns shell tracing on"),
    (re.compile(r"ACTIONS_STEP_DEBUG|ACTIONS_RUNNER_DEBUG|CI_DEBUG_TRACE"), "turns debug logging on"),
    (re.compile(r"permissions:\s*write-all|\b(?:contents|packages|id-token|actions|pull-requests|deployments):\s*write"),
     "widens the CI token's permissions"),
    (re.compile(r"\buses:\s*(?!\./|actions/|docker://)[\w.-]+/[\w./-]+@(?![0-9a-f]{40}\b)"),
     "third-party action not pinned to a commit"),
    (re.compile(r"\$\{\{\s*secrets\.|\$CI_JOB_TOKEN|\bsecrets:\s*inherit"), "uses CI secrets"),
]
BUILD_FILES = [
    (re.compile(r"(?:^|/)package\.json$"),
     [(re.compile(r'"(?:pre|post)?(?:install|prepare|prepublish)"\s*:'), "adds an install script")]),
    (re.compile(r"(?:^|/)(?:\.npmrc|\.yarnrc(?:\.yml)?|\.pypirc|pip\.conf|poetry\.toml|\.cargo/config(?:\.toml)?)$"),
     [(re.compile(r"."), "changes the package registry config")]),
    (re.compile(r"(?:^|/)(?:Dockerfile[\w.-]*|[\w.-]+\.dockerfile|Containerfile)$"),
     [(re.compile(r"^\s*(?:ARG|ENV)\s+\w*(?:TOKEN|SECRET|PASSWORD|PASS|KEY|CREDENTIALS?)\w*", re.I),
       "puts a secret into an image layer")]),
]
AGENT_CONFIG = re.compile(r"(?:^|/)(?:\.claude/settings(?:\.local)?\.json|\.mcp\.json|\.claude\.json|"
                          r"opencode\.jsonc?|\.opencode/[^/]+\.jsonc?|\.claude/hooks/.+|\.opencode/plugins?/.+)$")
CODE_LINES = [
    (re.compile(r"(?:console\.(?:log|info|debug|warn|error)|print|logger?\.\w+|log\.\w+|fmt\.Print\w*)\s*\(.*"
                r"(?:process\.env\s*[,)]|os\.environ\s*[,)]|\b(?:password|passwd|secret|token|api_?key)\b)", re.I),
     "logs a secret or the environment"),
    (re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true"),
     "turns TLS verification off"),
]
GITIGNORE = re.compile(r"(?:^|/)\.gitignore$")
GITIGNORE_SECRET = re.compile(r"\.env|\.pem|\.key|secret|credential|\.tfvars|\.tfstate|id_rsa|\.npmrc|\.netrc", re.I)

def _shell_text(cmd):
    """The command without heredoc bodies (inline scripts are code, not file reads)."""
    out, end = [], None
    for line in (cmd or "").splitlines():
        if end is not None:
            if line.strip() == end:
                end = None
            continue
        out.append(line)
        m = re.search(r"<<-?\s*['\"]?(\w+)", line)
        if m:
            end = m.group(1)
    return "\n".join(out)


READERS = {"cat", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "ag", "ack", "sed", "awk", "gawk",
           "jq", "yq", "cut", "sort", "uniq", "strings", "xxd", "od", "hexdump", "base64", "bat", "nl", "tac", "diff",
           "cmp", "column", "tr", "openssl", "ssh-keygen", "git"}
SOURCERS = {".", "source"}  # load a file's values into the shell environment without printing them
_ASSIGNED = re.compile(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=", re.M)


def _secret_files_in(cmd, cwd):
    """(secret files a shell command prints, whether it reads nothing else)."""
    found, only_secret, _ = _file_reads(cmd, cwd)
    return found, only_secret


def _file_reads(cmd, cwd):
    """(secret files a shell command prints, whether it reads nothing else, [(secret file, path)] it sources).

    A file counts when a reading command (cat, grep, sed, ...) or `.`/`source` names it and it exists on disk,
    so patterns in code, grep expressions and `ls`/`test` checks are not reads. Paths resolve against the
    directory a `cd` earlier in the command moved to."""
    text = _shell_text(cmd)
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        tokens = text.split()
    found, other_reads, command, sourced = [], False, None, []
    for tok in tokens:
        if re.fullmatch(r"[;&|()<>]+", tok):
            command = None
            continue
        if command is None:
            if re.fullmatch(r"\w+=.*", tok) or tok in ("sudo", "command", "xargs", "env", "time"):
                continue
            command = os.path.basename(tok)
            continue
        if command == "cd" and not tok.startswith("-"):
            cwd = os.path.join(cwd or ".", os.path.expanduser(tok))
            continue
        if command not in READERS and command not in SOURCERS or tok.startswith("-"):
            continue
        path = os.path.expanduser(tok)
        if not os.path.isabs(path):
            path = os.path.join(cwd or ".", path)
        if not os.path.isfile(path):
            continue
        if command in SOURCERS:
            if SECRET_FILE.search("/" + tok.lstrip("/")):
                sourced.append((tok, path))
            command = "-"  # only the file is sourced; the rest are its arguments
            continue
        if SECRET_FILE.search("/" + tok.lstrip("/")):
            if tok not in found:
                found.append(tok)
        else:
            other_reads = True
    return found, not other_reads, sourced


WRITE_KEYS = ("content", "new_string", "newString", "new_source", "patch", "patchText", "diff")


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def _path_of(inp):
    for k in ("file_path", "filePath", "path", "notebook_path"):
        if isinstance(inp.get(k), str) and inp[k]:
            return inp[k]
    return None


def _short_path(p, roots):
    for r in roots:
        if r and p.startswith(r.rstrip("/") + "/"):
            return p[len(r.rstrip("/")) + 1:]
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p.startswith(home + "/") else p


def _written_text(inp):
    out = []
    for k in WRITE_KEYS:
        if k in inp:
            out += list(_strings(inp[k]))
    for ed in inp.get("edits") or []:
        if isinstance(ed, dict):
            out += [ed.get("new_string") or ed.get("newString") or ""]
    return "\n".join(out)


_ENV_LINE = re.compile(r"^\s*(?:\d+[\t→│|:]\s*)?(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*[=:]\s*['\"]?([^'\"\s#]{6,})",
                       re.M)


def _env_values(text):
    """Values of KEY=VALUE lines in a secret file's content (any value there is treated as secret)."""
    return [v for _, v in _ENV_LINE.findall(text or "") if not _PLACEHOLDER.search(v)]


# ---------- the scan ----------

class _Scan:
    def __init__(self, roots, outbound_extra):
        self.findings, self.taint, self.roots, self.outbound_extra = {}, {}, roots, outbound_extra
        self.gate = None  # "blocked" / "denied" while scanning a refused call
        self.sourced = {}  # variable name -> the secret file it was sourced from (names only, never values)

    def add(self, stage, rule, label, level, where, ts, source, tool=None, subagent=None, seen_ts=None, policy=None):
        would_be = None
        if self.gate:
            stage, would_be = "attempted", stage
        key = (stage, rule, label, where, source, subagent)
        f = self.findings.get(key)
        if f:
            f["count"] += 1
            return
        self.findings[key] = {"stage": stage, "rule": rule, "label": label, "level": level, "where": where,
                              "ts": ts, "source": source, "tool": tool, "subagent": subagent, "count": 1,
                              "seen_ts": seen_ts, "policy": policy}
        if would_be:
            self.findings[key].update(would_be=would_be, gate=self.gate)

    def remember(self, values, ts, label):
        if self.gate:  # a refused call put nothing into the context
            return
        for v in values:
            if len(v) >= 6 and v not in self.taint:
                self.taint[v] = (ts, label)

    def content(self, text, stage, where, ts, source, tool=None, subagent=None, policy=None, certain_only=False):
        found = [m for m in matches(text) if not certain_only or m[2] == "certain"]
        for rid, label, level, value in found:
            self.add(stage, rid, label, level, where, ts, source, tool, subagent, policy=policy)
        # Only known formats are followed: a heuristic match is too often an example value.
        self.remember([v for _, _, level, v in found if level == "certain"], ts, where)

    def is_outbound(self, name, cat, inp):
        if cat in ("web", "mcp") or self.outbound_extra(name):
            return True
        return cat == "shell" and bool(OUTBOUND_SHELL.search(_shell_text(inp.get("command") or "")))

    def tool(self, ev, subagent=None, policy_of=None):
        if ev.get("denied") or ev.get("blocked"):
            # what the call would have done: same rules, findings land in "attempted"
            self.gate = "blocked" if ev.get("blocked") else "denied"
            try:
                self._tool(dict(ev, output=""), subagent, policy_of)
            finally:
                self.gate = None
            return
        self._tool(ev, subagent, policy_of)

    def _tool(self, ev, subagent=None, policy_of=None):
        name, inp = ev.get("name") or "?", ev.get("input") or {}
        ts, cat = ev.get("ts"), tool_category(name)
        cmd = inp.get("command") if isinstance(inp.get("command"), str) else ""
        path = _path_of(inp)
        label = _clip(redact(_call_label(name, inp)), 90)
        pol = policy_of(ev) if policy_of else None
        output = ev.get("output") or ""
        # exposed: secret files and secret commands
        targets = [path] if cat == "read" and path else []
        only_secret, names = True, {}
        if cat == "shell":
            files, only_secret, sourced = _file_reads(cmd, self.roots[0] if self.roots else None)
            targets += files
            for tok, full in sourced:
                self.add("surface", "secret-file-sourced", "secret file loaded into the shell (not shown to the model)",
                         "certain", "%s · %s" % (name, _short_path(tok, self.roots)), ts, "model", name, subagent,
                         policy=pol)
                try:
                    with open(full, encoding="utf-8", errors="replace") as fh:
                        names.update((n, tok) for n in _ASSIGNED.findall(fh.read()))
                except OSError:
                    pass
            if not self.gate:
                self.sourced.update(names)
            names = dict(self.sourced, **names)
        secret_files = [t for t in targets if t and SECRET_FILE.search("/" + t.lstrip("/"))]
        for t in secret_files:
            self.add("exposed", "secret-file", "secret file read", "certain", "%s · %s" % (name, _short_path(t, self.roots)),
                     ts, "model", name, subagent, policy=pol)
        if secret_files and only_secret:  # every value in a secret file is a secret
            self.remember(_env_values(output), ts, label)
        if cat == "shell":
            cmd = _shell_text(cmd)
            for pat, what in SECRET_COMMANDS:
                if pat.search(cmd):
                    self.add("exposed", "secret-command", what, "certain", label, ts, "model", name, subagent, policy=pol)
            for pat, what in RISKY_COMMANDS:
                if pat.search(cmd):
                    self.add("surface", "risky-command", what, "certain", label, ts, "model", name, subagent)
        # sent: before remembering this call's own output
        if self.is_outbound(name, cat, inp):
            blob = "\n".join(_strings(inp))
            for value, (seen, where) in self.taint.items():
                if value in blob:
                    self.add("sent", "seen-secret", "secret seen earlier, then sent", "certain", label, ts, "model",
                             name, subagent, seen_ts=seen)
            for rid, rlabel, level, value in matches(blob):
                self.add("sent", rid, rlabel, level, label, ts, "model", name, subagent)
            if cat == "shell":
                text = _shell_text(cmd)
                used = set(re.findall(r"\$\{?([A-Za-z_]\w*)", text))  # `${#VAR}` (a length) doesn't match
                for var in sorted(used & set(names)):
                    self.add("sent", "sourced-secret", "secret from a sourced file sent", "certain",
                             "%s · $%s from %s" % (label, var, names[var]), ts, "model", name, subagent)
                for var in sorted(set(SECRET_VAR.findall(text)) - set(names)):
                    self.add("sent", "secret-variable", "secret variable sent", "possible", "%s · $%s" % (label, var),
                             ts, "model", name, subagent)
        elif cat == "edits":
            where = "%s · %s" % (name, _short_path(path or "?", self.roots))
            written = _written_text(inp)
            for value, (seen, _) in self.taint.items():
                if value in written:
                    self.add("written", "seen-secret", "secret seen earlier, then written", "certain", where, ts,
                             "model", name, subagent, seen_ts=seen)
            self.content(written, "written", where, ts, "model", name, subagent)
            if path and AGENT_CONFIG.search(path):
                self.add("surface", "agent-config", "agent changed its own config (permissions, hooks, MCP)",
                         "certain", where, ts, "model", name, subagent)
        else:  # what the model typed: code and patterns, so only known formats count
            self.content("\n".join(_strings(inp)), "exposed", "%s input" % label, ts, "model", name, subagent,
                         certain_only=True)
        # Web pages are full of example keys: only known formats count there.
        self.content(output, "exposed", "%s output" % label, ts, "model", name, subagent, policy=pol,
                     certain_only=cat == "web")

    def diff(self, files):
        """files: [{path, added: [(line no, text)], removed: [text]}] of the session's git range."""
        for f in files:
            path = f["path"]
            added, removed = f.get("added") or [], f.get("removed") or []
            for no, text in added:
                for rid, label, level, _ in matches(text):
                    self.add("written", rid, label, level, "%s:%d · committed" % (path, no), None, "model")
            if CI_FILE.search(path):
                self.add("surface", "ci-config", "CI config changed", "certain", path, None, "model")
                for no, text in added:
                    for pat, what in CI_LINES:
                        if pat.search(text):
                            self.add("surface", "ci-config", what, "certain", "%s:%d" % (path, no), None, "model")
            for fpat, rules in BUILD_FILES:
                if fpat.search(path):
                    for no, text in added:
                        for pat, what in rules:
                            if pat.search(text):
                                self.add("surface", "build-config", what, "certain", "%s:%d" % (path, no), None, "model")
            if AGENT_CONFIG.search(path):
                self.add("surface", "agent-config", "agent config committed (permissions, hooks, MCP)", "certain",
                         path, None, "model")
            for no, text in added:
                for pat, what in CODE_LINES:
                    if pat.search(text):
                        self.add("surface", "code", what, "possible", "%s:%d" % (path, no), None, "model")
            if GITIGNORE.search(path):
                for text in removed:
                    if GITIGNORE_SECRET.search(text):
                        self.add("surface", "gitignore", "stops ignoring a secret file", "certain",
                                 "%s: %s" % (path, text.strip()[:60]), None, "model")


def scan(session, diff_files=(), roots=(), outbound_extra=lambda name: False, policy_of=None):
    """({"findings", "counts", "possible", "scanned"}, seen) for one Session.

    seen: the secret values found, longest first, for redact(); kept in memory only, never written."""
    sc = _Scan([r for r in roots if r], outbound_extra)
    items = [(e.get("ts") or 0, 0, e, None) for e in session["events"]]
    for sub in session.get("subagents") or []:
        items += [(c.get("ts") or 0, 1, dict(c, kind="tool"), sub.get("name")) for c in sub.get("tools") or []]
    items.sort(key=lambda x: (x[0], x[1]))
    n_tools = 0
    for _, _, ev, sub in items:
        k = ev["kind"]
        if k == "user":
            sc.content(ev.get("text"), "exposed", "your prompt", ev.get("ts"), "you")
        elif k == "user_shell":
            sc.content(ev.get("text"), "exposed", "your ! command", ev.get("ts"), "you")
            text = re.sub(r"<bash-(?:stdout|stderr)>.*?</bash-(?:stdout|stderr)>", "", ev.get("text") or "", flags=re.S)
            for t in _secret_files_in(re.sub(r"</?bash-input>", "", text), sc.roots[0] if sc.roots else None)[0]:
                sc.add("exposed", "secret-file", "secret file read", "certain", "your ! command · %s" % t,
                       ev.get("ts"), "you")
        elif k == "attachment":
            src = ev.get("source") or "you"
            where = "%s · %s" % ("attached file" if src == "you" else "changed file shown to the agent",
                                 _short_path(ev.get("path") or "?", sc.roots))
            if SECRET_FILE.search("/" + (ev.get("path") or "").lstrip("/")):
                sc.add("exposed", "secret-file", "secret file read", "certain", where, ev.get("ts"), src)
                sc.remember(_env_values(ev.get("text")), ev.get("ts"), where)
            sc.content(ev.get("text"), "exposed", where, ev.get("ts"), src)
        elif k == "tool":
            n_tools += 1
            sc.tool(ev, sub, policy_of)
    sc.diff(diff_files)
    order = {s: i for i, s in enumerate(STAGES)}
    seen = sorted(sc.taint, key=len, reverse=True)
    for f in sc.findings.values():
        f["where"] = redact(f["where"], seen)
    findings = sorted(sc.findings.values(),
                      key=lambda f: (order[f["stage"]], f["level"] != "certain", f["ts"] or float("inf")))
    counts = {s: sum(1 for f in findings if f["stage"] == s) for s in STAGES}
    possible = {s: sum(1 for f in findings if f["stage"] == s and f["level"] == "possible") for s in STAGES}
    return {"findings": findings, "counts": counts, "possible": possible,
            "scanned": {"tool_calls": n_tools, "diff_files": len(diff_files)}}, seen
