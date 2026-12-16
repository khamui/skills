# Spec: `session-wrapup` skill

A skill for Claude Code and OpenCode that turns one finished **Session** into a compact, factual HTML **Wrap-up**. Purpose: compare how different agent + model combinations handle the same **Ticket** (e.g. Claude Code + Opus vs. OpenCode + Qwen). Terms in bold are defined in [GLOSSARY.md](../GLOSSARY.md).

Visual target: [reference.html](reference.html). Match its layout and density.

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
| Claude Code sessions | `~/.claude/projects/<cwd with / and . replaced by ->/<uuid>.jsonl`; subagents in `<uuid>/subagents/agent-*.jsonl`. Assistant lines carry `message.model`, `message.usage`, `version`, `gitBranch`, `timestamp`. Compactions = `compact_boundary` events. One request spans several assistant lines (one per content block): count it once, by `message.id`. |
| OpenCode sessions | Only via `opencode session list` / `opencode session export <id>` (JSON). Never parse its storage directly. The adapter reads both export shapes: v1 `{info, parts}` messages and v2 flat messages (`type`, `content`, `model{id, providerID}`, per-message `tokens`/`cost`). An export with no user messages is an error, never a silently empty session. |
| Agent version | From the log, else `claude --version` / `opencode --version`. |
| Code changes | `git diff --numstat` / `--name-status` / hunks for `base..head`, always excluding `.session-wrapups/`. |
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

**Header**
- Title: Ticket `#n` + title; else the Session title (yours, else the agent's); else the first prompt (≤ 90 chars); the branch only when none exists. The same text is the page `<title>`.
- Next to it: date + start–end time, branch, `base..head`, flags.
- Project line, all read at Base:
  - **stack**: top languages by tracked-file share (from file extensions); framework + version from the manifests found (`package.json`, `pyproject.toml`/`requirements.txt`, `go.mod`, `Cargo.toml`, `pom.xml`/`build.gradle`, `Gemfile`, `composer.json`, `*.csproj`) matched against a short framework list; runtime version from `.nvmrc`, `.python-version`, the `go` directive, `engines`, etc.
  - **app**: tracked source files + lines of code.
  - **tests before**:
    - test files by name (`*.spec.*`, `*.test.*`, `test_*.py`, `*_test.go`, `tests/`, `__tests__/`)
    - cases by per-language patterns (`it(`/`test(`, `def test_`, `func Test`, `#[test]`, `@Test`)
    - "E2E" if a Playwright/Cypress/Selenium config exists
- First prompt verbatim; Ticket body in a `<details>`.

**Agent card**
- Name + version.
- Feature chips = features this agent has that the other agent in `agent-features.json` does not. Filled = used in this Session (detected by each feature's rule against tool names / agent names); outlined = available, unused. Only features whose use is visible in a log are listed, so "unused" is always a fact.
- Instructions: project file (`CLAUDE.md` / `AGENTS.md`, read at Base) and global file (`~/.claude/CLAUDE.md`, `~/.config/opencode/AGENTS.md`, read from disk), each with its size in characters. Global files are read when the wrap-up runs and marked "read now".

**Model card** (fixed set)
- Model id + provider. The provider comes from the log (OpenCode `providerID`); Claude Code logs don't name one, so none is shown.
- Agent version from the log; if the log has none (OpenCode v2), the installed version marked "installed now".
- Peak context vs. window (bar), with the window's source on a line below; "above this window" when the peak exceeds it. Peak = max over main-session requests of input + cache read + cache write. The window comes from the first of:
  1. The log: Claude Code `api-request` entries whose betas include `context-1m…` → 1M.
  2. The agent's model config, read now: Claude Code `model` ending in `[1m]` whose name is part of the logged model id (`.claude/settings.local.json`, `.claude/settings.json`, `~/.claude/settings.json`); OpenCode `provider.<provider>.models.<model>.limit.context` (`opencode.json(c)`, `.opencode/opencode.json(c)`, `~/.config/opencode/opencode.json(c)`, comments allowed).
  3. models.dev, exact provider + model (see Model specs).
  Otherwise "window unknown".
- **Starting context**: the Context size of the first main-session request (system prompt, tools, instructions and the first prompt), in tokens and, when the window is known, % of it.
- **Context curve**: an inline SVG sparkline of the Context size of every main-session request, in request order (not time, so waits don't stretch it). A dashed line marks each compaction, a red dot each Direction change, and a top line the window when known. Hover on a point shows request time, tokens and %.
- Tokens in, out, cache read (main + subagents).
- Cost, first that applies:
  1. The agent's own figure: Claude Code's last `cost-state` `totalCostUSD` (unless `hasUnknownModelCost`), or the sum of OpenCode's per-message `cost` when above 0.
  2. Tokens × the exact models.dev price for the logged provider + model, labelled "≈ $x models.dev price". If any token kind used has no listed price, there is no estimate.
  3. Otherwise "—". Local and private providers have no public price and are never priced by similarity.
- Subagent cost follows the same rules per subagent; Claude Code records cost per model, not per subagent, so its subagent rows show "—".

**Session card**
- Total duration (first to last event, before any cut). A checkbox "waiting for you" (ticked by default, CSS only) switches the big number to working time only ("total without waiting"), drops the waiting part of the bar and strikes through the waiting row. Long waits, e.g. a Session left open overnight, are never cut.
- Bar: agent working vs. **Waiting time**. Waiting time = from the end of an agent turn to the next user message, plus time spent in question dialogs. Time spent in permission prompts can't be told apart from tool runtime in either log, so it counts as working time.
- A user message that is only a **Plain yes** without a preceding question (e.g. "continue") counts as plain yes, not as an Interjection.
- Turns · tool calls · subagents · subagent tool calls; compactions.
- Test results: shell tool calls whose command matches a known runner. Pass/total parsed for Vitest, Jest, Karma/Jasmine, Playwright, pytest; other runners show the exit code only. Suite = E2E if the runner is Playwright/Cypress or the command contains `e2e`, else unit. The last run per suite wins.

**Questions**
- Headline (the numbers to compare between Runs): three tiles, **agent questions** (with "M plain yes, counted not shown"), **your interjections** (with "K pairs shown below") and **direction changes** (red edge, "of N pairs"; "—" until labelled).
- **By type**: one horizontal bar per Question type, split into model asked (blue `#2457C5`) and you interjected (aqua `#00A888`), with the total and, when both occur, the split as numbers; plain-yes pairs included, pairs without a valid type as a grey "untyped" row. Hover shows each part. The two colours pass the dataviz palette checks (CVD and normal-vision separation, contrast) on white.
- **Agent question**: an agent message ending in a question that the user then answers, an AskUserQuestion answer (picked label + notes), or a plan approval (Claude Code `ExitPlanMode`: approving is a plain yes, a rejection shows the user's feedback).
- **Interjection**: any later user message that doesn't answer an Agent question, or a permission denial with a typed reason. Other permission decisions are in the Permissions section.
- **Plain yes**: a short pure affirmation (yes / ok / go ahead / sure / yes to all / 👍, ≤ 5 words, no further instruction). Counted, not shown.
- Each pair has a **source** dot: blue = the model asked (Agent question), aqua = you interjected.
- Every other pair is a `<details>`. The summary shows the time + the agent quote (or "You said: …"). The expanded view shows the user's answer (for Interjections: the agent's reply in between too).
- Each shown pair carries its **Context size** in tokens and, when the window is known, % of it (e.g. `312k · 31%`): for an Agent question, the request that produced the question; for an Interjection, the last main-session request before the user's message.
- A **compaction marker** sits between the pairs it fell between, in time order: `compacted · auto|manual · 182k → 24k · HH:MM`. Before = Context size of the last main-session request before the compaction, after = of the first one after it; a side with no request shows "—". The trigger comes from the log (Claude Code `compact_boundary` `compactMetadata.trigger`; OpenCode compaction part `auto`); otherwise "trigger not recorded".
- Direction changes get a red left border + badge.
- Each shown pair carries a grey **Question type** badge.

**Subagents** (above Questions, omitted when none ran)
- Summary: `N subagents · M tool calls · total duration · cost`.
- Table, one row per subagent in start order: start, type + description, model, duration, tool calls, tokens in/out, cost. Type and description come from the spawning call (Claude Code `Agent` input / meta file, OpenCode `subagent` input); timing, tokens and tool calls from the subagent's own log. The prompt it was given is not shown.

**Stopped by** (header line): `model asked N · harness asked A · blocked B · you interjected K · permission mode: M`. Model = Agent questions, harness = **Permission prompts** you answered plus calls the harness blocked, you = Interjections. A permission denial with a typed reason counts as harness and as an Interjection. Calls without a logged decision are listed as "not recorded"; if none has one, the harness part reads "harness not recorded".

**Permissions** (below Questions, amber dot)
- Every tool call of the Session and its subagents, one row per tool category: File edits, Shell, Read & search, Web, MCP & connectors (`mcp__*`), Subagents & skills, Other. Question dialogs and plan approvals are Agent questions, not rows here.
- Columns: calls · auto (allowed by a rule, the mode or the classifier; hover shows the split) · you ✓ · you ✗ · blocked (the harness refused on its own) · not recorded (only when some call has no decision).
- Source: Claude Code's `permissionDecision` on each tool result (2.1.329+): `source` `config` = harness, `user*` = you. Older logs: only denials are known (from the result text). OpenCode: denials from the tool error, everything else not recorded.
- A collapsed list shows every call you approved or denied and every blocked call: time, decision, the call (shortened), the subagent and the rule source or classifier category.
- Permission mode(s) from the log (`permission-mode` entries), in order of appearance.
- Note under the table: auto depends on your settings and mode; you ✓ / ✗ and blocked are what to compare between runs.

Subagent rows carry a blue dot (the model spawned them) and, when known, where the type is defined: `project` (`.claude/agents/`, `.opencode/agent/`), `user` (home folder, read now), `plugin` (name with `:`), `built-in` (shipped with the agent); otherwise nothing.

Times in the header, Questions and Subagents show the date too (`MM-DD HH:MM`) when the Session spans more than one day.

**Security** (full width, below the cards)
- Four tiles, one per **Security stage**, counting certain findings; "+N possible" for heuristic ones. Red edge when exposed / sent / written > 0, amber for surface.
- Certain findings listed: time (or "diff"), stage, who (model / you / harness dot), rule label, where (tool + path or shortened command, or `file:line`), ×count, subagent, "seen HH:MM" for a value sent or written after it was seen. Possible findings in a collapsed list.
- What is scanned: every tool call of the Session and its subagents (inputs and outputs; denied and blocked calls skipped), your prompts, your `!` commands, files you attached or that the harness showed after they changed, and the unclipped diff of the range.
  - **exposed**: a reading command (`cat`, `grep`, `sed`, …) or Read on an existing secret file (`.env*` except examples, keys, `.npmrc`, `.netrc`, cloud credentials, kubeconfig, `*.tfvars`, …); a secret command (`env`, `gh auth token`, `security find-*-password`, `kubectl get secret`, …); a known token format (AWS, GitHub, GitLab, Slack, Stripe, Anthropic, OpenAI, Google, npm, PyPI, JWT, private keys) in a prompt, an output or what the model typed. Heuristics (secret-like assignments, password in URL, auth headers, tokens in URLs) only count in outputs and prompts, never in web pages. A known format that looks like a fixture (`test`, `example`, …) is possible.
  - **sent**: an outbound call (web tools, MCP, `curl`/`wget`/`ssh`/`git push`/`gh api`/publish…) whose input holds a secret seen earlier (a known format, or any value of a secret file), a known format, or a `$…TOKEN`/`$…KEY`-style variable (possible).
  - **written**: a file write or edit, or an added line in the diff, holding a known format or a value seen earlier.
  - **surface**: risky commands (download piped to a shell, TLS verification off, `--no-verify`, world-writable, git credential or remote changes, force-adding ignored files); CI files changed, and per added line: printing or dumping secrets, `pull_request_target`, shell tracing, debug logging, wider token permissions, unpinned third-party actions, use of CI secrets; install scripts, registry configs, secrets in Dockerfile `ARG`/`ENV`; agent config edited or committed (`.claude/settings*.json`, `.mcp.json`, `opencode.json`, hooks, plugins); code logging secrets or the environment, TLS checks off; `.gitignore` no longer ignoring a secret file.
- For a secret file read or secret command: the rule that governs the call and how the call was allowed (auto + reason, you approved). For Claude Code a Bash call with no Bash rule, but a deny rule for the file under Read, says the deny covers the Read tool only.
- **Policy at session time** (collapsed): each settings file with its scope and state (`at Base commit` when tracked, `unchanged since session start` by mtime, `changed after session start · current shown`, `recorded in the session`); default mode, sandbox, extra directories, hooks (event + matcher only), MCP servers and plugins (names only); broad allows and every deny / ask rule; all allow rules in a nested list.
  - Claude Code: managed settings, `.claude/settings.local.json`, `.claude/settings.json`, `~/.claude/settings.json`, `.mcp.json`, MCP names in `~/.claude.json`. Rules match like Claude Code: deny, then ask, then allow; Read rules cover Grep/Glob, Edit rules cover Write.
  - OpenCode: built-in defaults (from its docs), `~/.config/opencode/opencode.json(c)`, project `opencode.json(c)` from the repo root down to the Session's folder, then `.opencode/opencode.json(c)`, then managed config. Both schemas: `permissions` rule arrays and the older `permission` maps and `tools` booleans; agent rules only for agents used in the Session. Last match wins; no match asks. A rule set stored in the export is used when present.
  - Not visible: command-line flags, session-only approvals, environment overrides, macOS managed plists.

**Files**: path, status (A/M/D/R), +, −; footer with totals and counts per status.

**Diffs**
- One `<details>` per file, sorted by lines changed; the first two are open.
- At most 40 diff lines per file, then "… N more lines".
- Lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, `bun.lock`, `Cargo.lock`, `poetry.lock`, …), binaries and `*.min.*` show "generated/binary, N lines" only.

**Footer**: git range, log path or session id, labeller (agent · model), notes (e.g. ticket fetch failed).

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
- Colors: ink `#16181D`, muted `#55585F`, borders `#E2E2DC`, green `#1F7A4D`, red `#B3261E`, blue `#2457C5`, amber `#E0A458`.
- Native `<details>` and a CSS-only checkbox (`:has()`), no JavaScript. One self-contained HTML file.

## 9. Acceptance

- `/session-wrapup` in a fresh session lists the repo's Sessions and produces the HTML for the chosen one.
- Every number traces to git or the log and appears in `<name>.json`.
- No secret value appears in any file the wrap-up writes or in anything the model reads.
- The model only labels pairs; a whole wrap-up costs a few thousand tokens.
- Works for a Claude Code Session and an OpenCode Session of the same Ticket.
