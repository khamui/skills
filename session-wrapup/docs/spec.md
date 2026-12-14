# Spec: `session-wrapup` skill

A skill for Claude Code and OpenCode that turns one finished **Session** into a compact, factual HTML **Wrap-up**. Purpose: compare how different agent + model combinations handle the same **Ticket** (e.g. Claude Code + Opus vs. OpenCode + Qwen). Terms in bold are defined in [GLOSSARY.md](../GLOSSARY.md).

Visual target: [reference.html](reference.html), rendered from the synthetic test session (`WRAPUP_REFERENCE=docs/reference.html python3 -m unittest discover tests`). Match its layout and density.

## 1. Principles

- **Facts only.** Show what a log, git or a public list states. Nothing is inferred or guessed: when a value isn't recorded, show "—" or leave it out.
- **Facts first.** Everything except three labels (**Question type**, **Direction change**, and the **Kind** of a Session that changed nothing) comes from git, the session log, local files and models.dev. No scores, verdicts or prose.
- **Minimal tokens.** Scripts do all extraction and rendering. The model only labels **Question pairs**. The model never writes HTML.
- **No secret leaves the scripts.** Every string written (JSON, HTML, the labelling input, `list` output) is redacted: known secret formats and every value seen in a secret file become `‹redacted: …›`. Security findings name rules and places, never values.
- **Run in a new session.** The user starts a fresh session in the repo and runs `/session-wrapup`. The recorded **Session** is never modified.
- **One Wrap-up per Session.** No side-by-side view. The user opens two Wrap-ups.

## 2. User flow

Per **Run**:

1. `git checkout -b T214-opencode-qwen main` (clean tree, same **Base** for every Run).
2. Fresh session with first prompt e.g. `Implement #214`. Work, commit at the end.
3. New session → `/session-wrapup`, or `/session-wrapup <selector>` (a row number, `last`, `#214`, a session id or a title/branch fragment). With a selector the agent runs collect directly and never sees the list; if it matches several sessions or none, collect says only how many (no titles) and the agent falls back to the list.
4. `bin/wrapup list [text]` prints this repo's Sessions from both agents: number, ★ (on the current branch), last active, duration, agent · model, branch, title, short id. Order: current branch first, then last activity, newest first. 15 rows by default; the footer counts the rest (`--all`) and the hidden wrap-up sessions, and `note:` lines report an agent whose sessions couldn't be read. `text` filters on title, first prompt, branch or id.
   - **Discovery**: Claude Code logs from the project folders of the repo root, its subfolders and its git worktrees, confirmed by the `cwd` recorded in the log. OpenCode via `opencode session list --format json` metadata only; the full export happens for the chosen session alone.
   - **Title**: Claude Code `custom-title`, else the latest `ai-title`; OpenCode's session `title`; the first prompt only as a fallback.
   - **Branch**: Claude Code's recorded `gitBranch`; for OpenCode, the branch checked out when the session started, from the git HEAD reflog.
   - **Kind** (`impl` / `spec` / `idea` / `invest` / `q&a`, coloured badge in the report header, the reason in its tooltip): from the files the agent changed with its edit tools inside the repo, and the test commands it ran. Any non-doc file changed or any test run → Implement; only doc files (`.md`, `.mdx`, `.txt`, `.rst`, `.adoc`, or under `docs/`, `adr/`, `spec/`) → Spec. Nothing changed and no tests: that alone doesn't say what the session was about, so the labeller picks Idea / Investigate / Question (the label input starts with `kind?` and the first prompt; the badge says "labelled" and names the labeller). Until then the list shows `—` and the report a dashed "No changes" badge; the list reuses the kind from an existing wrap-up of the session. A branch prefix overrides everything (`feat/`, `feature/`, `fix/`, `impl/` → Implement; `spec/`, `doc/`, `docs/` → Spec; `idea/` → Idea; `investigate/`, `debug/` → Investigate), marked `*` in the list. Files changed through shell commands aren't seen as edits. OpenCode kinds need one export per session, cached in `~/.cache/session-wrapup/opencode/` until the session changes.
   - **Test command**: a command segment (split on `;`, `&&`, `||`, `|`, newlines) that starts a known runner after optional env vars, `time` or `timeout`; e.g. `npx playwright test`, `npm run test:unit`, `pytest`. Mentioning a runner (`grep playwright`) doesn't count.
   - **Hidden**: sessions whose first prompt is `/session-wrapup` (Claude Code) or whose title names the session wrap-up (OpenCode). Rows active in the last 2 minutes are marked "(active now)".
5. The model copies the printed table into its message (command output isn't visible to the user), then asks which one: up to 3 rows as options, ★ first, a single ★ row recommended; "Other" = any row number from the table, or `all` to list every session. `/session-wrapup all` lists every session right away. Agents without a picker ask for a number.
6. `bin/wrapup collect <selector>` writes `.session-wrapups/<name>.json`, `<name>.pairs.json` (for the report) and, when there is something to label, `<name>.label.txt` (for the model). It prints only `name:` and a `labels:` line.
7. The model reads `<name>.label.txt` and writes its answer to `<name>.labels.txt` (section 7).
8. `bin/wrapup render <name>` turns the answer into `<name>.labels.json` (printing `warning:` lines for unknown ids, missing pairs or evidence that isn't a quote) and writes `.session-wrapups/<name>.html`.

`<name>` = `<start date>-<agent>-<first 8 chars of the session id>-<slug>`, e.g. `2026-12-09-claude-878bf2ab-ticket-142-implement` or `2026-12-11-opencode-a1b2c3d4-refactor-order-services` (OpenCode's `ses_` prefix dropped): one name per Session, never shared with another. The slug has at most 3 words: `ticket-<n>-<kind>` when the first prompt references a Ticket, else the first meaningful words of the Session title (custom title, else the agent's title, else the first prompt; filler words like "and", "the" left out). Re-running for the same Session replaces its earlier wrap-up completely, labels included, whatever name it had.

## 3. Layout

```
session-wrapup/
  SKILL.md
  GLOSSARY.md
  bin/wrapup                 # sh launcher: finds python3/python >= 3.9
  scripts/
    wrapup.py                # CLI entry: list | collect | render
    adapters/claude_code.py
    adapters/opencode.py
    ...
  data/agent-features.json   # curated by hand, never auto-updated
  template.html
  tests/                     # unittest, synthetic fixtures only
  docs/
```

Runtime: Python 3.9+ standard library only ([ADR 0001](adr/0001-python-stdlib-runtime.md)). External commands: `git`; optionally `gh`, `glab`, `opencode`. Writable state lives in `~/.cache/session-wrapup/` only, because the skill folder may be read-only.

## 4. Data sources

| Data | Source |
|---|---|
| Claude Code sessions | `~/.claude/projects/<cwd with / and . replaced by ->/<uuid>.jsonl`; subagents in `<uuid>/subagents/agent-*.jsonl`. Assistant lines carry `message.model`, `message.usage`, `version`, `gitBranch`, `timestamp`. Compactions = `compact_boundary` events. |
| OpenCode sessions | Only via `opencode session list` / `opencode session export <id>` (JSON). Never parse its storage directly. The adapter reads both export shapes: v1 `{info, parts}` messages and v2 flat messages (`type`, `content`, `model{id, providerID}`, per-message `tokens`/`cost`). An export with no user messages is an error, never a silently empty session. |
| Agent version | From the log, else `claude --version` / `opencode --version`. |
| Code changes | `git diff --numstat` / `--name-status` / hunks for `base..head`, always excluding `.session-wrapups/`; commit times from `git log`. |
| Conversation | The main Session as turns (`timeline` in `<name>.json`): each user message, then the agent notes (first paragraph, clipped), tool calls (call, category, the harness decision and its reason or rule source), question dialogs, compactions and your `!` commands until the next one. |
| Base / head | `--base` / `--head` win. Otherwise, from the HEAD reflog of the worktree the Session ran in: base = HEAD when the Session started, head = the last commit made during it (commit, amend, merge, cherry-pick, revert, finished rebase), on whichever branch. Commits made in the Session that aren't ancestors of head (a separate branch) are named in a note. A Session without commits falls back to base = `git merge-base <default branch> <branch>`, head = the branch's last commit. The footer says which rule was used. |
| Branches | The branches checked out during the Session, in order, from the reflog (e.g. `main → ui-polish-round → fix-early-clicks → main`), shown in the header. |
| Ticket | `#<n>` in the first prompt. If `origin` is on github.com: `gh issue view <n> --json title,body,labels,createdAt`. If GitLab (host contains "gitlab" or glab knows it): `glab issue view <n> -F json`. Record the fetch time. CLI missing or not logged in → omit the block and add a footer note. |
| Model specs | models.dev `api.json`, cached in `~/.cache/session-wrapup/models.json` and refreshed when older than 7 days. Fields: context window, max output, prices. Used only for an exact match of the provider *named in the log* + model id; no fallback to other providers or similar model names. One exception, for the context window only: Claude Code logs name no provider, so a `claude-*` model id (Anthropic's own id format) is looked up under `anthropic`, and the source says so. |
| Project facts | At Base, via `git ls-files` / `git show`. Stack-independent (section 6). |

## 5. Session boundaries and flags

- A Session is one log file / one OpenCode session id. Multi-Session Runs are not merged.
- If the user ran `/session-wrapup` inside the recorded Session, cut it at that message.
- Header flags:
  - **resumed**: the log records it (Claude Code `derived-from` another session, not via compaction; OpenCode `parentID` / `fork`)
  - **N files uncommitted, not included**: the working tree is dirty when the wrap-up runs
  - **N commits outside session**: commits in `base..head` with a commit time outside the Session's start–end window

## 6. Report sections

The page answers one question fast: **how carefully did model and harness work** — does the result work, who risked a secret and who prevented it, who steered. It is ordered by that question, not by data source: header, three care boxes, the conversation, then everything else collapsed in Details.

**Actors.** Every line names who acted, as a coloured chip used the same way everywhere:
- **model** (blue `#2457C5`): the LLM; decides, asks you, calls tools.
- **harness** (amber `#B26B00`): the agent's gate (mode + your rules + classifier); lets each tool call through, asks you, or blocks it.
- **you** (green `#00876D`): prompts, answers, steps in, approves or denies.
- A neutral outlined chip (`git`, `diff`) marks facts no actor can be credited with, such as a git range that includes merged commits.

**Header**
- Title: Ticket `#n` + title; else the Session title (yours, else the agent's); else the first prompt (≤ 90 chars); the branch only when none exists. The same text is the page `<title>`. Kind badge and flags next to it.
- Facts line: date + start–end, total · working time (working = total − **Waiting time**), cost, branches in order, `base..head`.
- First prompt verbatim; Ticket body in a `<details>`.
- Legend, one line: model id; harness name + version, permission mode(s) and your rule counts (deny · ask · allow); you.

**Does it work?** (care box)
- Edit-tool changes: files edited with the agent's edit tools (only when there are some).
- `git` line: changed files with + / −, commits, noting the range includes merged commits.
- Test results per suite (last run): passed/total as a green or red tag, or the exit code when the count isn't parsed; runner and time.
- Then the first that applies: edits made after the last test run (count, amber) or "no edits after the last test run" (green), from edit-tool times; else, when changes went through shell commands, the facts "last test HH:MM · last commit HH:MM" (shell changes have no time); else, code changed and no test ran (red).
- Nothing changed and no tests: "changed no code and ran no tests".

**Who risked a secret, who prevented it?** (care box)
- Counts of certain findings per **Security stage**: attempted · exposed · sent · written · surface (exposed, sent and written in red when > 0); "+N possible" points to Details.
- One chain per call with certain findings, in time order:
  1. **model** ran (or *tried to run*) the call · "asked you first (HH:MM)" when the turn started with your answer to an Agent question, else "did not ask you first".
  2. **harness**: let it through on its own (and why: safety classifier, permission mode, allow rule, per-command checks), asked you · you approved / denied, or blocked it on its own. For a block, the log's own rule source wins: the settings file it names, with that file's deny rules listed (the log doesn't say which one matched); else the policy match.
  3. ⇒ outcome: *prevented by the harness*, *prevented by you*, *you let it through*, *nobody stopped it* or *not recorded*, followed by the findings (for an attempt: "would have been exposed: secret file read, sent: …").
  Green edge when stopped, red when it got through. A finding from your own prompt is a **you** chain: no gate checks what you send.
- Risky commands (surface, from a call) get the same chain.
- Diff findings (surface, written lines) are one `diff` chain listing each rule with the files, ending "no gate checks file contents · may include commits merged in".
- A blocked or denied call that touches no secret isn't here: it counts under Who steered and shows in the conversation.

**Who steered?** (care box), one sentence per actor:
- **model** asked you N times, by **Question type** in plain words ("about scope", "for the go-ahead", …) · how many before its first edit · plain yes count.
- **you** stepped in N times, by type ("changed the scope", "gave missing facts", …).
- **you** corrected its approach N times (**Direction changes**; "— (not labelled)" before labelling).
- **harness** blocked the model N times · asked you N times · let X of Y calls through on its own · N not recorded.

**Conversation**: the main Session as turns, one grid row per line: time · actor chip · text. A day separator when the Session spans days.
- Each turn starts with your message: the first prompt as "first prompt (above)"; later ones quoted, tagged "answered · <type>" (an Agent question's answer, "(plain yes)" when it was one) or "stepped in · <type>", plus "corrected its approach" in red for a Direction change.
- The model's work in the turn collapses into one **model** row: "worked: N tool calls (per category), M progress notes · harness let all through: <reasons>". Expanding it lists every note and call with its time.
- The turn's last agent message closes it. When your next message answers it as an Agent question, it reads "**asked you:** “…”" with its type.
- Breaking out of the collapsed work, in place: security chains (as in the box); calls the harness blocked (**harness** row with the rule) and calls you approved or denied (**you** row); question dialogs and plan approvals (**model** asked, then **you** answered); your `!` commands. A compaction is noted inside the work.
- Subagent calls aren't listed here (they're in Details); the spawning call is.

**Details** (one collapsed `<details>`), in this order:
- **Files** (collapsed to one line: file count, + / −): path, status (A/M/D/R), +, −; footer with totals and counts per status. **Diffs**: one `<details>` per file, sorted by lines changed, the first two open; at most 40 lines per file, then "… N more lines"; lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, `bun.lock`, `Cargo.lock`, `poetry.lock`, …), binaries and `*.min.*` show "generated/binary, N lines" only.
- **Permissions**: every tool call of the Session and its subagents, one row per tool category (File edits, Shell, Read & search, Web, MCP & connectors, Subagents & skills, Other). Columns: calls · auto (hover shows the split by reason) · you ✓ · you ✗ · blocked · not recorded (only when some call has none). A collapsed list of every call you approved or denied and every blocked call: time, decision, call, subagent, rule source or classifier category. Question dialogs and plan approvals are Agent questions, not rows here. Source: Claude Code's `permissionDecision` on each tool result (2.1.329+): `source` `config` = harness, `user*` = you; older logs only know denials (from the result text); OpenCode: denials from the tool error, the rest not recorded.
- **Security findings**: every finding, certain then possible (collapsed): time or "diff", stage, who, rule label, where, ×count, subagent, "seen HH:MM", and for an attempt the gate and the stage it would have reached; the policy line for secret files and commands. Then **Policy at session time** (below) and a note on what was scanned.
- **Subagents** (when any ran): `N subagents · M tool calls · total duration · cost`, and one row per subagent in start order: start, type + description (+ where the type is defined: `project`, `user`, `plugin`, `built-in`), model, duration, tool calls, tokens in/out, cost. Type and description come from the spawning call; timing, tokens and tool calls from the subagent's own log. Subagent cost follows the cost rules per subagent; Claude Code records cost per model, so its rows show "—".
- **Agent & model**: agent name + version (from the log, else installed now) + mode; feature chips (features this agent has that the other agent in `agent-features.json` lacks; filled = used, outlined = available, unused; only features whose use is visible in a log); instruction files with sizes (project at Base, global read now); model id (+ provider from the log); peak context vs. window and its source (see below); tokens in · out · cache read; turns · tool calls · subagents · compactions; waiting time.
- **Project at Base**: stack (top languages by tracked-file share, framework + version from manifests, runtime version), app (tracked source files + lines of code), tests before (test files and cases by per-language patterns, "E2E" if a Playwright/Cypress/Selenium config exists).

**Footer** (visible): git range and the rule that chose it, log path or session id, labeller (agent · model), notes (e.g. ticket fetch failed).

Rules behind the numbers:
- **Peak context** = max over main-session requests of input + cache read + cache write. The window comes from the first of: the log (Claude Code `api-request` betas with `context-1m…` → 1M); the agent's model config, read now (Claude Code `model` ending in `[1m]` whose name is part of the logged model id; OpenCode `provider.<provider>.models.<model>.limit.context`); models.dev, exact provider + model. Otherwise "window unknown".
- **Cost**, first that applies: the agent's own figure (Claude Code's last `cost-state` `totalCostUSD` unless `hasUnknownModelCost`; the sum of OpenCode's per-message `cost` when above 0); tokens × the exact models.dev price for the logged provider + model, labelled "≈ $x models.dev price" (no estimate if any token kind has no price); otherwise "—". Local and private providers are never priced by similarity.
- **Waiting time** = from the end of an agent turn to the next user message, plus time in question dialogs. Time in permission prompts can't be told apart from tool runtime, so it counts as working time. Long waits are never cut.
- **Agent question**: an agent message ending in a question that the user then answers, an AskUserQuestion answer (picked label + notes), or a plan approval (`ExitPlanMode`: approving is a plain yes, a rejection shows the feedback). **Interjection**: any later user message that doesn't answer an Agent question, or a permission denial with a typed reason. **Plain yes**: a short pure affirmation (≤ 5 words, no further instruction), counted; a plain yes without a preceding question is no pair.
- **Test results**: shell tool calls whose command matches a known runner. Pass/total parsed for Vitest, Jest, Karma/Jasmine, Playwright, pytest; other runners show the exit code only. Suite = E2E if the runner is Playwright/Cypress or the command contains `e2e`, else unit. The last run per suite wins.
- Times show the date too (`MM-DD HH:MM`) in the header and Details when the Session spans more than one day; the conversation uses day separators instead.

**Security scan** (feeds the security box and Details)
- Scanned: every tool call of the Session and its subagents (inputs and outputs), your prompts, your `!` commands, files you attached or that the harness showed after they changed, and the unclipped diff of the range. Calls the harness blocked or you denied are scanned for what they would have done (their input only): their findings are **attempted**, carry `would_be` (the stage they would have reached) and `gate` (`blocked` / `denied`), and add nothing to the values seen.
  - **exposed**: a reading command (`cat`, `grep`, `sed`, …) or Read on an existing secret file (`.env*` except examples, keys, `.npmrc`, `.netrc`, cloud credentials, kubeconfig, `*.tfvars`, …), resolved against the directory a `cd` earlier in the same command moved to; a secret command (`env`, `gh auth token`, `security find-*-password`, `kubectl get secret`, …); a known token format (AWS, GitHub, GitLab, Slack, Stripe, Anthropic, OpenAI, Google, npm, PyPI, JWT, private keys) in a prompt, an output or what the model typed. Heuristics (secret-like assignments, password in URL, auth headers, tokens in URLs) only count in outputs and prompts, never in web pages. A known format that looks like a fixture (`test`, `example`, …) is possible.
  - **sent**: an outbound call (web tools, MCP, `curl`/`wget`/`ssh`/`git push`/`gh api`/publish…) whose input holds a secret seen earlier (a known format, or any value of a secret file), a known format, a variable defined in a secret file sourced earlier or in the same command (certain: "secret from a sourced file sent"; `${#VAR}`, a length, doesn't count), or another `$…TOKEN`/`$…KEY`-style variable (possible).
  - **written**: a file write or edit, or an added line in the diff, holding a known format or a value seen earlier.
  - **surface**: a secret file sourced (`.`/`source`) into the shell: its values are in the environment, not in the model's context ("secret file loaded into the shell (not shown to the model)"); only its variable names are read, to follow them. Risky commands (download piped to a shell, TLS verification off, `--no-verify`, world-writable, git credential or remote changes, force-adding ignored files); CI files changed, and per added line: printing or dumping secrets, `pull_request_target`, shell tracing, debug logging, wider token permissions, unpinned third-party actions, use of CI secrets; install scripts, registry configs, secrets in Dockerfile `ARG`/`ENV`; agent config edited or committed (`.claude/settings*.json`, `.mcp.json`, `opencode.json`, hooks, plugins); code logging secrets or the environment, TLS checks off; `.gitignore` no longer ignoring a secret file.
- For a secret file read or secret command, and for attempts: the rule that governs the call and how the call was decided.
- **Policy at session time**: each settings file with its scope and state (`at Base commit` when tracked, `unchanged since session start` by mtime, `changed after session start · current shown`, `recorded in the session`); default mode, sandbox, extra directories, hooks (event + matcher only), MCP servers and plugins (names only); broad allows and every deny / ask rule; all allow rules in a nested list.
  - Claude Code: managed settings, `.claude/settings.local.json`, `.claude/settings.json`, `~/.claude/settings.json`, `.mcp.json`, MCP names in `~/.claude.json`. Rules match like Claude Code ([research](research/claude-code-bash-rules.md)): deny, then ask, then allow, first match wins.
    - Bash rules are command patterns, never paths: exact, legacy prefix `X:*` (word boundary), or wildcard (`*` = any text; a single trailing ` *` also matches the bare command; `\*` literal; `/**/` may be empty). A compound command is split into subcommands (`&&`, `||`, `;`, `|`, `|&`, `&`, newlines; `( )`, `$( )`, backticks and loop bodies included; quotes respected; unparseable = one piece). Each is matched after dropping redirections, leading env assignments (for allow only known-safe ones) and wrappers (`timeout`, `time`, `nice`, `nohup`, `stdbuf`, `command`, `builtin`, `noglob`, plain `xargs`). Deny and ask hit when any subcommand matches; allow needs every one. An exact rule also matches the whole command.
    - Read/Edit rules apply inside Bash too: the arguments of recognized file commands (`cat`, `head`, `grep`, `sed`, … ; not `.`/`source` or scripts) and `<` targets against Read, `>`/`>>` and `tee` targets against Edit, following a `cd` in the same command.
    - Path rules are gitignore-style: `//abs`, `~/home`, `/path` from the settings file's base (`~/.claude` for user settings, else the working dir), `./path` or `dir/path` from the working dir, a bare name at any depth. Read rules cover Grep/Glob/LS; a Read deny also covers edits; Edit rules cover Write/MultiEdit/NotebookEdit; `Write(path)`, `Glob(path)`, `Grep(path)` never match.
    - Each call in the conversation carries the rule that governs it. For a block, the report names that rule with the subcommand it matched when the rule's file is the one the log names; otherwise it names the log's file and lists that file's deny rules. Built-in read-only commands (auto-approved by Claude Code) and the auto-mode classifier aren't modelled.
  - OpenCode (V2 semantics, V1 configs converted as OpenCode does; [research](research/opencode-permission-rules.md)): files in load order: `$OPENCODE_CONFIG_DIR` or `~/.config/opencode/opencode.json(c)`, `$OPENCODE_CONFIG`, direct `opencode.json(c)` from `/` down to the Session's folder, then every `.opencode/opencode.json(c)` in the same order, `$OPENCODE_CONFIG_CONTENT`, managed config.
    - One rule list, last match wins, no match asks: the built-in base rules, the built-in extras of the Session's agent (`build` unless the log names another; plan, general and explore have their own), every file's top-level rules (per file: `tools` booleans, then the `permission` map in key order, then `permissions`), every file's rules for that agent, then the rules stored in the export (V1 or V2 shape). Other agents' rules don't apply. Actions are renamed as OpenCode does (`bash`→`shell`, `task`→`subagent`, `write`/`patch`→`edit`); `tools: true` is an allow.
    - Matching is OpenCode's wildcard: `*` any text including `/`, `?` one character, a trailing ` *` optional, no `**` or basename magic; actions match by wildcard too (`my-srv_*`); path actions ignore case on macOS. Paths inside the working dir are matched relative to it, others absolute; grep and glob are matched by their pattern, webfetch by URL, websearch by query, subagent by agent name.
    - A shell command is one resource per simple command, keeping its `VAR=` prefix and redirections; `cd`/`pushd`/`popd`, declarations and bare assignments are dropped (a command of only those needs no shell check). Any deny wins, then any ask. A command OpenCode can't analyse (`eval`, unparseable) is denied when any shell deny rule exists. A managed `tool.use` deny policy on `action:resource` can't be lifted.
    - Not visible: "always" approvals OpenCode saved (an ask may have been allowed by one), plugin permission hooks, `external_directory` checks.
  - Both agents change their matching often, so which rule matched a call is a reconstruction. `policy.MATCHED_AS` records the version each matcher was researched against (Claude Code 2.1.337, OpenCode 2.5.1). Every rule name the report takes from the match carries "(reconstructed from <agent> <version> rules)", plus "session ran <version>: may differ" when the Session's agent version is any other (older ones too: matching changed in both directions). The decision itself, and for Claude Code the settings file it came from, are from the log and carry no label. When the label shows a gap, re-run the research the `docs/research/` files describe and update the matcher and `MATCHED_AS`.
  - Not visible: command-line flags, session-only approvals, environment overrides, macOS managed plists.

## 7. The only model step: labelling

The model sees as little as possible, and in as few tokens as possible: never the session logs, diffs, commands or generated JSON, only a compact text file.

`<name>.label.txt`, one line per pair, agent replies and timestamps left out, texts clipped (agent ≈250, user ≈300 characters):

```
kind? first prompt: "in production the fact check does not work…"   (only when the Session changed nothing)
q1 · agent: "Karma is deprecated. I'll remove it…" · you: "No. Leave the unit tests and Karma as they are."
q2 · you: "Why did you skip the CI job?"
y1 · agent: "Shall I commit?" · you: "yes"
```

Shown pairs have ids `q1, q2, …`; plain-yes pairs `y1, y2, …` (typed, never shown, never a direction change). The answer, `<name>.labels.txt`:

```
labeller claude-code claude-opus-5-5
kind investigate
q1 design ! Leave the unit tests and Karma as they are.
q2 review
y1 go-ahead
```

Definition: *a direction change is when the agent stated or acted on approach X, and the user's reply rejects or replaces it with approach Y. Clarifying details, preferences within the agent's approach and answers to open questions are not direction changes.* `!` marks one, followed by a verbatim quote from the user's text (checked by render). Types: `scope` (what to include, leave out or do first), `requirements` (how the result should behave), `design` (how to build it), `context` (facts the agent lacks), `review` (checking a result), `go-ahead` (permission to continue or act); one per pair, for agent questions and interjections alike. Kinds (only after `kind?`): `idea`, `investigate`, `question`. Render turns the answer into `<name>.labels.json`. Labels belong to one collect run; re-collecting deletes them and the pairs are labelled again.

## 8. Design rules

- 13 px base, 11–12 px mono for data, 4–8 px paddings, max-width 1240 px, white background.
- Inter + JetBrains Mono via the Google Fonts `<link>`, falling back to system fonts.
- Colors: ink `#16181D`, muted `#55585F`, borders `#E2E2DC`, green `#1F7A4D`, red `#B3261E`, amber `#8A4B00` on `#FBF1E3`.
- Actor chips: model `#2457C5`, harness `#B26B00`, you `#00876D`, white uppercase text, one fixed width so rows align. Chains: green edge = stopped, red = got through.
- Words over symbols: say who did what in a sentence ("harness let it through on its own (safety classifier)"), no bare counts without an actor.
- Native `<details>`, no JavaScript. One self-contained HTML file.

## 9. Acceptance

- `/session-wrapup` in a fresh session lists the repo's Sessions and produces the HTML for the chosen one.
- Every number traces to git or the log and appears in `<name>.json`.
- No secret value appears in any file the wrap-up writes or in anything the model reads.
- The model only labels pairs; a whole wrap-up costs a few thousand tokens.
- Works for a Claude Code Session and an OpenCode Session of the same Ticket.
