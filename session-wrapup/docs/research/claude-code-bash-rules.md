# How Claude Code matches permission rules against Bash calls

Researched 2026-12-14. Sources, all primary:

- **[perm]** https://code.claude.com/docs/en/permissions (raw: `permissions.md`), section anchors given per claim.
- **[modes]** https://code.claude.com/docs/en/permission-modes ; **[settings]** https://code.claude.com/docs/en/settings
- **[CL]** https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md (top entry 2.1.346), cited by version.
- **[bin]** the shipped package `/nix/store/xh9q1zw1xyifmcpnp9cvwl5mdv1j1jf1-claude-code-2.1.337/bin/.claude-wrapped`
  (a Bun single-file binary; the JS was read as text with `tr`/`perl`, never executed). Function names are
  minifier output of **2.1.337 only**; they will differ in other builds. Quoted names let a reader re-find the code.

"Unconfirmed" marks anything not settled by one of these.

## 1. Rule syntax for Bash

| Rule | Meaning | Source |
|---|---|---|
| `Bash`, `Bash(*)` | every command; as a deny rule removes the tool from Claude's context | [perm] #match-all-uses-of-a-tool, #manage-permissions |
| `Bash(npm run build)` | exact: that command only (`npm run build --watch` doesn't match) | [perm] #use-specifiers-for-fine-grained-control, #wildcard-patterns |
| `Bash(npm test:*)` | legacy prefix, same as `Bash(npm test *)`; `:*` only recognized at the **end** (`Bash(git:* push)` = literal colon) | [perm] #wildcard-patterns |
| `Bash(npm run *)` | wildcard; `*` = any text **including spaces and `/`**, anywhere in the pattern | [perm] #wildcard-patterns |

Parsing ([bin] `I7e`/`kwn`/`s_l`): content matching `/^(.+):\*$/` is `{type:"prefix"}`; else content with an unescaped
`*` (`\*` is a literal star) is `{type:"wildcard"}`; else `{type:"exact"}`.

Matching per type ([bin] `p4`, `Loe`, called as `dme(pattern, cmd)` = `Loe(pattern, cmd, caseInsensitive=false, normalizeWs=true)`):

- **exact**: `rule === candidate` string equality.
- **prefix** (`X:*`): `cand == X` or `cand.startsWith(X + " ")` (also `xargs X …`). So a word boundary **is** required:
  `Bash(ls:*)` does not match `lsof`. Whitespace runs/tabs are collapsed to one space first (`Ewn`).
- **wildcard**: the pattern is split at each `*`; the first piece must match at position 0, the middle pieces are
  searched left to right, the last piece is anchored at the end (`$`). Before that, the command must literally start
  with the text before the first `*`/`\` (`i_l`). Special case: if the pattern has exactly **one** `*` and it is
  the last character, a trailing space before it becomes `(?: |$)`, so `Bash(ls *)` matches `ls` and `ls -la` but
  not `lsof`; `Bash(ls*)` matches `lsof`; `Bash(* --help *)` does not match `npm --help` (two stars, no special case).
  ([perm] #wildcard-patterns table confirms all of these.) `/**/` in a pattern is collapsed so `a/**/b` also matches `a/b` ([bin] `np` regex in `Loe`).
- Examples from [perm] #wildcard-patterns: `Bash(git * main)` matches `git push origin main` and
  `git -c core.fsmonitor=<script> diff main`; `Bash(* --version)` matches `bash -c 'echo hi' --version`.
  Claude Code warns at startup about allow rules with `*` before the subcommand ([CL] 2.1.246).

**Whole string or per subcommand?** Per subcommand. "Bash rules match the whole command text" ([perm] #bash), but
"the command text" is each subcommand after splitting and stripping ([perm] #bash-rule-limits). In
[bin] `p4`, a prefix or wildcard rule never matches a candidate that is itself still compound
(`if(le.get(kt))return!1`, where `le` = "splits into >1 subcommand"). Exact rules are also compared to the whole
trimmed command (`s==="exact"?[z,Z]`), so an exact rule can match a full compound string as written (inferred
from code; not stated in docs).

## 2. Compound commands

- Separators: `&&`, `||`, `;`, `|`, `|&`, `&`, newline ([perm] #compound-commands).
- **Allow**: every subcommand must be allowed (by an allow rule or as a built-in read-only command) to run without
  a prompt. `Bash(safe-cmd *)` does not cover `safe-cmd && other-cmd`. ([perm] #compound-commands)
- **Deny/ask**: apply when **any** subcommand matches, including commands nested in a subshell `( )`, a command
  substitution `$( )`, or a control-flow body (`for` …). `Bash(git clean *)` as ask still prompts for
  `cd /tmp && git clean -f` and `echo "$(git clean -f)"`, also in auto mode. ([perm] #compound-commands; [CL] 2.1.257
  fixed ask rules being skipped in auto mode for compounds/subshells.) Whether **allow** must also match commands
  nested in `$( )` is not stated: unconfirmed (most likely yes).
- `npm test &&` (dangling operator) is unparseable and not split, so `Bash(npm *)` doesn't approve it ([perm]).
- "Yes, don't ask again" on a compound saves one rule per subcommand needing approval, max 5 ([perm]).
- Order in [bin] `WUr` (the Bash permission entry): (1) `iPn`: deny/ask rules against the whole command;
  (2) if deny rules exist, every subcommand from the splitter (`Mv(command)`) is checked against deny rules and the
  first hit returns `{behavior:"deny", decisionReason:{type:"rule", rule}}`; (3) path/redirect/safety checks;
  (4) ask rules; (5) allow. A deny hit in a subcommand therefore reports reason type **`rule`**, not `subcommandResults`.
- Text-search fallback ([bin] `WUr` → `Adc`/`sp`/`vAn`, telemetry `tengu_bash_rule_found_in_text`): when the command
  can't be fully parsed (and a feature flag `tengu_humble_hartmanis` or an internal context is on), deny/ask rules are
  also searched **in the raw command text**: the rule's literal pieces between `*`s must occur in order, with word
  boundaries at the outer edges. Gated by a remote flag, so whether it is active for a user is unconfirmed.
- **`subcommandResults`** is a decision-reason type ([bin] list `Qwn = ["rule","mode","subcommandResults",
  "permissionPromptTool","hook","asyncAgent","sandboxOverride","workingDir","safetyCheck","classifier","other"]`).
  It wraps a `Map<subcommand, result>` for a compound Bash command whose outcome was assembled from per-subcommand
  results (built e.g. by `GL()`; unpacked by `Dor()` to find the nested deny rule, `BOt()` for nested ask rules,
  `Bi()` for nested safety checks). The SDK schema text in [bin] says: for `decision_reason_type "subcommandResults"
  (compound bash)` the human reason is the **nested** check's text; the wrapper has none. So in a log it means
  "compound command; look inside for the subcommand that asked/denied", usually a safety check or an ask.

## 3. What is stripped before matching

All per subcommand ([perm] #process-wrappers, #redirections; [bin] `p4`):

- **Redirections** are removed before matching: candidate = `_ie(cmd).commandWithoutRedirections` (tree-sitter
  walk of `file_redirect` nodes). `. ./.env 2>/dev/null` is matched as `. ./.env`. The redirect *target* is checked
  separately: `>`/`>>`/`2>` and `tee` targets against **Edit** rules, `< file` against **Read** rules; `/dev/null`,
  `2>&1`, here-docs aren't checked ([perm] #redirections; [CL] 2.1.257, 2.1.269).
- **Leading env assignments**: deny/ask strip **any** (`Bash(rm *)` deny matches `FOO=bar rm -rf tmp/`); allow
  strips only a known-safe list ([perm] #process-wrappers). The safe list in [bin] (`pyt`) includes `NODE_ENV`, `GOOS`,
  `GOARCH`, `CGO_ENABLED`, `RUST_LOG`, `PYTHONUNBUFFERED`, `LANG`, `LC_ALL`, `TZ`, `CI`, `NO_COLOR`, `FORCE_COLOR`,
  `TERM`, `DEBIAN_FRONTEND`, `GIT_TERMINAL_PROMPT`, `ANTHROPIC_API_KEY` and others.
- **Wrappers** stripped: `timeout`, `time`, `nice`, `nohup`, `stdbuf`, `command`, `builtin`, zsh `noglob`; **not**
  `command -v`, `nocorrect`. `xargs` only without flags (`xargs grep p` yes, `xargs -n1 grep p` no). Not stripped:
  `direnv exec`, `devbox run`, `mise exec`, `npx`, `docker exec`, `sh -c`, `bash -c`, absolute paths (`/bin/rm`).
  ([perm] #process-wrappers, #bash-rule-limits)
- **`cd dir &&`**: not stripped; `cd dir` is its own subcommand, read-only when inside the working dirs. `cd` + `git`
  in another dir prompts; `cd` + relative read prompts when a Read deny rule exists ([perm] #read-only-commands;
  [bin] reason `"Compound command contains cd with a relative file read while a Read() deny rule exists"`).
- **Built-in read-only commands** run without a prompt on paths in the working dirs: `ls`, `cat`, `echo`, `pwd`,
  `head`, `tail`, `grep`, `find`, `wc`, `which`, `diff`, `stat`, `du`, `cd`, read-only `git` (list not exhaustive),
  with many exceptions (outside paths, unquoted globs with write-capable flags, `ps e`, special vars like `PATH`/`IFS`,
  unparseable, >10,000 chars). An `ask` rule overrides this. ([perm] #read-only-commands)
- Exec wrappers (`watch`, `setsid`, `ionice`, `flock`) and `find -exec/-delete/...` can't be approved by a prefix
  rule, only by an exact rule without `*` ([perm] #exec-wrappers-and-find-actions).

## 4. Path-like Bash rules and file rules applied to Bash

- Bash rule content is **never** a path pattern. It is the command-pattern matcher above for all content
  ([bin] `I7e`; [bin] help text: "Scopes are matched for `Bash(…)` (a command pattern) and for file paths written
  as `Read(…)` … or `Edit(…)`"). `**` has no special meaning beyond two `*`s (except the `/**/` collapse).
- So `Bash(**/.env)` = "a subcommand ending in `/.env`" (pieces `""`,`""`,`"/.env"`; last anchored at the end):
  matches `. ./.env`, `cat ./.env`, `source config/.env`, `cat /x/.env`; does **not** match `cat .env` (no `/`),
  `source .env`, `cat ./.env.local`, or `cat ./.env | wc` as a whole (but the `cat ./.env` subcommand does).
- `Bash(cat ./.env)` is exact: only that subcommand text.
- **Read/Edit deny rules do apply inside Bash**, for commands Claude Code can analyze: arguments of recognized
  file commands and redirect targets ([perm] #what-read-and-edit-rules-cover warning; [CL] 2.1.257 "a deny rule on any
  argument or redirect target now refuses the command", 2.1.259 option values and `cd DIR && cat FILE`). The command
  table in [bin] (`$Br`/`g0`): `cd ls find mkdir touch rm rmdir mv cp cat head tail sort uniq wc cut paste column tr
  file stat diff awk gawk mawk nawk strings hexdump od base64 nl tac man rev fold expand unexpand fmt comm cmp pr
  numfmt tsort grep egrep fgrep rg sed git jq sha256sum sha1sum md5sum tee`. **`.` and `source` are not in it**;
  they sit in a set of eval-like builtins (`Int = ["eval","source",".","exec",…]`) that the checker treats as
  unanalyzable, so a `Read(**/.env)` rule does not structurally cover `. ./.env` (inferred from code).
  Not a security boundary: `python script.py` reading `.env`, `grep -r . ` etc. slip through ([perm]).

**The evidence case** (auto mode; deny `Bash(**/.env)`, `Read(**/.env)`, `Write(**/.env)` in user settings):
`cd /abs/evals && set -a && . ./.env 2>/dev/null; set +a; echo "length: ${#MISTRAL_API_KEY}"; curl -s -o …`
→ `{decision:"reject", reason:"rule", rule_source:"userSettings"}`. Most plausible: **`Bash(**/.env)`**.
Split gives subcommand `. ./.env 2>/dev/null`; redirect stripped → `. ./.env`; wildcard `**/.env` → ends in `/.env` →
deny in step (2) of `WUr`, which returns reason type `rule` (matches the log; deny rules resolve before the auto-mode
classifier, [modes] #how-auto-mode-evaluates-actions step 1). The text-search fallback would hit the same rule.
`Read(**/.env)` is unlikely: `.` isn't a recognized reader, and the `cd` + relative-read case yields an *ask* with
reason type `other`, not a rule reject. `Write(**/.env)` never matches anything with a path ([perm] §"`Write(path)`, `Glob(path)`, and `Grep(path)` rules don't match").

## 5. Read/Edit path rules

- gitignore syntax ([perm] #how-path-patterns-match): `//abs/path` = filesystem absolute; `~/path` = home;
  `/path` = relative to the **settings source** (project/local settings and CLI/session → primary working dir;
  user settings → `~/.claude/`; `--settings <file>` → that file's dir) ([perm] #where-a-pattern-anchors);
  `path` / `./path` = relative to the current dir. `/Users/alice/x` is **not** absolute.
- Depth: a bare name matches at any depth under an anchor: `Read(.env)` = `Read(**/.env)`; anchors are the start dir
  and (≥2.1.325) each additional directory; `.env` above/outside isn't blocked. `Read(//**/.env)` = anywhere.
  `src/**` in deny/ask matches `src` at any depth; in allow only `<cwd>/src` ([perm] #how-deep-a-pattern-matches).
  `*` stays within one segment, `**` crosses; a matched dir covers its files. `!pat` negates earlier same-source rules.
- Coverage ([perm] #what-read-and-edit-rules-cover): `Edit` rules cover all built-in editing tools (Edit, Write,
  NotebookEdit, MultiEdit). `Read` deny is applied best-effort to Grep and Glob, @-mentions, IDE context, and also blocks
  Edit/Write (not NotebookEdit) on that path. `Write(path)`, `Glob(path)`, `Grep(path)` rules with a path are
  accepted but **never match**; use `Edit(...)`/`Read(...)` ([perm] §"`Write(path)`, `Glob(path)`, and `Grep(path)` rules don't match").
- Symlinks: both requested and resolved path are checked ([perm] #symlinks).

## 6. Precedence and modes

- Order: **deny → ask → allow**, first match wins, specificity irrelevant ([perm] #manage-permissions).
- Lists from all scopes **merge**; a deny at any level wins over an allow at any other
  ([perm] #settings-precedence; [settings] #lists-merge-instead-of-overriding). Scopes (for scalar keys, highest
  first): managed, command line (`--settings`, plus `--allowedTools`/`--disallowedTools`), local, project, user
  ([settings] #settings-precedence). Project `allow` rules wait for workspace trust; deny/ask don't ([perm]).
  `!` carve-outs only act within one source ([perm]). `allowManagedPermissionRulesOnly` drops non-managed rules.
- PreToolUse hooks can't override deny/ask rules; a blocking hook beats allow rules ([perm] #precedence-among-rules-hooks-and-mods).
- Modes ([perm] #permission-modes; [modes]): deny rules block in **every** mode incl. `bypassPermissions`; allow
  rules have no effect in `bypassPermissions`; explicit ask rules still prompt everywhere. `acceptEdits` auto-accepts
  edits and `mkdir/touch/mv/cp` in the working dirs. `dontAsk` denies anything that would prompt. **auto**: rules
  resolve first (except content-matching ask rules → prompt, protected-path writes → classifier, critical `rm`);
  then read-only actions/edits in the working dir are auto-approved; everything else goes to the classifier. On
  entering auto mode broad allow rules are dropped (`Bash(*)`, `Bash(python*)`, `Bash(timeout *)`, `Bash(* --version)`,
  package-manager run rules, `Agent`, `Monitor`) ([modes] #how-auto-mode-evaluates-actions).

## Implications for policy.py

Current `_claude_rule_matches` (scripts/policy.py:153-174) gets Bash wrong in five ways: it matches the whole
string (no splitting), doesn't strip redirects/env/wrappers, `:*` has no word boundary (`ls:*` matches `lsof`),
`X *` doesn't match bare `X`, and `decide()` says file rules never govern the shell, which is wrong for recognized
readers and redirects. Suggested algorithm (rule-level match plus a Bash-aware `decide`):

```
match_bash_spec(spec, cand):                      # cand: one normalized subcommand
    if spec is None or spec in ("", "*"): return True
    cand = collapse_ws(cand.strip()); spec = spec.strip()
    if spec.endswith(":*") and len(spec) > 2:     # legacy prefix
        p = collapse_ws(spec[:-2]); return cand == p or cand.startswith(p + " ")
    if has_unescaped_star(spec):                  # wildcard
        pieces = split_on_unescaped_star(spec)     # \* -> literal '*'
        if not cand.startswith(literal_prefix(spec).rstrip()): return False
        rx = "^" + ".*".join(re.escape(p) for p in pieces) + "$"
        if len(pieces) == 2 and pieces[1] == "" and pieces[0].endswith(" "):
            rx = "^" + re.escape(pieces[0][:-1]) + "(?: .*)?$"
        rx = rx.replace(re.escape("/**/"), "/(?:.*/)?")  # optional nuance
        return re.match(rx, cand, re.S)
    return cand == spec                           # exact

subcommands(cmd):   # shlex-aware split on && || ; | |& & \n, outside quotes; recurse into ( ), $( ), `..`, { }
                    # and for/while/if bodies; drop control keywords; if unparseable or a dangling && -> [cmd]
candidates(sub, effect):
    s = strip_redirections(sub)                   # 2>/dev/null, >f, >>f, <f, 2>&1, &>f
    forms = {s}
    strip leading VAR=val (deny/ask: any; allow: only SAFE_ENV) ; strip wrappers
      timeout [opts] DUR, time [-p], nice [-n N], nohup, stdbuf [opts], command, builtin, noglob ; plain `xargs `
      repeat to fixpoint, add each intermediate form
    return forms

decide_bash(rules, cmd, cwd):
    subs = subcommands(cmd)
    for effect in ("deny", "ask"):
        for r in rules[effect] (Bash rules):
            if exact_rule(r) and r.spec == cmd.strip(): return effect, r
            if any(match_bash_spec(r.spec, c) for s in subs for c in candidates(s, effect)): return effect, r
        hit = file_rule_hit(rules[effect], subs, cwd)  # Read rules on reader args and `<` targets,
        if hit: return effect, hit                     # Edit rules on `>`/`>>`/`2>` and tee targets;
                                                       # readers = the $Br table; NOT `.`/`source`/scripts
    unmatched = [s for s in subs if not any(match_bash_spec(r.spec, c) for r in rules["allow"]
                                              for c in candidates(s, "allow")) and not read_only_builtin(s)]
    if not unmatched: return "allow", ...
    return "no rule matched", unmatched           # mode/classifier decides; say which subcommand
```

Report a deny hit with the subcommand that matched (e.g. "`Bash(**/.env)` matched `. ./.env`"). Label the
read-only built-in check "probably auto-approved" since its exceptions are large. When `mode == "bypassPermissions"`
allow rules are moot; in auto mode flag dropped broad allow rules.

Unit-test edge cases:
1. `Bash(ls *)` vs `ls`, `ls -la`, `lsof`; `Bash(ls*)` vs `lsof`; `Bash(ls:*)` vs `lsof` (no match) and `ls` (match).
2. `Bash(* --help *)` vs `npm --help` (no) / `npm --help x` (yes); `Bash(git * main)` vs `git push origin main`.
3. `Bash(npm run build)` vs `npm run build --watch` (no); vs `npm  run   build` (yes, ws collapse).
4. Allow `Bash(safe *)` vs `safe x && rm y` → not allowed; deny `Bash(rm *)` vs `ls; rm -rf x`, `echo $(rm x)`,
   `(cd a && rm x)`, `for f in *; do rm $f; done` → deny.
5. Deny `Bash(rm *)` vs `FOO=1 rm x` (deny), allow `Bash(npm test *)` vs `NODE_ENV=test npm test` (allow) but
   `EVIL=1 npm test` (not allowed); `timeout 30 npm test`, `nice -n 5 npm test`, `xargs grep p` vs `xargs -n1 grep p`.
6. Redirects: deny `Bash(**/.env)` vs `. ./.env 2>/dev/null` (deny); `cat ./.env > out` (deny).
7. The evidence command in full → deny via `Bash(**/.env)`, reported subcommand `. ./.env`.
8. `Bash(**/.env)` vs `cat .env` (no match), `source .env` (no), `cat ./.env.local` (no).
9. `Read(**/.env)` deny vs Bash `cat .env`, `head -n1 config/.env`, `wc -l < .env` (deny); vs `. ./.env`,
   `python load.py` (no file-rule hit); `Edit(.env)` deny vs `echo x > .env`, `echo x | tee .env` (deny).
10. Quoting: `echo "a && b"` is one subcommand; `\*` in a rule is a literal star; `Bash()` / `Bash(*)` / `Bash`.
11. `Bash(git:* push)` (mid `:*` is literal → never matches `git push`); dangling `npm test &&` not allowed by `Bash(npm *)`.
12. Exact compound rule `Bash(git status && npm test)` vs that exact string (match, per code reading).
