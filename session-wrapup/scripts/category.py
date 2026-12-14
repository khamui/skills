"""Session kind, from what the session did (or the branch prefix).

Rule, over files the agent changed with its edit tools inside the repo:
  implement  at least one non-doc file changed, or a test command ran
  spec       only doc files changed
  (none)     no file changed and no tests ran: the labelling model picks idea / investigate / question
A branch prefix overrides the rule: feat/ feature/ fix/ impl/ -> implement, spec/ doc/ docs/ -> spec,
idea/ -> idea, investigate/ debug/ -> investigate. Changes made through shell commands are not visible as edits.
"""
import os
import re

KINDS = ("implement", "spec", "idea", "investigate", "question")
LABELLED = ("idea", "investigate", "question")  # kinds of sessions that changed nothing; judged by the labeller
SHORT = {"implement": "impl", "spec": "spec", "idea": "idea", "investigate": "invest", "question": "q&a"}
EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit", "edit", "write", "patch"}
DOC = re.compile(r"\.(md|mdx|markdown|txt|rst|adoc)$|(^|/)(docs?|adr|adrs|specs?)/", re.I)
BRANCH = [(re.compile(r"^(feat|feature|fix|impl)/"), "implement"),
          (re.compile(r"^(spec|docs?)/"), "spec"),
          (re.compile(r"^idea/"), "idea"),
          (re.compile(r"^(investigate|debug)/"), "investigate")]
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)


def edited_paths(name, inp):
    """File paths an edit-tool call changed, as recorded in its input."""
    if name not in EDIT_TOOLS or not isinstance(inp, dict):
        return []
    for key in ("file_path", "filePath", "notebook_path", "path"):
        if isinstance(inp.get(key), str):
            return [inp[key]]
    paths = []
    for key in ("files", "filePaths"):
        if isinstance(inp.get(key), list):
            paths += [p for p in inp[key] if isinstance(p, str)]
    for key in ("patch", "patchText", "input"):
        if isinstance(inp.get(key), str):
            paths += _PATCH_FILE.findall(inp[key])
    return paths


def _in_repo(path, root):
    if not os.path.isabs(path):
        return True
    root = os.path.realpath(root)
    path = os.path.realpath(path)
    return path == root or path.startswith(root + os.sep)


def classify(edits, test_runs, root, branch=None):
    """edits: file paths from edit tools; test_runs: count of test commands."""
    repo = sorted({os.path.relpath(p, root) if os.path.isabs(p) else p
                   for p in edits if root and _in_repo(p, root)})
    docs = [p for p in repo if DOC.search(p)]
    code = [p for p in repo if not DOC.search(p)]
    facts = {"code_files": len(code), "doc_files": len(docs), "test_runs": test_runs}
    for pat, kind in BRANCH:
        if branch and pat.search(branch):
            return dict(facts, kind=kind, source="branch", prefix=pat.search(branch).group(0))
    if code or test_runs:
        kind = "implement"
    elif docs:
        kind = "spec"
    else:
        kind = None  # nothing changed: what it was about is a judgement, see LABELLED
    return dict(facts, kind=kind, source="rule")


def with_label(c, labels):
    """The kind with the labeller's choice filled in for a session that changed nothing."""
    if not c or c.get("kind") or not labels:
        return c
    k = labels.get("kind")
    if k not in LABELLED:
        return c
    lb = labels.get("labeller") or {}
    return dict(c, kind=k, source="label", labeller="%s · %s" % (lb.get("agent", "?"), lb.get("model", "?")))


def explain(c):
    if not c:
        return "kind unknown"
    if c["source"] == "branch":
        return "branch prefix %s" % c["prefix"]
    if c["source"] == "label":
        return "no files edited, no tests; labelled by %s" % c["labeller"]
    parts = []
    if c["code_files"]:
        parts.append("%d code file%s" % (c["code_files"], "" if c["code_files"] == 1 else "s"))
    if c["doc_files"]:
        parts.append("%d doc file%s" % (c["doc_files"], "" if c["doc_files"] == 1 else "s"))
    s = ("edited " + ", ".join(parts)) if parts else "no files edited"
    if c["test_runs"]:
        s += ", ran tests %d×" % c["test_runs"]
    return s
