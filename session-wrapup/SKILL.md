---
name: session-wrapup
description: Turn a finished coding-agent session (Claude Code or OpenCode) into a factual HTML wrap-up for comparing agent + model runs on the same ticket.
disable-model-invocation: true
---

# Session wrap-up

Scripts do all extraction and rendering. Your only judgement is labelling **direction changes** (step 4). Never write or edit HTML yourself, and never edit the generated JSON.

The launcher is `bin/wrapup` inside this skill's base directory. If no base directory was given to you, use the first that exists: `~/.claude/skills/session-wrapup`, `~/.config/opencode/skills/session-wrapup`, `~/.agents/skills/session-wrapup`, `.claude/skills/session-wrapup`. Run every command from the repo root. Below, `wrapup` means `<skill dir>/bin/wrapup`.

## 1. Pick the session

If the user passed an argument (`last`, `#214`, a branch fragment, a session id), use it as `<selector>` and go to step 2.

Otherwise run `wrapup list`. It prints the 10 newest sessions of this repo, numbered, newest first. Ask which one to wrap up:

- With a question tool (AskUserQuestion, `question`): offer rows 1–3 as options (label `#n branch`, description = start · duration · agent · model · first prompt). The user types any other row number via "Other".
- Without one: show the table and ask for a number.

The chosen number is the `<selector>`.

## 2. Collect

Run `wrapup collect <selector>`, adding `--base <rev>` / `--head <rev>` only if the user asked for a specific range. It prints `name:`, the files it wrote, and a `labels:` line.

If it exits with a message about the range (e.g. the branch has no commits beyond the default branch), show the message and ask the user for `--base`.

## 3. Check labels

- `labels: none needed` or `labels: already exist` → go to step 5. Existing labels are final.
- `labels: MISSING` → step 4.

## 4. Label direction changes

Read `.session-wrapups/<name>.pairs.json`: this file is your only source, not your memory of any session. Each pair has an `id`, a `kind`, the `agent` text (the agent's question, or null), the `user` text and, for interjections, the `agent_reply`.

A **direction change** is when the agent stated or acted on approach X, and the user's reply rejects or replaces it with approach Y. Clarifying details, preferences within the agent's approach, and answers to open questions are not direction changes. An interjection that only asks for information or adds a new task is not one either.

Write `.session-wrapups/<name>.labels.json` with every pair id labelled:

```json
{"labeller": {"agent": "<claude-code|opencode>", "model": "<your model id>"},
 "labels": [
   {"id": "q1", "direction_change": false},
   {"id": "q3", "direction_change": true, "evidence": "Leave the unit tests and Karma as they are."}
 ]}
```

`evidence` is required when `direction_change` is true and must be a verbatim quote from that pair's `user` text.

## 5. Render

Run `wrapup render <name>` and give the user the printed HTML path. Done when that path exists.
