---
name: session-wrapup
description: Turn a finished coding-agent session (Claude Code or OpenCode) into a factual HTML wrap-up for comparing agent + model runs on the same ticket.
disable-model-invocation: true
---

# Session wrap-up

Scripts do all extraction and rendering. Your only judgement is labelling (step 4). Read only what a step names: never open the generated `.json`/`.html` files or the session logs, and never write HTML yourself.

The launcher is `bin/wrapup` inside this skill's base directory. If no base directory was given to you, use the first that exists: `~/.claude/skills/session-wrapup`, `~/.config/opencode/skills/session-wrapup`, `~/.agents/skills/session-wrapup`, `.claude/skills/session-wrapup`. Run every command from the repo root. Below, `wrapup` means `<skill dir>/bin/wrapup`.

## 1. Pick the session

**With an argument** other than `all` (a row number, `#214`, a session id, a title or branch fragment): go straight to step 2 with the argument as `<selector>`. If collect exits with "sessions match" or "No session matches", continue below with `wrapup list <argument>`.

**Without one** (or `all`): run `wrapup list` (`--all` for `all`). It prints this repo's sessions from both agents, numbered: ★ rows are on the current branch and come first, then the rest by last activity; a footer says how many more exist.

The user can't see command output, so copy the whole printed table, footer and `note:` lines included, into your message as a code block, unchanged. Then ask which one to wrap up:

- With a question tool (AskUserQuestion, `question`): offer up to 3 rows as options, ★ rows first. Label `#n title`, description `kind · agent · model · branch · last active · duration`. If exactly one ★ row is not marked "(active now)", put it first and mark it "(Recommended)". The user types any other row number via "Other", or `all` to see every session (then list again with `--all` and ask again). "(active now)" means activity in the last 2 minutes; this wrap-up session can be one of them.
- Without one: ask for a row number, or `all`.

The chosen row number is the `<selector>`.

## 2. Collect

Run `wrapup collect <selector>`, adding `--base <rev>` / `--head <rev>` only if the user asked for a specific range. It prints `name:` and a `labels:` line. It replaces any earlier wrap-up of the same session.

## 3. Check labels

- `labels: none needed` → step 5.
- `labels: MISSING -> read <input>, write <answer>` → step 4.

## 4. Label

Read the input file: it is your only source, not your memory of any session. Each line is a pair: an id, the agent's question (if any) and the user's text. A first line `kind? first prompt: …` means the session changed no files and ran no tests, and you also pick its kind.

**Type** of each pair: the one subject it is mainly about.

| type | about |
|---|---|
| `scope` | what to include, leave out or do first |
| `requirements` | how the result should behave: edge cases, UX, data, acceptance |
| `design` | how to build it: approach, structure, libraries, data model |
| `context` | facts the agent lacks: environment, credentials, where something lives, conventions |
| `review` | checking a result: "does this look right?", "the button is broken" |
| `go-ahead` | permission to continue or to take an action: proceed, commit, push, delete |

**Direction change**: the agent stated or acted on approach X, and the user's text rejects or replaces it with approach Y. Clarifying details, preferences within the agent's approach, answers to open questions, requests for information and new tasks are not direction changes. A `y` pair (a plain yes) never is one.

**Kind** (only after `kind?`): `idea` (a new direction: brainstorming, weighing options, planning), `investigate` (finding out why something fails or behaves oddly), `question` (explaining or looking something up).

Write the answer file, one line per item, nothing else:

```
labeller <claude-code|opencode> <your model id>
kind investigate
q1 context
q3 design ! Leave the unit tests and Karma as they are.
y1 go-ahead
```

Every pair id gets a line. `!` marks a direction change and is followed by a verbatim quote from that pair's `you:` text. The `kind` line only after `kind?`.

## 5. Render

Run `wrapup render <name>`. If it prints `warning:` lines, fix the answer file and render again. Give the user the printed HTML path. Done when that path exists.
