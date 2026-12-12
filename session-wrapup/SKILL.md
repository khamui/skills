---
name: session-wrapup
description: Turn a finished coding-agent session (Claude Code or OpenCode) into a factual HTML wrap-up for comparing agent + model runs on the same ticket.
disable-model-invocation: true
---

# Session wrap-up

Scripts do all extraction and rendering. Your only judgement is labelling **direction changes** (step 4). Never write or edit HTML yourself, and never edit the generated JSON.

The launcher is `bin/wrapup` inside this skill's base directory. If no base directory was given to you, use the first that exists: `~/.claude/skills/session-wrapup`, `~/.config/opencode/skills/session-wrapup`, `~/.agents/skills/session-wrapup`, `.claude/skills/session-wrapup`. Run every command from the repo root. Below, `wrapup` means `<skill dir>/bin/wrapup`.

## 1. Pick the session

Run `wrapup list`. Add `--all` if the user's argument is `all`; otherwise pass the argument as a filter (`wrapup list <argument>`: `#214`, a title or branch fragment, a session id, or a kind: `impl`, `spec`, `idea`). It prints this repo's sessions from both agents, numbered: ★ rows are on the current branch and come first, then the rest by last activity, and a footer line says how many more exist.

The user can't see command output, so copy the whole printed table, footer and `note:` lines included, into your message as a code block, unchanged. Then ask which one to wrap up:

- With a question tool (AskUserQuestion, `question`): offer up to 3 rows as options, ★ rows first. Label `#n title`, description `kind · agent · model · branch · last active · duration`. If exactly one ★ row is not marked "(active now)", put it first and mark it "(Recommended)". The user types any other row number from the table via "Other", or `all` to see every session (then list again with `--all` and ask again). "(active now)" means the session had activity in the last 2 minutes; this wrap-up session can be one of them.
- Without one: ask for a row number, or `all`.

The chosen row number is the `<selector>`. If the argument matched exactly one row, use it without asking.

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
