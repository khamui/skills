import json
import os
import re
import subprocess
from datetime import datetime, timezone

_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)?$")


def parse_iso(s):
    """ISO-8601 timestamp -> unix seconds (float). Tolerates Z and any fraction length."""
    m = _TS.match(s.strip())
    if not m:
        raise ValueError("bad timestamp: %r" % s)
    base, frac, tz = m.groups()
    dt = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S")
    tz = tz or "Z"
    if tz == "Z":
        offset = 0
    else:
        sign = 1 if tz[0] == "+" else -1
        hh, mm = tz[1:3], tz[-2:]
        offset = sign * (int(hh) * 3600 + int(mm) * 60)
    secs = dt.replace(tzinfo=timezone.utc).timestamp() - offset
    if frac:
        secs += float("0." + frac)
    return secs


def run(args, cwd=None, check=True, timeout=120, input=None):
    """Run a command, return stdout as text. Raises CalledProcessError when check."""
    p = subprocess.run(
        args, cwd=cwd, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=timeout, universal_newlines=True, encoding="utf-8", errors="replace",
    )
    if check and p.returncode != 0:
        raise subprocess.CalledProcessError(p.returncode, args, p.stdout, p.stderr)
    return p.stdout


def try_run(args, cwd=None, timeout=120):
    """Run a command; return stdout or None on any failure (missing binary, non-zero exit)."""
    try:
        return run(args, cwd=cwd, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def read_jsonc(path):
    """JSON with // and /* */ comments and trailing commas (OpenCode config), or None."""
    try:
        with open(path, encoding="utf-8") as f:
            return parse_jsonc(f.read())
    except OSError:
        return None


def parse_jsonc(text):
    text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", text, flags=re.S)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    try:
        return json.loads(text)
    except ValueError:
        return None


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "session-wrapup")


def local_time(ts, fmt="%H:%M"):
    return datetime.fromtimestamp(ts).strftime(fmt)


def fmt_duration(secs):
    secs = int(round(secs))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "%dh %02dm" % (h, m)
    if m:
        return "%dm %02ds" % (m, s)
    return "%ds" % s


def fmt_tokens(n):
    if n is None:
        return "—"
    if n >= 1_000_000:
        return ("%.2f" % (n / 1_000_000)).rstrip("0").rstrip(".") + "M"
    if n >= 10_000:
        return "%dk" % round(n / 1000)
    if n >= 1000:
        return "%.1fk" % (n / 1000)
    return str(n)
