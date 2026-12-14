"""The model's only step, kept small: a compact input to label, a compact answer turned into labels.json.

Input  <name>.label.txt   one line per pair, clipped, no agent replies or timestamps:
    kind? first prompt: "…"                     (only when the Session changed nothing)
    q1 · agent: "…" · you: "…"
    q2 · you: "…"
Answer <name>.labels.txt  written by the model:
    labeller claude-code claude-opus-5-5
    kind investigate
    q1 context
    q2 design ! <verbatim quote from your text>   ("!" marks a direction change)
"""
import re

from analyze import QUESTION_TYPES, _clip
from category import LABELLED

AGENT_CHARS, USER_CHARS, PROMPT_CHARS = 250, 300, 300
_LINE = re.compile(r"^([qy]\d+)\s+(%s)(?:\s+!\s*(.*))?$" % "|".join(re.escape(t) for t in QUESTION_TYPES))


def _q(text, n):
    return '"%s"' % _clip(text or "", n).replace('"', "'")


def input_text(pairs, first_prompt=None):
    """The labelling input, or None when there is nothing to label."""
    lines = []
    if first_prompt is not None:
        lines.append("kind? first prompt: %s" % _q(first_prompt, PROMPT_CHARS))
    for p in pairs:
        parts = [p["id"]]
        if p.get("agent"):
            parts.append("agent: " + _q(p["agent"], AGENT_CHARS))
        parts.append("you: " + _q(p["user"], USER_CHARS))
        lines.append(" · ".join(parts))
    return "\n".join(lines) + "\n" if lines else None


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").replace('"', "'")).strip().lower()


def parse(text, pairs):
    """(labels dict as in labels.json, warnings) from the model's compact answer."""
    users = {p["id"]: p["user"] for p in pairs}
    out, warnings = {"labeller": {}, "labels": []}, []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("labeller "):
            parts = line.split(None, 2)
            out["labeller"] = {"agent": parts[1] if len(parts) > 1 else "?",
                               "model": parts[2] if len(parts) > 2 else "?"}
            continue
        if line.startswith("kind "):
            k = line.split(None, 1)[1].strip()
            if k in LABELLED:
                out["kind"] = k
            else:
                warnings.append("unknown kind %r" % k)
            continue
        m = _LINE.match(line)
        if not m or m.group(1) not in users:
            warnings.append("ignored line: %s" % line[:80])
            continue
        label = {"id": m.group(1), "type": m.group(2), "direction_change": m.group(3) is not None}
        if m.group(3) is not None:
            evidence = m.group(3).strip().strip('"')
            label["evidence"] = evidence
            if not evidence or _norm(evidence) not in _norm(users[m.group(1)]):
                warnings.append("%s: evidence is not a quote from your text" % m.group(1))
        out["labels"].append(label)
    missing = [p["id"] for p in pairs if p["id"] not in {l["id"] for l in out["labels"]}]
    if missing:
        warnings.append("not labelled: %s" % ", ".join(missing))
    return out, warnings
