"""Git facts for a Run: range, changed files, hunks, commits, dirty state."""
import os
import re

from util import run, try_run

OUT_DIR = ".session-wrapups"
EXCLUDE = ":(exclude)%s" % OUT_DIR
GENERATED = re.compile(
    r"(^|/)(package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|"
    r"Cargo\.lock|poetry\.lock|uv\.lock|Pipfile\.lock|composer\.lock|Gemfile\.lock|go\.sum|"
    r"flake\.lock|packages\.lock\.json)$|\.min\.[a-z]+$")
MAX_DIFF_LINES = 40


def repo_root(cwd="."):
    return run(["git", "rev-parse", "--show-toplevel"], cwd=cwd).strip()


def current_branch(root):
    return (try_run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root) or "").strip()


def worktrees(root):
    """Paths of the repo's other worktrees."""
    out = try_run(["git", "worktree", "list", "--porcelain"], cwd=root) or ""
    paths = [l[len("worktree "):] for l in out.splitlines() if l.startswith("worktree ")]
    return [p for p in paths if os.path.realpath(p) != os.path.realpath(root)]


class BranchHistory:
    """Which branch was checked out at a given time, from the HEAD reflog."""

    def __init__(self, root):
        out = try_run(["git", "reflog", "show", "HEAD", "--date=unix", "--format=%gd|%gs"], cwd=root) or ""
        self.moves = []  # (time, from, to), oldest first
        for line in out.splitlines():
            m = re.match(r"HEAD@\{(\d+)\}\|checkout: moving from (\S+) to (\S+)$", line)
            if m:
                self.moves.append((int(m.group(1)), m.group(2), m.group(3)))
        self.moves.reverse()
        self.current = current_branch(root)

    def at(self, ts):
        if not ts:
            return None
        if not self.moves:
            branch = self.current
        elif ts < self.moves[0][0]:
            branch = self.moves[0][1]  # before the first recorded checkout: the branch it left
        else:
            branch = [to for t, _, to in self.moves if t <= ts][-1]
        return None if branch is None or re.fullmatch(r"[0-9a-f]{7,40}", branch) else branch


def default_branch(root):
    ref = try_run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=root)
    if ref and ref.strip():
        return ref.strip()
    for b in ("main", "master", "trunk", "develop"):
        if try_run(["git", "rev-parse", "--verify", "--quiet", b], cwd=root):
            return b
    return None


def rev(root, ref):
    return run(["git", "rev-parse", "--verify", ref + "^{commit}"], cwd=root).strip()


def resolve_range(root, branch, base=None, head=None):
    """Return (base_sha, head_sha, note). Base = merge-base with the default branch."""
    head_sha = rev(root, head or branch or "HEAD")
    if base:
        return rev(root, base), head_sha, None
    d = default_branch(root)
    if not d:
        raise SystemExit("No default branch found; pass --base <commit>.")
    base_sha = run(["git", "merge-base", d, head_sha], cwd=root).strip()
    note = None
    if base_sha == head_sha:
        note = "branch has no commits beyond %s; pass --base to choose a range" % d
    return base_sha, head_sha, note


def remote_url(root):
    return (try_run(["git", "remote", "get-url", "origin"], cwd=root) or "").strip()


def changed_files(root, base, head):
    """[{path, old_path, status, added, removed, binary}] for base..head."""
    status = {}
    out = run(["git", "diff", "--name-status", "-M", base, head, "--", ".", EXCLUDE], cwd=root)
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        st = parts[0][0]
        path = parts[-1]
        status[path] = (st, parts[1] if st in "RC" and len(parts) > 2 else None)
    files = []
    out = run(["git", "diff", "--numstat", "-M", base, head, "--", ".", EXCLUDE], cwd=root)
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        a, r, path = parts[0], parts[1], parts[2]
        if " => " in path:  # rename: "dir/{old => new}/f" or "old => new"
            m = re.match(r"(.*)\{(.*) => (.*)\}(.*)", path)
            path = (m.group(1) + m.group(3) + m.group(4)).replace("//", "/") if m else path.split(" => ")[1]
        st, old = status.get(path, ("M", None))
        binary = a == "-"
        files.append({"path": path, "old_path": old, "status": st,
                      "added": 0 if binary else int(a), "removed": 0 if binary else int(r),
                      "binary": binary, "generated": bool(GENERATED.search(path))})
    files.sort(key=lambda f: (-(f["added"] + f["removed"]), f["path"]))
    return files


def file_hunks(root, base, head, f, limit=MAX_DIFF_LINES):
    """Diff lines for one file, capped at `limit`. Returns (lines, hidden_count).
    Each line is (kind, text) with kind in hunk|add|del|ctx."""
    if f["binary"] or f["generated"]:
        return [], 0
    paths = [f["path"]] if not f["old_path"] else [f["old_path"], f["path"]]
    out = run(["git", "diff", "-M", "--no-color", base, head, "--"] + paths, cwd=root)
    lines, started = [], False
    for raw in out.splitlines():
        if raw.startswith("@@"):
            started = True
            lines.append(("hunk", raw.split(" @@")[0] + " @@"))
        elif not started:
            continue
        elif raw.startswith("+"):
            lines.append(("add", raw))
        elif raw.startswith("-"):
            lines.append(("del", raw))
        elif raw.startswith("\\"):
            continue
        else:
            lines.append(("ctx", raw))
    hidden = max(0, len(lines) - limit)
    return lines[:limit], hidden


def commits(root, base, head):
    out = run(["git", "log", "--format=%H %ct", base + ".." + head], cwd=root)
    return [{"sha": l.split()[0], "time": int(l.split()[1])} for l in out.splitlines() if l.strip()]


def uncommitted(root):
    out = try_run(["git", "status", "--porcelain", "--", ".", EXCLUDE], cwd=root) or ""
    return len([l for l in out.splitlines() if l.strip()])
