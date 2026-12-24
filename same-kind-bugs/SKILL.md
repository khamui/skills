---
name: same-kind-bugs
description: Find every other place in the codebase where a known bug's root cause occurs; report only, no fixes.
disable-model-invocation: true
---

# Same-kind bugs

Input: one known bug. Output: one report. This is read-only: edit no code until the user picks what to fix.

Every claim in the report cites code (`file:line`). There is no quota: zero further occurrences is a valid result, and an empty list backed by good searches is a good report.

## 0. Get the bug

If the invocation carries no bug, ask for one: what goes wrong, where it shows (file, screen, endpoint, log), how to reproduce it. A rough description is enough; pinning it down is step 1's job.

## 1. Root cause → pattern

The user's description is a lead, not the root cause. Trace it in the code to where the wrong behaviour starts; work from the code, not from the wording. If you cannot find it, report what you found and ask for more detail.

Write the root cause as a general **pattern**: the ingredients that must all be present for the bug to happen. Split them:

- **Essential**: without this, the bug cannot happen (e.g. "result of `parseDate` used without a null check", "lock released before the write it guards").
- **Incidental**: names, the feature, the file. Drop these from the pattern.

Then stop and show the user the root cause (with `file:line`), the essential ingredients, and what you dropped as incidental. Ask them to confirm or correct it: a wrong pattern makes every later step search for the wrong thing. Revise until they confirm.

Done when the user has confirmed the pattern, it matches the original bug, and it contains no incidental detail.

## 2. Search

Find every candidate place where the pattern could occur. Search per essential ingredient, not per symptom:

- Direct: the same API, call, construct, or shape.
- Indirect: wrappers, helpers, aliases, re-exports, subclasses, and copies of the code that reach the same ingredient. Each one you discover gets its own search; repeat until a round turns up nothing new.
- Elsewhere: other languages in the repo, config, templates, scripts, tests that share production helpers.

The original bug is the **control**: your searches must find it. If they don't, they are wrong; fix them before trusting their silence elsewhere.

Record every search exactly as run (command or pattern, scope, hit count). Done when every essential ingredient and every discovered wrapper has a search, the control is hit, and the candidates form a deduplicated `file:line` list.

## 3. Verdict per candidate

Read each candidate in context: callers, guards, types, how its inputs arrive. Give each one verdict:

- **affected**: every essential ingredient present, nothing guarding it. Cite the lines.
- **not affected**: name the missing ingredient or the guard, with its line.
- **unsure**: name what would decide it (a runtime value, external input, config, code outside the repo).

"Looks similar" is evidence for **unsure** at most. Candidates with an identical shape may share a verdict once you have read one in full and confirmed the others match it; say which ones you grouped.

Done when every candidate has a verdict and a reason.

## 4. Gaps

List what you did not check: excluded paths or file types, dynamic dispatch, reflection or string-built calls, generated or vendored code, dependencies, runtime config, other repos, searches too noisy to finish. A gap you name is a known risk; a gap you leave out reads as covered.

## 5. Central fix

Say whether one change would cover several affected places: a shared helper, base class, middleware, type, or default. Name which affected items it covers and which still need a local fix. Mention a guard against recurrence (lint rule, type, test) when one fits. Recommend only.

## Report

```markdown
## Root cause
<one paragraph, with file:line of the original bug>

**Pattern:** <essential ingredients>
**Dropped as incidental:** <...>

## Searches
| # | Search (exact) | Scope | Hits |
|---|---|---|---|

## Findings
| Verdict | Location | Reason |
|---|---|---|
| affected | path:line | ... |
| not affected | path:line | ... |
| unsure | path:line | decides it: ... |

Counts: N affected, N not affected, N unsure.

## Not checked
- ...

## Central fix
<recommendation, coverage, recurrence guard>
```
