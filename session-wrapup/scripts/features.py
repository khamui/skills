"""Agent card: features this agent has that the other agent does not, marked used/unused."""
import os

from adapters import opencode
from util import read_json

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data",
                    "agent-features.json")


def _used(feature, tools, agents):
    if any(t in tools for t in feature.get("tools") or []):
        return True
    if feature.get("tool_prefix") and any(t.startswith(feature["tool_prefix"]) for t in tools):
        return True
    if any(a in agents for a in feature.get("agents") or []):
        return True
    if feature.get("mcp") and any(t not in opencode.BUILTIN_TOOLS for t in tools):
        return True
    if feature.get("custom_agents") and any(a not in opencode.BUILTIN_AGENTS for a in agents):
        return True
    return False


def chips(session, path=DATA):
    data = read_json(path, {}) or {}
    agents = data.get("agents") or {}
    mine = agents.get(session["agent"])
    if not mine:
        return {"name": session["agent"], "chips": [], "checked_version": None}
    others = {f["name"] for aid, a in agents.items() if aid != session["agent"]
              for f in a.get("features") or []}
    tools = {e.get("name") for e in session["events"] if e["kind"] == "tool"}
    tools |= {"AskUserQuestion" if session["agent"] == "claude-code" else "question"
              for e in session["events"] if e["kind"] == "question"}
    if session.get("subagents"):
        tools |= {"Agent", "subagent"}
    used_agents = set(session.get("agents_used") or [])
    out = [{"name": f["name"], "used": _used(f, tools, used_agents)}
           for f in mine.get("features") or [] if f["name"] not in others]
    out.sort(key=lambda c: not c["used"])
    return {"name": mine.get("name", session["agent"]), "chips": out,
            "checked_version": (data.get("checked") or {}).get(session["agent"])}
