# How OpenCode decides permissions for tool calls

**Sources read (2026-12-14).** The repo `sst/opencode` now redirects to **`anomalyco/opencode`** (`gh api repos/sst/opencode` returns `anomalyco/opencode`). I read:
- **V2:** `main` at commit `158d88c` (2026-12-15), just after tag `v2.5.1`. Packages are versioned `2.5.1`. Links: `[H]`.
- **V1:** tag `v1.19.6` (`f4e363c`, the last V1 tag). Links: `[V1]`.
- **History:** tags `v1.1.1` (`dc25669`) `[V111]` and `v1.0.0` (`b9a39b8`) `[V100]`.
- **Docs:** <https://opencode.ai/docs/permissions> and <https://opencode.ai/docs/config> for V2, <https://opencode.ai/v1/docs/permissions> for V1. Their sources are `services/site/src/docs/{content,v1/content}/*.mdx` in the repo, and the live pages match them.

I did not run, build or install anything.

## 1. Config shapes over time

| Era | Shape | How it is evaluated |
|---|---|---|
| ≤ v1.0.x | `permission: {edit, bash: {pattern: action}, webfetch}`, plus separate `tools: {name: bool}` | Bash patterns are sorted by **length ascending, then alphabetically**, and the last match wins, so the **longest pattern wins**. Matching is token-structured: the head word must match, then the remaining pattern words must match a subsequence of the arguments. Source: `[V100]` `util/wildcard.ts` `allStructured`/`matchSequence` L29-55, `tool/bash.ts` L66-125. |
| v1.1.1 → v1.19.6 | `permission` is a string (`"allow"`) or a map `{key: action \| {pattern: action}}`. `tools` booleans are deprecated and folded into it ("As of v1.1.1", v1 docs § Permissions). Agent-level `agent.<name>.permission` and `agent.<name>.tools` | Ordered rule list `{permission, pattern, action}`; **last match wins**. Source: `[V111]` `permission/next.ts` `evaluate` L220-227; `[V1]` `permission/index.ts` `evaluate` L28-38 |
| V2 (v2.0.0+, current) | `permissions: [{action, resource, effect}]` (an array) and `agents.<id>.permissions`. V1 `permission`, `tools`, `agent`, `mode` are still accepted and converted per file | Layered last-match-wins plus saved approvals, managed `policies` and plugin hooks (§3). Source: docs `/docs/permissions` § Configure, § Rules |

**V1 keys** (v1 docs § Available Permissions): `read`, `edit` (covers edit/write/patch), `glob`, `grep`, `bash`, `task`, `todowrite`, `skill`, `lsp`, `question`, `webfetch`, `websearch`, `external_directory`, `doom_loop`; MCP tools use their tool name. `question`, `websearch` and `doom_loop` accept only a plain action string (`[H]` `core/src/v1/config/permission.ts` L27-40).

**V2 actions** (docs § Actions): `read`, `edit` (edit/write/patch), `glob` (resource = the glob pattern), `grep` (the regex, *not* the path), `shell` (each scanned command), `subagent` (the agent id), `skill`, `question`, `webfetch` (the URL), `websearch` (the query), `generate_image`, `external_directory` (`<dir>/*`), `<server>_<tool>` for MCP (resource `*`; `[H]` `core/src/tool/mcp.ts` L105-108), `execute` (Code Mode). `artifact_publish` is granted only by an allow rule that names it exactly, so `*` does not grant it (`[H]` `permission/policy.ts` `explicitActions`/`matchesAction` L62-67). The docs state "`doom_loop` and `lsp` are not current V2 Core permission actions".

**V1 → V2 conversion**, done per config document (`[H]` `core/src/config/normalize.ts` L195-205, `migrateTools` L562, `migratePermissions` L585; `v1/config/migrate.ts` `normalizeAction` L29-34):
- Action renames: `bash→shell`, `task→subagent`, `write|patch|apply_patch→edit`.
- `"permission": "ask"` becomes `{*,*,ask}`.
- `tools: {x: true|false}` becomes `{x,*,allow|deny}`. **`true` becomes an allow rule.**
- Order within one file: **`tools` rules, then `permission` rules, then native `permissions`**.
- Object key order is kept on purpose, because it is policy (`v1/config/permission.ts` comment L8-10).
- Legacy `agent.<n>`: `tools` entries are written first and `permission` keys override them while keeping their first position (`v1/config/agent.ts` `normalize` L51-57). The result becomes `agents.<n>.permissions`.

## 2. Bash / shell matching

**Wildcard** (`[H]` `core/src/util/wildcard.ts` `match` L4-15; the same code is at `[V1]` `core/src/util/wildcard.ts`):
- The pattern is regex-escaped, then `*`→`.*` (which crosses `/`) and `?`→`.`, and anchored `^…$` with the **`s` flag**, so `.` also matches newlines.
- Backslashes are turned into `/` in both the input and the pattern.
- **A trailing `" *"` becomes `( .*)?`**, so `git status *` matches `git status` and `git status -s` but not `git statusx`. This form is absent in v1.1.1's wildcard, so it was added later in V1; *which release added it is unconfirmed*.
- Matching ignores case on win32. For path actions it also ignores case on **macOS** (`permission/policy.ts` `ignoresCase` L20-43).
- There is no `**` and no `[...]`: `**` is simply `.*.*`, and brackets are literal.
- Matching applies to the action as well as the resource (`policy.ts` `matchesAction` L64-67), so an action pattern like `mcp-atlassian_*` works.

**V2 splits commands with its own scanner**, not tree-sitter. The scanner is `ShellScan.scan` (`core/src/shell/scan.ts`, about 2.6k lines, for bash/zsh/posix/PowerShell), and `ShellParse.scan` (`shell/parse.ts` L147-242) turns its output into permission resources:
- **Splitting.** Every simple command becomes one `shell` resource. This covers commands joined by `&&`, `||`, `;`, `|` or `&`, and those inside `( )`, `{ }`, `if/then`, `$( )`, backticks, `<( )`, and substitutions inside assignments and redirect targets. Example: `echo $(curl evil | sed s/x/y/)` gives 3 resources: the whole `echo "…"`, `curl evil` and `sed s/x/y/` (`[H]` `core/test/shell-scan/scan.test.ts` L55-66, L150-162).
- **What a resource contains.** It is the source text of the simple command, **including leading `VAR=val` assignments and its redirections**: `FOO=bar git status` gives the resource `FOO=bar git status`, and `git status > output` gives `git status > output` (`core/test/shell-parse-compatibility.test.ts` L103-105, L135-140). **So `git status *` does not match `FOO=bar git status`.**
- **Skipped resources:**
  - Declarations (`export`, `declare`, `local`, `readonly`, `typeset`, `unset`).
  - A bare `FOO=bar`.
  - A `cd` / `pushd` / `popd` whose targets are all static (parse.ts L167, L212-217).

  A command that yields zero resources (e.g. `cd src`) makes **no `shell` request at all** (`shell/permissions.ts` L52-62).
- **Opaque commands.** When the scanner cannot analyse a command (`eval`-style dynamic execution, heredocs that cross the structure, malformed syntax, nesting depth over 32, input over 64 KiB; reasons listed at scan.ts L3-13):
  - If **any `shell` deny rule exists**, the call fails with `UnverifiableError`.
  - Otherwise the request becomes `shell: [whole command]` plus `external_directory: ["*"]`, and no "always" pattern is saved (`[H]` `core/src/shell/permissions.ts` `requests` L17-63, L35-44).

  `bash -c '…'`, `sh -lc`, `sudo sh -c` and `python3 -c` are *not* opaque: they are checked at the outer command's boundary (scan.test.ts L136-145).
- **Directories.** Static `cd`-like targets and the working directory are checked as `external_directory` *before* `shell` (permissions.ts L47-62; docs § Directories).
- **Combining.** Each resource is evaluated on its own, then **any deny → deny, else any ask → ask, else allow** (`policy.ts` `evaluateAll` L138-148). One prompt covers all the subcommands.
- **Arity / "Allow always".** The saved prefix pattern is built from fixed tables in `parse.ts` L33-145 and `prefix` L638-643:
  - `TWO_WORD`, e.g. git, npm, docker, kubectl, cargo → `git push *`.
  - `THREE_WORD`: aws, az, gcloud, gh, doctl, sfdx → `gh pr view *`.
  - `THREE_PAIR`, e.g. `npm run`, `docker compose`, `git stash` → `npm run test *`.
  - Anything else keeps one word → `rm *`.

  The prefix affects only what "always" saves. It does not affect how configured rules match, which is always the whole resource string.

**V1 (v1.19.6)** works differently:
- **Parsing.** It parses with **tree-sitter-bash or tree-sitter-powershell (WASM)** and takes every `command` node via `descendantsOfType`, so it also reaches nested and substituted commands (`[V1]` `tool/shell.ts` `parse` L257-261, `collect` L378-414).
- **Resource text.** The pattern is the node text, **or the parent `redirected_statement` text** (`source` L119-121), so redirects and `VAR=` prefixes are included. `cd`-family commands are skipped.
- **"Always" patterns.** These are `BashArity.prefix(tokens) + " *"`, using a longest-prefix table (`[V1]` `permission/arity.ts` `prefix` L1-9).
- **External paths.** Path arguments of `FILES` commands (`cd`, `rm`, `cp`, `mv`, `mkdir`, `touch`…) that fall outside the project produce `external_directory` `<dir>/*` (L397-405, `ask` L263-290).
- **Combining.** The permission key is **`bash`** (`tool/shell/id.ts`, "Rename with opencode 2.0"). Each pattern is evaluated in turn and the **first deny throws immediately**; any non-allow → ask (`permission/index.ts` `ask` L72-82).
- **v1.0.0 behaved differently again:**
  - Only head and argument words were kept: `command_name`/`word`/`string`, with **no env assignments and no redirects**.
  - A path outside the project made the call **throw outright**.
  - The ask pattern was `head firstNonFlagArg *` (`[V100]` `tool/bash.ts` L66-125).

## 3. Precedence

**Evaluation pipeline in V2.** This is `evaluateInput` in `[H]` `core/src/permission.ts` L248-294:
1. `base` = the agent's ruleset followed by the session's `permissions`, evaluated as one last-match-wins list. An unknown agent gets `[*,*,deny]` (L29, `configured` L229-234).
2. If `evaluateAll(base)` returns `deny`, the call is denied. **No saved approval or hook can lift a configured deny.**
3. Managed `policies` are checked next (`managed-policy.ts` `toolPolicy` L53-79), with resource `"<action>:<resource>"`, e.g. `shell:sudo *`:
   - A `tool.use` deny gives a hard deny.
   - An `experimental.tool.auto` deny forces `ask`.
   - Statements are matched with the **earliest-loaded statement winning** (`statements` L11-23).
4. Saved approvals (from "Allow always"; project-scoped and stored in the DB) are applied as a **fallback layer**. They are consulted only when `base` says `ask` (`policy.ts` `fallback` L97-102, L125-129; `savedPolicy` L217-227).
5. The plugin hook `permission.evaluate` may change the effect. Unattended runs turn `ask` into `deny` unless an unattended rule allows it.
6. **If nothing matches, the result is `ask`** (`policy.ts` `evaluate` L133-135). In practice the agent base rule `*,*,allow` always matches.

**How the agent ruleset is built.** Order, lowest to highest (`[H]` `config/plugin/agent.ts` L63-107; docs § Matching: "Lower-priority configuration is loaded first, global rules are appended next, and agent rules are appended last"):
1. Base: `[*,*,allow]`, `[read,*.env,ask]`, `[read,*.env.*,ask]`, `[read,*.env.example,allow]` (`[H]` `schema/src/agent.ts` `Info.default` L48-61).
2. Built-in agent extras:
   - build: `question allow`.
   - plan: `question allow`, `edit * deny`, `edit ~/.opencode/plan/* allow` (`plugin/plan.ts` L33-35).
   - general: `question deny` (the docs also say it denies subagent).
   - explore: `*,* deny`, then allows shell/grep/glob/webfetch/websearch/read/external_directory, re-asks `.env` reads, denies subagent.
   - title/summary: deny all.

   Source: `plugin/agent.ts` L62-125.
3. **Every top-level `permissions` rule from every config document, in load order.**
4. **Then each document's `agents.<id>.permissions`, in load order.** An agent rule from the *global* file therefore beats a top-level rule from the *project* file.

`~`, `~/`, `$HOME` and `$HOME/` are expanded only for `read`, `edit` and `external_directory`; shell resources are never expanded (`expandPermissions` L111-132).

**V2 defaults.** There is no `doom_loop` rule. **`external_directory` is allowed by default.** A sub-agent uses its own ruleset, not a subset of its parent's (docs § Defaults, § Agents).

**V1 defaults** (`[V1]` `agent/agent.ts` L119-136):
- `* allow`, `doom_loop ask`.
- `external_directory`: `* ask`, plus allows for tmp, skill and reference directories.
- `question`, `plan_enter` and `plan_exit` deny.
- The `.env` read rules as in V2.

The order is defaults, then built-in agent extras, then the user's merged `permission`, then `agent.<n>.permission` (L141-153, L277, L293). Config files are **deep-merged as objects** (remeda `mergeDeep`), not concatenated. `tools` are merged *under* `permission` (permission wins on a shared key), and the env var `OPENCODE_PERMISSION` (JSON) is merged on top (`[V1]` `config/config.ts` L42-44, L559-578).

**Config files in V2.** Order, lowest to highest (`[H]` `core/src/config.ts` `load` L334-450; `config/discovery.ts` `discover` L81-193; docs `/docs/config` § Locations):
1. Managed `policies` only (split off so that they win).
2. Integrations and `.well-known` remote config.
3. The global directory: `$OPENCODE_CONFIG_DIR` or XDG `~/.config/opencode`, reading `opencode.json` then `opencode.jsonc`.
4. `$OPENCODE_CONFIG` (an explicit file).
5. **Direct** `opencode.json` then `opencode.jsonc` in each directory, **from the filesystem root down to the cwd**. The walk does not stop at the git root (`fs.up` has no `stop`).
6. Each `.opencode/opencode.json(c)` in the same farthest→closest order. Every `.opencode` file overrides every direct file.
7. The optional project overlay `~/.config/opencode/project/<projectID>/`, behind the `project_overlay` flag.
8. `OPENCODE_CONFIG_CONTENT`.
9. Managed settings: `/etc/opencode` or `/Library/Application Support/opencode`, then the macOS MDM plist `ai.opencode.managed`, then the Windows registry.

In V1 the project search stopped at the nearest git directory (v1 docs `/v1/docs/config` § Project).

## 4. File tools

- **V2 resource.** The resource is the path **relative to the session's working directory** if it lies inside that directory or the project worktree; otherwise it is the canonical **absolute** path (`[H]` `core/src/file-access.ts` `resolve` L248-298; docs § Actions "Location-relative internal path or canonical absolute external path").
- **Pattern matching.** Patterns match the whole string, and `*` crosses `/`, so `*.env` matches `a/b/.env`. However, `secret.txt` does **not** match `dir/secret.txt`.
- **External paths.** These are first checked as `external_directory` with resource `<parentDir>/*` (or `<dir>/*` for a directory); "always" saves `<projectRoot>/*` (`externalBoundary` L300-336, `authorizeRead` L421-448). The `edit`, `write` and `patch` tools check `edit` with the target path (`file-write.ts` L73-79).
- **macOS case.** Path actions are matched case-insensitively on macOS (`ignoresCase`).
- **V1 resource.** The resource is `path.relative(worktree, file)`, so an outside path reads as `../…`. "Always" saves `*` (`[V1]` `tool/read.ts` L255-260, `tool/edit.ts` L102-108).

## 5. What gets recorded

- **What V2 export contains.** `opencode session export` returns `{info, messages}`, i.e. `Session.Info` plus the settled messages (`[H]` `core/src/session/transfer.ts` `export` L67-73). `info.permissions` is the *session-level* ruleset, if any (`schema/src/session.ts` L60-61). The agent and config rules are **not** included.
- **Not persisted in V2:**
  - `permission.asked` and `permission.replied` are `ephemeral` events (`schema/src/permission.ts` L45-54).
  - Saved "always" approvals go to a separate project table (`permission/saved.ts`) that the export leaves out.
- **A denied call in V2.** A configured deny or policy deny makes the tool part fail with `{type:"permission.rejected", message}`. The message is the policy text or `"Permission denied: <action>"`. `BlockedError.rules` is dropped, because `SessionError` has only type, message and status fields (`session/to-session-error.ts` L77-78; `schema/src/session-error.ts` L7-14).
- **A user rejection in V2:**
  - Without feedback: `{type:"aborted", message:"The user declined this tool call"}`, and the turn stops (`session/runner/step.ts` L364-372).
  - With feedback: `permission.rejected` with the feedback as the message.
- **An approval in V2** leaves no trace. **The matched rule and the user's once/always answer are never stored.**
- **Non-interactive runs.** `opencode run` auto-rejects asks unless `--auto` is given (`cli/src/run/noninteractive.ts` L97-109).
- **V1.** Session info has `permission` as a **list of `{permission, pattern, action}`** (`[V1]` `session/session.ts` L242). A configured deny's error text embeds `JSON.stringify` of *all rules for that permission* ("Here are some of the relevant rules …", `core/src/v1/permission.ts` `DeniedError`). The texts for a user reject and for feedback are fixed strings. *That this text appears verbatim in V1 exported tool parts is unconfirmed.*

## Implications for policy.py

`policy.py` treats OpenCode as one flat, file-ordered list and matches the whole command string. These are the differences from OpenCode V2:

1. **Rule order.**
   - Within a file, `_opencode_rules` emits `permissions`, then `permission`, then `tools`; OpenCode emits `tools`, then `permission`, then `permissions`.
   - Agent rules are interleaved per file. OpenCode places *all* top-level rules (every file) first and *then* all agent rules.
   - Built-in agent extras are missing (plan's `edit` deny, explore's deny-all, and so on).
2. **`tools: true`** is ignored; it should become an allow rule. Legacy `agent.<n>.tools` and `mode.<n>` are ignored too.
3. **Action names.**
   - `_v1_rules` keeps `bash`, `task`, `write` and `patch`; it should normalise them to `shell`, `subagent` and `edit`.
   - `OPENCODE_ACTIONS` wrongly makes `read` rules govern `grep`, `glob` and `list`. In V2 each of these has its own action, and `grep`/`glob` resources are the *pattern*, not a path.
   - Action matching uses `==`/`*`, but OpenCode wildcards actions too (`mcp-x_*`).
4. **Wildcards.** `_glob_re(…, True)` gives `**/` a special meaning, lacks the `s` (DOTALL) flag, and skips case-folding on macOS for path actions. `_opencode_match` also matches against `basename(target)`. None of this exists in OpenCode. The basename match is wrong for paths (`secret.txt` vs `dir/secret.txt`) and nonsensical for commands.
5. **Shell.**
   - It matches the whole command, whereas OpenCode splits it into subcommands and combines them deny > ask > allow.
   - `cd`, declarations and bare assignments should be dropped.
   - A command with only those parts needs no shell rule.
   - With any shell deny, an opaque command (`eval`, heredoc) is *denied*; without one, it asks.
6. **Agent filtering.** `wrapup.py` calls `decide(…)` without `agent`, so `r["agent"] != None` lets *every* agent's rules apply. It should default to `build` (the session's agent) and skip other agents' rules.
7. **Missing layers:**
   - session `permissions` should go after agent rules;
   - managed `policies` `tool.use` deny with resource `action:resource` (listed today but never evaluated);
   - `external_directory` checks for paths outside the cwd and worktree;
   - saved approvals, which cannot be read and are not in the export.
8. **Recorded V1 session rules** (`info.permission` is a list of `{permission, pattern, action}`) go to `_v2_rules` and are silently dropped, because there is no `effect` key.
9. **Config discovery.** `_opencode_files` stops at `root`, but V2 walks to `/`. Also missing: `OPENCODE_CONFIG`, `OPENCODE_CONFIG_DIR`, `OPENCODE_CONFIG_CONTENT`, the project overlay and the MDM plist. V1 configs were deep-merged by key rather than concatenated, so a key redefined in a later file keeps its *first* position.

Corrected matcher (V2 semantics):

```text
wild(pat, s, icase):  # OpenCode Wildcard.match
  s, pat = s.replace("\\","/"), pat.replace("\\","/")
  rx = escape(pat, chars=".+^${}()|[]\\").replace("*",".*").replace("?",".")
  if rx.endswith(" .*"): rx = rx[:-3] + "( .*)?"
  return fullmatch(rx, s, DOTALL | (IGNORECASE if icase else 0))

ruleset(agent): BASE + BUILTIN[agent] + [top-level rules of every file, low→high; per file: tools, permission, permissions]
                + [agents[agent] rules of every file, low→high] + session.permissions
eval1(rules, action, res): last r in rules with wild(r.action, action) and wild(r.resource, res, icase=path_action and darwin)
                            → r.effect, else "ask"
decide(action, resources):
  effs = [eval1(..., r) for r in resources]
  base = "deny" if "deny" in effs else "ask" if "ask" in effs else "allow"
  if base != "deny" and any managed tool.use deny matches f"{action}:{r}": return "deny"
  return base          # saved approvals unknown → report "ask (may have been saved-allowed)"
shell(cmd): parts = split_simple_commands(cmd)   # keep VAR= and redirects; drop cd/export/bare VAR=
  if opaque(cmd): return "deny" if any shell deny rule exists else decide("shell",[cmd])
  if not parts: return "allow (no shell check)"
  return decide("shell", parts)    # plus external_directory for static cd targets outside cwd
path(p): res = relpath(p, cwd) if inside(cwd|worktree) else abspath(p); check external_directory dirname(p)+"/*" first
```

Edge cases worth unit tests:
- `{"bash": {"git push": "ask", "*": "allow"}}` → `git push` **allow**: key order makes `*` last.
- `git status *` vs `git status` / `git statusx` / `git status\n-s`.
- `FOO=1 git push` is not matched by `git push *`.
- `git status > out` is matched by `git status *`.
- `ls && rm -rf x` with `rm *` deny → deny.
- `echo $(rm x)` with `rm *` deny → deny.
- `cd src`, `export X=1` and `FOO=bar` alone → no shell rule.
- `eval "$x"` with any shell deny → deny; without one → ask.
- `tools: {bash: true}` → allow.
- `tools`/`permission`/`permissions` all in one file → `permissions` wins.
- A global `agents.build.permissions` deny vs a project top-level allow → deny.
- An agent `plan` rule must not apply when agent is `build`.
- `read` `secret.txt` vs `dir/secret.txt`; `**/x` vs `x`; `.ENV` on macOS.
- `grep` with a `read` deny → not governed by it.
- `task: deny` in V1 config → `subagent` deny.
- An MCP tool `my-srv_tool` vs `my-srv_*`.
- V1 session `permission` list format.

[H]: https://github.com/anomalyco/opencode/blob/158d88c284da1570747c74386ec9782c04a36abe/packages/
[V1]: https://github.com/anomalyco/opencode/blob/f4e363c8295fa90a03dddc451882fffe8fbce357/packages/
[V111]: https://github.com/anomalyco/opencode/blob/dc25669b6e14ee7730ae9ab5d3d5e876e2111fb0/packages/opencode/src/
[V100]: https://github.com/anomalyco/opencode/blob/b9a39b816c92592e824c68cdc9a48acf7717e2a2/packages/opencode/src/

Path convention: `[H] core/src/x.ts L10` means `<H>core/src/x.ts#L10`. Under `[H]`, `schema/src`, `cli/src` and `core/test` are also under `packages/`, and any other bare path (e.g. `shell/parse.ts`, `v1/config/agent.ts`, `managed-policy.ts`, `session/runner/step.ts`) is under `packages/core/src/`. Line numbers come from a reading of the source and may be off by a few lines.

**Docs nit.** The § Scanner example in `/docs/permissions` nests `permissions` inside a `policies` entry. That does not fit the policy schema, which requires `{action, resource, effect}` (`[H] schema/src/config/policy.ts`). Treat it as a docs error (unconfirmed). Under `[V1]`, a path starting with `core/` is `packages/core/…`; any other path is `packages/opencode/src/…`. Under `[V111]` and `[V100]`, a path is relative to `packages/opencode/src/`.
