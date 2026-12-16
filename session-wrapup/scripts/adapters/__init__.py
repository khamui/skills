"""Agent adapters turn one agent's session log into a normalized Session dict.

Normalized Session:
  agent, agent_version, session_id, source, cwd, branch, model, provider,
  resumed (bool), first_prompt,
  events: ordered list, each with "kind" and "ts" (unix seconds):
    user        text, command (bool)
    interrupt
    assistant   text
    tool        name, input, output, exit_code, is_error, end_ts,
                denied (bool), deny_reason
    question    questions [{question, options}], answers {question: answer},
                rejected (bool), end_ts
    request     model, input, output, cache_read, cache_write, cost (or None)
    compaction  trigger ("auto", "manual" or None when the log doesn't say)
  subagents: [{name, model, requests: [request...], tool_calls}]
"""
