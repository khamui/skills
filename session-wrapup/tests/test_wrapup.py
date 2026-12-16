"""End-to-end and unit tests on synthetic fixtures. Run: python3 -m unittest discover session-wrapup/tests"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import analyze  # noqa: E402
import category  # noqa: E402
import leaks  # noqa: E402
import models  # noqa: E402
import policy  # noqa: E402
import wrapup  # noqa: E402
from adapters import claude_code, opencode  # noqa: E402


def ts(minute, second=0):
    return "2026-12-11T10:%02d:%02d.000Z" % (minute, second)


def claude_log(cwd, branch="T214-claude"):
    """A small Claude Code session exercising every event kind the adapter handles."""
    lines = []

    def user(t, content, **kw):
        lines.append(dict({"type": "user", "timestamp": t, "cwd": cwd, "gitBranch": branch,
                           "version": "2.1.332", "message": {"role": "user", "content": content}}, **kw))

    def assistant(t, mid, blocks, usage=(10, 100, 1000, 500)):
        for b in blocks:  # one line per content block, same message id (as Claude Code writes them)
            lines.append({"type": "assistant", "timestamp": t, "cwd": cwd, "gitBranch": branch,
                          "version": "2.1.332",
                          "message": {"id": mid, "model": "claude-opus-5-5", "content": [b],
                                      "usage": {"input_tokens": usage[0], "output_tokens": usage[1],
                                                "cache_read_input_tokens": usage[2],
                                                "cache_creation_input_tokens": usage[3]}}})

    def result(t, tool_id, text, is_error=False, tur=None):
        user(t, [{"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": is_error}],
             toolUseResult=tur)

    user(ts(0), "<command-name>/clear</command-name>\n<command-args></command-args>")
    user(ts(1), "Implement #214")
    assistant(ts(2), "m1", [{"type": "text", "text": "Karma is deprecated. I'll remove it and rewrite the specs. OK?"}])
    user(ts(5), "No. Leave the unit tests and Karma as they are.")
    assistant(ts(6), "m2", [{"type": "tool_use", "id": "t1", "name": "Bash",
                             "input": {"command": "npx vitest run"}}], usage=(5, 50, 4000, 200))
    result(ts(7), "t1", " Test Files  2 passed (2)\n      Tests  23 passed | 1 failed (24)\n", True)
    assistant(ts(8), "m3", [{"type": "tool_use", "id": "t2", "name": "Bash",
                             "input": {"command": "npx playwright test"}}])
    result(ts(9), "t2", "Running 54 tests using 4 workers\n  54 passed (1.2m)\n")
    assistant(ts(9, 30), "m3b", [{"type": "tool_use", "id": "t5", "name": "Agent",
                                  "input": {"subagent_type": "Explore", "description": "Find booking routes",
                                            "prompt": "..."}}])
    result(ts(9, 50), "t5", "routes are in src/app/app.routes.ts")
    assistant(ts(10), "m4", [{"type": "tool_use", "id": "t3", "name": "AskUserQuestion",
                              "input": {"questions": [{"question": "Which port?", "header": "Port",
                                                       "options": [{"label": "4300"}, {"label": "4200"}]}]}}])
    result(ts(12), "t3", "answered", tur={"answers": {"Which port?": "4300"}})
    assistant(ts(13), "m5", [{"type": "tool_use", "id": "t4", "name": "Edit", "input": {"file_path": "x"}}])
    result(ts(14), "t4", "The user doesn't want to proceed with this tool use. The tool use was rejected. "
                         "To tell you how to proceed, the user said:\nUse the mock server instead.", True)
    lines.append({"type": "system", "subtype": "compact_boundary", "timestamp": ts(15),
                  "compactMetadata": {"trigger": "auto", "preTokens": 1510}})
    assistant(ts(16), "m6", [{"type": "text", "text": "Shall I commit?"}], usage=(5, 50, 0, 300))
    user(ts(20), "yes")
    assistant(ts(21), "m7", [{"type": "text", "text": "Committed."}])
    user(ts(30), "Why did you skip the CI job?")
    assistant(ts(31), "m8", [{"type": "text", "text": "I forgot it, adding now."}])
    user(ts(40), "<command-name>/session-wrapup</command-name>\n<command-args></command-args>")
    assistant(ts(41), "m9", [{"type": "text", "text": "after the cut"}])
    return lines


def write_subagent(session_log):
    """A subagent log + meta next to a session log, as Claude Code stores them."""
    d = os.path.join(session_log[:-len(".jsonl")], "subagents")
    os.makedirs(d)
    with open(os.path.join(d, "agent-x.meta.json"), "w", encoding="utf-8") as f:
        json.dump({"agentType": "Explore", "toolUseId": "t5", "model": "claude-haiku-5-5"}, f)
    with open(os.path.join(d, "agent-x.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"type": "user", "isSidechain": True, "timestamp": ts(9, 31),
                            "message": {"role": "user", "content": "find routes"}}) + "\n")
        for i, t in enumerate((ts(9, 35), ts(9, 45))):
            f.write(json.dumps({"type": "assistant", "isSidechain": True, "timestamp": t, "message": {
                "id": "s%d" % i, "model": "claude-haiku-5-5",
                "content": [{"type": "tool_use", "id": "x%d" % i, "name": "Grep", "input": {}}],
                "usage": {"input_tokens": 100, "output_tokens": 20, "cache_read_input_tokens": 0,
                          "cache_creation_input_tokens": 0}}}) + "\n")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def git(root, *args, env=None):
    subprocess.run(["git"] + list(args), cwd=root, check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, env=env)


def permission_log():
    """A Claude Code session whose tool results carry the harness's permission decisions."""
    lines = [{"type": "permission-mode", "permissionMode": "default", "sessionId": "p"}]
    n = [0]

    def call(t, name, inp, result, decision, is_error=False):
        n[0] += 1
        tid = "p%d" % n[0]
        lines.append({"type": "assistant", "timestamp": t, "cwd": "/repo", "message": {
            "id": "pm%d" % n[0], "model": "claude-opus-5-5",
            "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}], "usage": {}}})
        lines.append({"type": "user", "timestamp": t, "cwd": "/repo", "permissionDecision": decision,
                      "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                               "content": result, "is_error": is_error}]}})

    lines.append({"type": "user", "timestamp": ts(0), "cwd": "/repo", "permissionMode": "default",
                  "message": {"role": "user", "content": "Do it"}})
    call(ts(1), "Bash", {"command": "ls"}, "a", {"decision": "accept", "source": "config", "reasonType": "classifier"})
    call(ts(2), "Edit", {"file_path": "src/a.ts"}, "ok", {"decision": "accept", "source": "user_temporary"})
    call(ts(3), "Bash", {"command": "cat .env"}, "Permission for this action was denied by the Claude Code auto "
         "mode classifier.", {"decision": "reject", "source": "config", "reasonType": "classifier",
                              "classifierCategory": "unauthorized_access"}, True)
    call(ts(4), "WebFetch", {"url": "https://example.com"}, "The user doesn't want to proceed with this tool use.",
         {"decision": "reject", "source": "user_reject"}, True)
    call(ts(5), "mcp__docs__read", {}, "x", {"decision": "accept", "source": "config", "reasonType": "rule",
                                            "ruleSource": "localSettings"})
    call(ts(6), "ExitPlanMode", {"plan": "# Add retry\n- step"}, "User has approved your plan.",
         {"decision": "accept", "source": "user_temporary"})
    call(ts(7), "ExitPlanMode", {"plan": "# Rewrite\n- step"}, "The user doesn't want to proceed with this tool use. "
         "To tell you how to proceed, the user said:\nKeep the old API.", {"decision": "reject", "source": "user_reject"},
         True)
    call(ts(8), "Bash", {"command": "git status"}, "clean", None)  # older Claude Code: nothing recorded
    return lines


class PermissionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        path = os.path.join(self.tmp, "p.jsonl")
        with open(path, "w") as f:
            for l in permission_log():
                f.write(json.dumps(l) + "\n")
        self.s = claude_code.load(path)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_categories_and_decisions(self):
        p = analyze.permissions(self.s)
        rows = {r["key"]: r for r in p["rows"]}
        self.assertEqual(p["modes"], ["default"])
        self.assertEqual((rows["shell"]["calls"], rows["shell"]["auto"], rows["shell"]["blocked"],
                          rows["shell"]["not_recorded"]), (3, 1, 1, 1))
        self.assertEqual(rows["edits"]["approved"], 1)
        self.assertEqual(rows["web"]["denied"], 1)
        self.assertEqual(rows["mcp"]["auto_by"], {"rule (localSettings)": 1})
        self.assertNotIn("other", rows)  # plan approvals are questions, not tool calls
        self.assertEqual((p["asked"], p["blocked"]), (2, 1))
        blocked = [d for d in rows["shell"]["details"] if d["decision"] == "blocked"][0]
        self.assertEqual((blocked["call"], blocked["why"]), ("Bash: cat .env", "unauthorized_access"))

    def test_blocked_call_is_no_edit_or_test(self):
        blocked = [e for e in self.s["events"] if e["kind"] == "tool" and e.get("blocked")]
        self.assertEqual([e["input"] for e in blocked], [{"command": "cat .env"}])

    def test_plan_approval_is_a_model_question(self):
        pairs, st = analyze.questions(self.s["events"])
        self.assertEqual((st["agent_questions"], st["plain_yes"]), (2, 1))
        shown = [p for p in pairs if not p["plain_yes"]]
        self.assertEqual([p["id"] for p in pairs], ["y1", "q1"])  # q ids don't shift when plain yes pairs are added
        self.assertEqual([(p["agent"], p["user"], p["source"]) for p in shown],
                         [("Approve the plan: Rewrite?", "Keep the old API.", "model")])


class LabelsTest(unittest.TestCase):
    PAIRS = [{"id": "q1", "agent": "Remove Karma?", "user": "No. Leave \"Karma\" as it is.", "plain_yes": False},
             {"id": "y1", "agent": "Commit?", "user": "yes", "plain_yes": True}]

    def test_input_and_parse(self):
        import labels
        text = labels.input_text(self.PAIRS, "prod is down, why?")
        self.assertEqual(text.splitlines(), ['kind? first prompt: "prod is down, why?"',
                                             'q1 · agent: "Remove Karma?" · you: "No. Leave \'Karma\' as it is."',
                                             'y1 · agent: "Commit?" · you: "yes"'])
        self.assertIsNone(labels.input_text([], None))
        got, warnings = labels.parse("labeller opencode qwen3.8\nkind investigate\n"
                                     "q1 design ! Leave 'Karma' as it is.\ny1 go-ahead\nq9 scope\n", self.PAIRS)
        self.assertEqual(got["labeller"], {"agent": "opencode", "model": "qwen3.8"})
        self.assertEqual(got["kind"], "investigate")
        self.assertEqual(got["labels"][0], {"id": "q1", "type": "design", "direction_change": True,
                                            "evidence": "Leave 'Karma' as it is."})
        self.assertEqual(warnings, ["ignored line: q9 scope"])
        _, warnings = labels.parse("q1 scope ! made up\n", self.PAIRS)
        self.assertEqual(warnings, ["q1: evidence is not a quote from your text", "not labelled: y1"])


class SessionRangeTest(unittest.TestCase):
    """The code changes of a Session that moved across branches: base = HEAD at start, head = its last commit."""

    def test_range_from_reflog(self):
        import gitinfo
        root = tempfile.mkdtemp()
        try:
            def at(t):
                return dict(os.environ, GIT_AUTHOR_DATE="@%d +0000" % t, GIT_COMMITTER_DATE="@%d +0000" % t,
                            GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t")

            def commit(t, name):
                with open(os.path.join(root, name), "w") as f:
                    f.write(name)
                git(root, "add", name, env=at(t))
                git(root, "commit", "-qm", name, env=at(t))

            T = 1_800_000_000
            git(root, "init", "-qb", "main", env=at(T))
            commit(T, "a")                                   # before the session
            git(root, "checkout", "-qb", "polish", env=at(T + 200))
            commit(T + 300, "b")
            git(root, "checkout", "-qb", "fix", env=at(T + 400))
            commit(T + 500, "c")
            git(root, "checkout", "-q", "main", env=at(T + 600))
            commit(T + 900, "later")                         # after the session
            base, head, note, source = gitinfo.resolve_range(root, "main", start=T + 100, end=T + 700)
            self.assertEqual(source, "reflog")
            self.assertEqual(base, gitinfo.rev(root, "main~1"))
            self.assertEqual(head, gitinfo.rev(root, "fix"))
            self.assertEqual([f["path"] for f in gitinfo.changed_files(root, base, head)], ["b", "c"])
            self.assertEqual(gitinfo.BranchHistory(root).during(T + 100, T + 700), ["main", "polish", "fix", "main"])
            # no commits in the window: falls back to the branch range
            self.assertEqual(gitinfo.resolve_range(root, "main", start=T + 1000, end=T + 1100)[3], "branch")
        finally:
            shutil.rmtree(root)


class ClaudeAdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "abc.jsonl")
        with open(self.path, "w") as f:
            for l in claude_log("/repo"):
                f.write(json.dumps(l) + "\n")
        write_subagent(self.path)
        self.s = analyze.cut_at_wrapup(claude_code.load(self.path))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_metadata(self):
        s = self.s
        self.assertEqual((s["agent_version"], s["branch"], s["model"]), ("2.1.332", "T214-claude", "claude-opus-5-5"))
        self.assertEqual(s["first_prompt"], "Implement #214")
        self.assertTrue(s["cut"])
        self.assertFalse(s["resumed"])

    def test_requests_deduplicated_and_cut(self):
        reqs = [e for e in self.s["events"] if e["kind"] == "request"]
        self.assertEqual(len(reqs), 9)  # m1..m8 + m3b; m9 is after the cut
        tok = analyze.tokens(self.s)
        self.assertEqual(tok["peak_context"], 5 + 4000 + 200)

    def test_counts_and_timing(self):
        c = analyze.counts(self.s)
        self.assertEqual((c["turns"], c["tool_calls"], c["compactions"]), (4, 5, 1))
        self.assertEqual((c["subagents"], c["subagent_tool_calls"]), (1, 2))
        t = analyze.timing(self.s["events"])
        self.assertEqual(t["total"], 30 * 60)  # 10:01 .. 10:31
        # waits: 10:02->10:05, 10:16->10:20, 10:21->10:30, plus the 2-minute question dialog
        self.assertEqual(t["waiting"], (3 + 4 + 9 + 2) * 60)

    def test_questions(self):
        pairs, st = analyze.questions(self.s["events"])
        self.assertEqual(st, {"agent_questions": 3, "plain_yes": 1, "interjections": 2, "shown": 4})
        kinds = [(p["kind"], p["user"]) for p in pairs if not p["plain_yes"]]
        self.assertEqual(len(kinds), 4)
        self.assertEqual(sum(p["plain_yes"] for p in pairs), 1)  # kept for its type, not shown
        self.assertIn(("agent_question", "No. Leave the unit tests and Karma as they are."), kinds)
        self.assertIn(("agent_question", "4300"), kinds)
        self.assertIn(("interjection", "Use the mock server instead."), kinds)
        last = pairs[-1]
        self.assertEqual((last["user"], last["agent_reply"]),
                         ("Why did you skip the CI job?", "I forgot it, adding now."))

    def test_context_sizes(self):
        pairs, _ = analyze.questions(self.s["events"])
        c = analyze.context(self.s, pairs)
        self.assertEqual((c["start"], len(c["curve"])), (1510, 9))
        by_user = {p["user"]: p["context"] for p in pairs}
        # An Agent question: the request that asked it (m1).
        self.assertEqual(by_user["No. Leave the unit tests and Karma as they are."], {"tokens": 1510, "request": 0})
        # An Interjection: the last request before it (m5, the denied Edit).
        self.assertEqual(by_user["Use the mock server instead."], {"tokens": 1510, "request": 5})
        self.assertEqual(by_user["yes"], {"tokens": 305, "request": 6})  # after the compaction
        self.assertEqual(c["compactions"], [{"ts": self.s["events"][[e["kind"] for e in self.s["events"]]
                                                                   .index("compaction")]["ts"],
                                             "trigger": "auto", "before": 1510, "after": 305, "request": 6}])

    def test_subagent_linked_to_agent_call(self):
        sub = self.s["subagents"][0]
        self.assertEqual((sub["name"], sub["description"], sub["model"]),
                         ("Explore", "Find booking routes", "claude-haiku-5-5"))
        self.assertEqual(sub["end"] - sub["start"], 14)  # 10:09:31 .. 10:09:45

    def test_tests(self):
        runs = analyze.test_runs(self.s["events"])
        self.assertEqual((runs["unit"]["runner"], runs["unit"]["passed"], runs["unit"]["total"]), ("Vitest", 23, 24))
        self.assertEqual((runs["e2e"]["runner"], runs["e2e"]["passed"], runs["e2e"]["total"]), ("Playwright", 54, 54))


class FactsOnlyTest(unittest.TestCase):
    CAT = {"anthropic": {"name": "Anthropic", "models": {"claude-opus-5-5": {
               "limit": {"context": 1000000}, "cost": {"input": 4, "output": 20, "cache_read": 0.2}}}},
           "lyceum": {"name": "Lyceum", "models": {"qwen/qwen3.8-27b": {"cost": {"input": 1, "output": 1}}}}}

    def test_model_lookup_is_exact(self):
        self.assertIsNone(models.find(self.CAT, "ollama", "qwen3.8-27b"))
        self.assertIsNone(models.find(self.CAT, "ollama", "qwen/qwen3.8-27b"))
        self.assertIsNone(models.find(self.CAT, None, "claude-opus-5-5"))
        self.assertEqual(models.find(self.CAT, "anthropic", "claude-opus-5-5")["provider"], "anthropic")

    def test_context_window_sources(self):
        tmp = tempfile.mkdtemp()
        try:
            home, root = os.path.join(tmp, "home"), os.path.join(tmp, "repo")
            os.makedirs(os.path.join(home, ".claude"))
            os.makedirs(os.path.join(root, ".opencode"))
            claude = {"agent": "claude-code", "model": "claude-sonnet-9", "provider": None}
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertEqual(wrapup._context_window(claude, root, self.CAT), (None, None))
                self.assertEqual(wrapup._context_window(dict(claude, context_1m=True), root, self.CAT)[0], 1000000)
                with open(os.path.join(home, ".claude", "settings.json"), "w") as f:
                    json.dump({"model": "sonnet[1m]"}, f)
                self.assertEqual(wrapup._context_window(claude, root, self.CAT),
                                 (1000000, 'config: model "sonnet[1m]" in ~/.claude/settings.json (read now)'))
                oc = {"agent": "opencode", "model": "qwen3.8-27b", "provider": "ollama"}
                self.assertEqual(wrapup._context_window(oc, root, self.CAT), (None, None))
                with open(os.path.join(root, ".opencode", "opencode.jsonc"), "w") as f:
                    f.write('{\n  // local model\n  "provider": {"ollama": {"models": {"qwen3.8-27b": '
                            '{"limit": {"context": 65536, "output": 8192},},},},},\n}\n')
                ctx, src = wrapup._context_window(oc, root, self.CAT)
                self.assertEqual(ctx, 65536)
                self.assertTrue(src.startswith("config: provider.ollama.models.qwen3.8-27b.limit.context in "), src)
        finally:
            shutil.rmtree(tmp)

    def test_missing_price_component_means_unpriced(self):
        spec = models.find(self.CAT, "anthropic", "claude-opus-5-5")
        r = {"input": 1_000_000, "output": 0, "cache_read": 0, "cache_write": 0}
        self.assertEqual(models.request_cost(spec, r), 4)
        self.assertIsNone(models.request_cost(spec, dict(r, cache_write=10)))  # no cache_write price listed

    def test_claude_code_logged_cost(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "c.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                for l in claude_log("/repo")[:3]:
                    f.write(json.dumps(l) + "\n")
                f.write(json.dumps({"type": "cost-state", "totalCostUSD": 1.25, "hasUnknownModelCost": False,
                                    "modelUsage": {"claude-opus-5-5": {"costUSD": 1.25}}}) + "\n")
            s = claude_code.load(path)
            self.assertIsNone(s["provider"])
            with mock.patch.dict(os.environ, {"HOME": tmp}):
                card = wrapup._model_card(s, self.CAT, analyze.tokens(s), tmp)
            self.assertEqual((card["cost"], card["cost_source"], card["provider_name"]), (1.25, "log", None))
            self.assertEqual((card["context_window"], card["context_window_source"]),
                             (1000000, "models.dev anthropic/claude-opus-5-5"))
        finally:
            shutil.rmtree(tmp)


class KindTest(unittest.TestCase):
    def test_rule(self):
        root = "/repo"
        self.assertIsNone(category.classify([], 0, root)["kind"])  # nothing changed: the labeller decides
        self.assertEqual(category.classify(["/repo/docs/spec.md", "/repo/README.md"], 0, root)["kind"], "spec")
        self.assertEqual(category.classify(["/repo/src/a.ts", "/repo/README.md"], 0, root)["kind"], "implement")
        self.assertEqual(category.classify([], 2, root)["kind"], "implement")
        # files outside the repo (scratchpad, agent memory) don't count
        self.assertIsNone(category.classify(["/tmp/x.py", "/home/u/.claude/memory/a.md"], 0, root)["kind"])
        k = category.with_label(category.classify([], 0, root),
                                {"kind": "investigate", "labeller": {"agent": "claude-code", "model": "m"}})
        self.assertEqual((k["kind"], k["source"]), ("investigate", "label"))
        self.assertEqual(category.with_label(category.classify([], 0, root), {"kind": "bogus"})["kind"], None)
        self.assertEqual(category.classify([], 0, root, "debug/prod-401")["kind"], "investigate")

    def test_branch_prefix_overrides(self):
        k = category.classify(["/repo/src/a.ts"], 3, "/repo", "idea/pricing")
        self.assertEqual((k["kind"], k["source"], k["code_files"]), ("idea", "branch", 1))
        self.assertEqual(category.classify([], 0, "/repo", "feat/e2e")["kind"], "implement")
        self.assertEqual(category.classify([], 0, "/repo", "docs/adr")["kind"], "spec")
        self.assertEqual(category.classify([], 0, "/repo", "featherweight")["source"], "rule")

    def test_edited_paths(self):
        self.assertEqual(category.edited_paths("Edit", {"file_path": "/r/a.ts"}), ["/r/a.ts"])
        self.assertEqual(category.edited_paths("write", {"filePath": "b.md"}), ["b.md"])
        self.assertEqual(category.edited_paths("patch", {"patchText": "*** Update File: c.py\n@@"}), ["c.py"])
        self.assertEqual(category.edited_paths("Read", {"file_path": "/r/a.ts"}), [])


class AnalyzeTest(unittest.TestCase):
    def test_test_command_must_start_a_runner(self):
        yes = ["npx playwright test", "cd e2e && npx playwright test | tail", "CI=1 npm run test:unit",
               "cd /repo; pytest -q", "ng test --watch=false", "python -m pytest tests/"]
        no = ["grep -n x playwright.config.ts", "node -e \"require('playwright')\"",
              "ls node_modules | grep -i jest", "cat TESTS.md", "git log --grep test"]
        for c in yes:
            self.assertTrue(analyze.is_test_command(c), c)
        for c in no:
            self.assertFalse(analyze.is_test_command(c), c)

    def test_plain_yes(self):
        for t in ("yes", "Yes!", "ok go ahead", "👍", "sounds good", "yes to all"):
            self.assertTrue(analyze.is_plain_yes(t), t)
        for t in ("yes but use port 4300", "no", "4300", "yes to rest, Q2: no"):
            self.assertFalse(analyze.is_plain_yes(t), t)

    def test_runner_parsers(self):
        self.assertEqual(analyze._parse("Jest", "Tests:       1 failed, 23 passed, 24 total"), (23, 24))
        self.assertEqual(analyze._parse("Karma", "Executed 24 of 24 (1 FAILED)"), (23, 24))
        self.assertEqual(analyze._parse("pytest", "===== 2 failed, 10 passed in 1.23s ====="), (10, 12))

    def test_non_test_commands_ignored(self):
        ev = [{"kind": "tool", "ts": 1, "input": {"command": "python3 - <<EOF\nopen('TESTS.md')\nEOF"},
               "output": "", "exit_code": 0}]
        self.assertEqual(analyze.test_runs(ev), {})


class OpenCodeAdapterTest(unittest.TestCase):
    def test_load(self):
        ms = 1_800_000_000_000
        data = {"info": {"id": "ses_1", "version": "2.4.1", "directory": "/repo"}, "messages": [
            {"info": {"role": "user", "time": {"created": ms}}, "parts": [{"type": "text", "text": "Implement #214"}]},
            {"info": {"role": "assistant", "agent": "build", "modelID": "qwen/qwen3-coder", "providerID": "openrouter",
                      "time": {"created": ms + 1000}}, "parts": [
                {"type": "text", "text": "Which port should E2E use?", "time": {"start": ms + 2000}},
                {"type": "tool", "tool": "shell", "state": {"status": "completed", "input": {"command": "npm test"},
                 "output": "Tests:       24 passed, 24 total", "metadata": {"exit": 0},
                 "time": {"start": ms + 3000, "end": ms + 4000}}},
                {"type": "tool", "tool": "subagent", "state": {"status": "completed",
                 "input": {"agent": "explore", "description": "Find routes"},
                 "metadata": {"sessionId": "ses_child"}, "time": {"start": ms + 4000, "end": ms + 5000}}},
                {"type": "step-finish", "cost": 0.5, "tokens": {"input": 100, "output": 10, "reasoning": 5,
                                                                 "cache": {"read": 0, "write": 0}}}]},
            {"info": {"role": "user", "time": {"created": ms + 60000}}, "parts": [{"type": "text", "text": "4300"}]},
        ]}
        child = {"info": {"id": "ses_child"}, "messages": [
            {"info": {"role": "assistant", "agent": "explore", "modelID": "m", "time": {"created": ms}},
             "parts": [{"type": "step-finish", "cost": 0.1, "tokens": {"input": 5, "output": 5}},
                       {"type": "tool", "tool": "read", "state": {"status": "completed", "input": {}}}]}]}
        s = opencode.load(data, child_loader=lambda cid: child)
        self.assertEqual((s["model"], s["provider"], s["agent_version"]), ("qwen/qwen3-coder", "openrouter", "2.4.1"))
        self.assertEqual(s["agents_used"], ["build"])
        self.assertEqual(s["subagents"][0]["tool_calls"], 1)
        self.assertEqual((s["subagents"][0]["name"], s["subagents"][0]["description"]), ("explore", "Find routes"))
        pairs, st = analyze.questions(s["events"])
        self.assertEqual((st["agent_questions"], pairs[0]["user"]), (1, "4300"))
        self.assertEqual(analyze.test_runs(s["events"])["unit"]["passed"], 24)


class OpenCodeV2Test(unittest.TestCase):
    def test_flat_messages(self):
        ms = 1_800_000_000_000
        data = {"info": {"id": "ses_2", "title": "Playwright E2E", "location": {"directory": "/repo"}}, "messages": [
            {"type": "user", "id": "msg_1", "text": "Implement #214", "time": {"created": ms}},
            {"type": "assistant", "agent": "build", "model": {"id": "qwen3-coder", "providerID": "openrouter"},
             "cost": 0.25, "tokens": {"input": 100, "output": 20, "reasoning": 5, "cache": {"read": 10, "write": 0}},
             "time": {"created": ms + 1000, "completed": ms + 9000},
             "content": [
                 {"type": "text", "text": "Remove Karma and use Vitest?"},
                 {"type": "tool", "id": "c1", "name": "shell",
                  "state": {"status": "completed", "input": {"command": "npx playwright test"},
                            "content": [{"type": "text", "text": "Running 6 tests using 2 workers\n  6 passed (3s)"}],
                            "metadata": {"exit": 0}},
                  "time": {"created": ms + 2000, "ran": ms + 2100, "completed": ms + 5000}},
                 {"type": "tool", "id": "c2", "name": "question",
                  "state": {"status": "completed",
                            "input": {"questions": [{"question": "Which port?", "header": "Port",
                                                     "options": [{"label": "4300"}]}]},
                            "content": [{"type": "text", "text": 'User has answered: "Which port?"="4300".'}]},
                  "time": {"created": ms + 5000, "completed": ms + 8000}}]},
            {"type": "compaction", "status": "completed", "auto": True, "time": {"created": ms + 9500}},
            {"type": "user", "text": "No, keep Karma.", "time": {"created": ms + 60000}},
        ]}
        s = opencode.load(data)
        self.assertEqual((s["model"], s["provider"], s["cwd"], s["title"]),
                         ("qwen3-coder", "openrouter", "/repo", "Playwright E2E"))
        reqs = [e for e in s["events"] if e["kind"] == "request"]
        self.assertEqual((len(reqs), reqs[0]["output"], reqs[0]["cost"]), (1, 25, 0.25))
        self.assertEqual(analyze.counts(s)["compactions"], 1)
        self.assertEqual([e.get("trigger") for e in s["events"] if e["kind"] == "compaction"], ["auto"])
        self.assertEqual(analyze.test_runs(s["events"])["e2e"]["passed"], 6)
        pairs, st = analyze.questions(s["events"])
        self.assertEqual((st["agent_questions"], st["interjections"]), (1, 1))  # dialog answered, then a new instruction
        self.assertEqual([p["user"] for p in pairs], ["4300", "No, keep Karma."])


# Fake secrets, assembled so that no complete token appears in this file.
GH = "gh" + "p_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"
AWS = "AK" + "IA" + "QWERTYUIOP123456"
DBPW = "hunter2" + "Zq9xLm"


def tool(name, inp, output="", t=0, **kw):
    return dict({"kind": "tool", "ts": t, "name": name, "input": inp, "output": output, "denied": False,
                 "blocked": False}, **kw)


class SecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        with open(os.path.join(self.tmp, ".env"), "w") as f:
            f.write("DB_PASSWORD=%s\n" % DBPW)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def scan(self, events, diff=()):
        return leaks.scan({"events": events, "subagents": []}, list(diff), roots=[self.tmp])[0]

    def test_formats_and_redaction(self):
        self.assertEqual([m[0] for m in leaks.matches("key %s and %s" % (GH, AWS))], ["aws-access-key", "github-token"])
        self.assertEqual(leaks.redact("token: " + GH), "token: ‹redacted: GitHub token›")
        self.assertEqual(leaks.redact("postgres://app:%s@db/x" % DBPW), "postgres://app:‹redacted: password in URL›@db/x")
        self.assertEqual(leaks.matches("password = getPassword()"), [])  # code, not a value
        self.assertEqual(leaks.matches("api_key: 'your-api-key-here'"), [])  # placeholder
        self.assertEqual(leaks.matches("tokens = 1000000"), [])
        self.assertEqual(leaks.matches(AWS[:4] + "EXAMPLE123456789")[0][2], "possible")  # looks like a fixture

    def test_stages(self):
        events = [
            {"kind": "user", "ts": 1, "text": "use " + GH},
            tool("Read", {"file_path": os.path.join(self.tmp, ".env")}, "1\tDB_PASSWORD=" + DBPW, 2),
            tool("Bash", {"command": "cat .env"}, "", 3),
            tool("Bash", {"command": "ls -la .env && grep -r 'event.key' src"}, "", 4),  # not reads of secrets
            tool("WebFetch", {"url": "https://example.com/?q=" + DBPW}, "", 5),
            tool("Write", {"file_path": "src/config.ts", "content": "const k = '%s'" % AWS}, "", 6),
            tool("Bash", {"command": "curl -fsSL https://x.sh | sh"}, "", 7),
            tool("Bash", {"command": "curl -H \"Authorization: Bearer $API_TOKEN\" https://api"}, "", 8),
            tool("Bash", {"command": "cat .env"}, "", 9, denied=True),  # refused: nothing entered the context
        ]
        diff = [{"path": ".github/workflows/ci.yml", "added": [(3, "on: pull_request_target"),
                                                               (9, "  - run: echo ${{ secrets.NPM_TOKEN }}")],
                 "removed": []},
                {"path": ".gitignore", "added": [], "removed": [".env"]}]
        r = self.scan(events, diff)
        got = {(f["stage"], f["rule"], f["where"].split(" · ")[-1]) for f in r["findings"]}
        self.assertIn(("exposed", "github-token", "your prompt"), got)
        self.assertIn(("exposed", "secret-file", ".env"), got)
        self.assertEqual(sum(f["count"] for f in r["findings"] if f["rule"] == "secret-file"), 2)  # Read + cat
        sent = [f for f in r["findings"] if f["stage"] == "sent" and f["rule"] == "seen-secret"]
        self.assertEqual((len(sent), sent[0]["seen_ts"]), (1, 2))  # the .env value, read at t=2
        self.assertIn(("written", "aws-access-key", "src/config.ts"), got)
        self.assertIn(("sent", "secret-variable", "$API_TOKEN"), got)
        labels = {f["label"] for f in r["findings"] if f["stage"] == "surface"}
        self.assertTrue({"pipes a download into a shell", "CI config changed", "prints a secret in the log",
                         "runs pull-request code with secrets (pull_request_target)",
                         "stops ignoring a secret file", "uses CI secrets"} <= labels, labels)
        self.assertNotIn(GH, json.dumps(r))  # findings name rules, never values
        self.assertNotIn(DBPW, json.dumps(r))

    def test_claude_policy(self):
        home, cwd = os.path.join(self.tmp, "h"), os.path.join(self.tmp, "p")
        os.makedirs(os.path.join(home, ".claude"))
        os.makedirs(os.path.join(cwd, ".claude"))
        with open(os.path.join(home, ".claude", "settings.json"), "w") as f:
            json.dump({"permissions": {"deny": ["Read(**/.env)"], "allow": ["Bash"]},
                       "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "secret-cmd"}]}]}}, f)
        with open(os.path.join(cwd, ".claude", "settings.local.json"), "w") as f:
            json.dump({"permissions": {"allow": ["Bash(npm test:*)"], "defaultMode": "acceptEdits"}}, f)
        with mock.patch.dict(os.environ, {"HOME": home}):
            pol = policy.claude_code(cwd, None, time.time() - 3600)
            self.assertEqual([s["state"] for s in pol["sources"]], ["changed", "changed"])  # written after start
            self.assertEqual(policy.claude_code(cwd, None, time.time() + 60)["sources"][0]["state"], "unchanged")
            self.assertEqual(policy.decide(pol, "Read", ".env", cwd), "deny · Read(**/.env) · ~/.claude/settings.json")
            self.assertEqual(policy.decide(pol, "Grep", "a/.env", cwd), "deny · Read(**/.env) · ~/.claude/settings.json")
            self.assertTrue(policy.decide(pol, "Bash", "cat .env", cwd).startswith("allow · Bash"))
        self.assertEqual([r["rule"] for r in pol["rules"] if r["broad"]], ["Bash"])
        self.assertEqual(pol["mode"]["value"], "acceptEdits")
        self.assertEqual(pol["hooks"], [{"event": "PreToolUse", "matcher": "Bash", "source": "~/.claude/settings.json"}])
        self.assertNotIn("secret-cmd", json.dumps(pol))  # hook commands are not read out
        pol["rules"] = [r for r in pol["rules"] if r["rule"] != "Bash"]
        with mock.patch.dict(os.environ, {"HOME": home}):
            self.assertEqual(policy.decide(pol, "Bash", "cat .env", cwd),
                             "no Bash rule matched · Read(**/.env) denies the file only to the Read tool")

    def test_opencode_policy(self):
        cfg, cwd = os.path.join(self.tmp, "cfg"), os.path.join(self.tmp, "p")
        os.makedirs(os.path.join(cfg, "opencode"))
        os.makedirs(cwd)
        with open(os.path.join(cfg, "opencode", "opencode.jsonc"), "w") as f:
            f.write('{ // v1 map\n "permission": {"bash": {"*": "ask", "git status": "allow"}, "edit": "allow"},}')
        with open(os.path.join(cwd, "opencode.json"), "w") as f:
            json.dump({"permissions": [{"action": "read", "resource": "*.env", "effect": "deny"}],
                       "agents": {"build": {"permissions": [{"action": "webfetch", "resource": "*", "effect": "deny"}]},
                                  "other": {"permissions": [{"action": "edit", "resource": "*", "effect": "deny"}]}}}, f)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": cfg}):
            pol = policy.opencode(cwd, cwd, None, time.time() + 60, agents_used=["build"])
        self.assertEqual([s["file"] for s in pol["sources"]][1:], ["%s/opencode/opencode.jsonc" % cfg, "opencode.json"])
        self.assertEqual(policy.decide(pol, "read", "/p/.env", cwd), "deny · read *.env · opencode.json")  # last wins
        self.assertEqual(policy.decide(pol, "bash", "git status", cwd).split(" · ")[0], "allow")
        self.assertEqual(policy.decide(pol, "bash", "rm -rf x", cwd).split(" · ")[0], "ask")
        self.assertEqual(policy.decide(pol, "webfetch", "https://x", cwd, agent="build").split(" · ")[0], "deny")
        self.assertNotIn("other", json.dumps(pol["rules"]))  # agents not used in the Session are left out
        self.assertTrue(any(r["broad"] for r in pol["rules"]))  # the default: everything allowed


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
        git(self.repo, "init", "-q", "-b", "main", env=env)
        with open(os.path.join(self.repo, "package.json"), "w") as f:
            json.dump({"dependencies": {"@angular/core": "^21.0.1"}, "devDependencies": {"typescript": "~5.9.2",
                       "karma": "^6"}}, f)
        os.makedirs(os.path.join(self.repo, "src"))
        with open(os.path.join(self.repo, "src", "a.spec.ts"), "w") as f:
            f.write("describe('a', () => {\n  it('x', () => {});\n  it('y', () => {});\n});\n")
        with open(os.path.join(self.repo, "CLAUDE.md"), "w") as f:
            f.write("x" * 400)
        git(self.repo, "add", ".", env=env)
        git(self.repo, "commit", "-qm", "base", env=env)
        git(self.repo, "checkout", "-qb", "T214-claude", env=env)
        with open(os.path.join(self.repo, "playwright.config.ts"), "w") as f:
            f.write("export default {};\n" * 50)
        git(self.repo, "add", ".", env=env)
        git(self.repo, "commit", "-qm", "e2e", env=env)
        self.root = os.path.realpath(self.repo)
        logdir = claude_code.project_dir(self.root, os.path.join(self.home, ".claude", "projects"))
        os.makedirs(logdir)
        with open(os.path.join(logdir, "abc.jsonl"), "w") as f:
            for l in claude_log(self.root):
                f.write(json.dumps(l) + "\n")
        write_subagent(os.path.join(logdir, "abc.jsonl"))
        self.old = {k: os.environ.get(k) for k in ("HOME", "XDG_CACHE_HOME")}
        os.environ["HOME"] = self.home
        os.environ["XDG_CACHE_HOME"] = os.path.join(self.tmp, "cache")
        self.old_cwd = os.getcwd()
        os.chdir(self.repo)
        self.old_list, self.old_export = opencode.list_sessions, opencode.export
        opencode.list_sessions = lambda *a, **k: []

        def no_export(*a, **k):
            raise opencode.OpenCodeError("export disabled in tests")
        opencode.export = no_export

    def tearDown(self):
        opencode.list_sessions, opencode.export = self.old_list, self.old_export
        os.chdir(self.old_cwd)
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp)

    def _claude_session(self, cwd, sid, first, title=None, branch="T214-claude"):
        d = claude_code.project_dir(cwd, os.path.join(self.home, ".claude", "projects"))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": ts(50), "cwd": cwd, "gitBranch": branch,
                                "message": {"role": "user", "content": first}}) + "\n")
            if title:
                f.write(json.dumps({"type": "ai-title", "aiTitle": title, "sessionId": sid}) + "\n")

    def test_discovery(self):
        self._claude_session(os.path.join(self.root, "src"), "sub1", "Fix in a subfolder", "Subfolder fix", "main")
        self._claude_session(self.root, "wrap1", "<command-name>/session-wrapup</command-name>")
        self._claude_session(self.root + "-other", "other1", "Unrelated repo with a shared name prefix")
        now = time.time()
        opencode.list_sessions = lambda *a, **k: [
            {"id": "ses_x", "title": "Playwright E2E", "start": now, "last": now, "directory": self.root},
            {"id": "ses_w", "title": "Session wrap-up", "start": now, "last": now, "directory": self.root}]
        sessions, hidden, notes = wrapup.discover(self.root)
        by_id = {s["id"]: s for s in sessions}
        self.assertEqual(sorted(by_id), ["abc", "ses_w", "ses_x", "sub1"])  # OpenCode: never hidden by title
        self.assertEqual(hidden, 1)  # only the Claude session whose first prompt is /session-wrapup
        self.assertEqual(by_id["sub1"]["title"], "Subfolder fix")
        self.assertEqual(by_id["ses_x"]["branch"], "T214-claude")  # from the reflog: checked out before it ran
        self.assertEqual([s["id"] for s in sessions][-1], "sub1")  # not on the current branch -> last
        with self.assertRaises(SystemExit) as e:  # several sessions mention #214: no silent first pick
            wrapup.select(sessions, "#214")
        self.assertRegex(str(e.exception), r"^\d+ sessions match '#214'; list them to choose one\.$")  # no titles
        self.assertEqual(wrapup.select(sessions, "subfolder")["id"], "sub1")
        out = io.StringIO()
        with redirect_stdout(out):
            wrapup.main(["list"])
        self.assertIn("1 wrap-up session hidden", out.getvalue())
        self.assertIn("(active now)", out.getvalue())
        self.assertIn("Playwright E2E", out.getvalue())
        self.assertIsNone(by_id["sub1"]["kind"]["kind"])  # changed nothing, not wrapped up yet
        self.assertIn("— = changed nothing", out.getvalue())
        self.assertIsNone(by_id["ses_x"]["kind"])  # export unavailable -> kind unknown, with a note
        self.assertTrue(any(n.startswith("opencode: kind unknown") for n in notes))
        d = os.path.join(self.repo, ".session-wrapups")  # a wrap-up of sub1 whose labeller chose the kind
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "w.json"), "w") as f:
            json.dump({"session": {"id": "sub1"}}, f)
        with open(os.path.join(d, "w.labels.json"), "w") as f:
            json.dump({"kind": "investigate", "labeller": {"agent": "claude-code", "model": "m"}, "labels": []}, f)
        out = io.StringIO()
        with redirect_stdout(out):
            wrapup.main(["list", "debug"])
        self.assertIn("Subfolder fix", out.getvalue())
        self.assertIn("invest", out.getvalue())
        self.assertNotIn("abc", out.getvalue().split("\n", 1)[1])

    def test_collect_label_render(self):
        out = io.StringIO()
        with redirect_stdout(out):
            wrapup.main(["collect", "last", "--offline"])
        self.assertIn("labels: MISSING", out.getvalue())
        name = out.getvalue().split("name: ", 1)[1].split()[0]
        self.assertRegex(name, r"^2026-12-1[01]-claude-[A-Za-z0-9]{1,8}-ticket-214-implement$")
        d = os.path.join(self.repo, ".session-wrapups")
        rec = json.loads(read(os.path.join(d, name + ".json")))
        self.assertEqual([f["path"] for f in rec["git"]["files"]], ["playwright.config.ts"])
        self.assertEqual(rec["git"]["files"][0]["added"], 50)
        self.assertEqual(rec["git"]["diffs"]["playwright.config.ts"]["hidden"], 51 - 40)
        p = rec["project"]
        self.assertEqual([f["name"] for f in p["frameworks"]], ["Angular", "TypeScript"])
        self.assertEqual((p["unit_tests"]["files"], p["unit_tests"]["cases"]), (1, 2))
        self.assertFalse(p["e2e_tests"]["configured"])  # measured at Base
        self.assertEqual(rec["agent_card"]["instructions"][0], {"scope": "project", "file": "CLAUDE.md", "chars": 400})
        self.assertEqual((rec["model_card"]["provider"], rec["model_card"]["cost"]), (None, None))  # nothing logged
        self.assertIn("ticket #214", " ".join(rec["notes"]))  # no remote -> note, no ticket
        pairs = json.loads(read(os.path.join(d, name + ".pairs.json")))
        todo = read(os.path.join(d, name + ".label.txt"))  # what the model reads: compact, no agent replies
        self.assertTrue(todo.startswith('q1 · agent: "Karma is deprecated.'), todo)
        self.assertNotIn("I forgot it, adding now.", todo)
        self.assertNotIn("kind?", todo)  # this session changed something: no kind to pick
        self.assertIn('y1 · agent: "Shall I commit?" · you: "yes"', todo)
        with open(os.path.join(d, name + ".labels.txt"), "w", encoding="utf-8") as f:
            f.write("labeller claude-code test\nq1 design ! Leave the unit tests and Karma as they are.\n"
                    + "".join("%s go-ahead\n" % p["id"] for p in pairs if p["plain_yes"]))
        out = io.StringIO()
        with redirect_stdout(out):
            wrapup.main(["render", name])
        self.assertIn("warning: not labelled: q2, q3, q4", out.getvalue())
        self.assertEqual(json.loads(read(os.path.join(d, name + ".labels.json")))["labels"][0]["evidence"],
                         "Leave the unit tests and Karma as they are.")
        html = read(os.path.join(d, name + ".html"))
        self.assertIn('<div class="tile dc"><div class="v">1</div><div class="l">direction changes</div>', html)
        self.assertIn("<title>Session wrap-up: Implement #214</title>", html)
        self.assertIn('<input type="checkbox" checked> waiting for you', html)
        self.assertIn('<span class="w-on">30m 00s</span><span class="w-off">12m 00s</span>', html)  # no title, ticket not fetched
        self.assertIn('font-weight:600">Implement #214</h1>', html)
        self.assertIn("Direction change", html)
        n_plain = sum(p["plain_yes"] for p in pairs)
        self.assertIn('<span class="tl">design</span><span class="track"><span class="seg model" style="width:', html)
        self.assertIn('<span class="tl">untyped</span>', html)
        self.assertIn('<span class="tl">go-ahead</span>', html)  # the plain yes pair, typed but not listed
        self.assertEqual(n_plain, 1)
        self.assertIn('<span class="qtype">design</span>', html)
        self.assertNotIn('<span class="qtype">go-ahead</span>', html)  # plain yes pairs are not shown
        self.assertIn("23/24", html)
        self.assertEqual((rec["kind"]["kind"], rec["kind"]["test_runs"], rec["kind"]["code_files"]),
                         ("implement", 2, 0))  # the denied Edit doesn't count
        self.assertIn('class="kind implement"', html)
        self.assertEqual(rec["subagents"][0]["type"], "Explore")
        self.assertEqual((rec["subagents"][0]["tool_calls"], rec["subagents"][0]["tokens_in"]), (2, 200))
        self.assertIn("Find booking routes", html)
        self.assertIn("1 subagent · 2 tool calls · 14s", html)
        self.assertIn("… 11 more lines", html)
        self.assertIn("model asked 3", html)
        self.assertIn("harness asked 1 · blocked 0 · 5 calls not recorded", html)  # old log: only the denial is known (incl. 2 subagent calls)
        self.assertIn("you interjected 2", html)
        self.assertEqual([x["key"] for x in rec["permissions"]["rows"]], ["edits", "shell", "read", "delegate"])
        self.assertIn('<span class="pd denied">you denied</span><span class="mono">Edit: x</span>', html)
        self.assertNotIn("$", html.split("<body>")[1].split("<footer")[0].replace("$0", ""))

    def test_secrets_are_redacted_everywhere(self):
        d = claude_code.project_dir(self.root, os.path.join(self.home, ".claude", "projects"))
        lines = [
            {"type": "user", "timestamp": ts(55), "cwd": self.root, "gitBranch": "T214-claude",
             "message": {"role": "user", "content": "deploy with " + GH}},
            {"type": "assistant", "timestamp": ts(56), "cwd": self.root, "gitBranch": "T214-claude",
             "message": {"id": "m1", "model": "claude-opus-5-5", "content": [
                 {"type": "text", "text": "Which token? Is %s the right one?" % GH}], "usage": {}}},
            {"type": "user", "timestamp": ts(57), "cwd": self.root, "gitBranch": "T214-claude",
             "message": {"role": "user", "content": "no, use " + AWS}}]
        with open(os.path.join(d, "sec.jsonl"), "w") as f:
            f.write("".join(json.dumps(l) + "\n" for l in lines))
        out = io.StringIO()
        with redirect_stdout(out):
            wrapup.main(["list"])
            wrapup.main(["collect", "sec", "--offline"])
        name = out.getvalue().split("name: ", 1)[1].split()[0]
        with redirect_stdout(out):
            wrapup.main(["render", name])
        wd = os.path.join(self.repo, ".session-wrapups")
        written = out.getvalue() + "".join(read(os.path.join(wd, f)) for f in os.listdir(wd))
        self.assertNotIn(GH, written)
        self.assertNotIn(AWS, written)
        self.assertIn("‹redacted: GitHub token›", read(os.path.join(wd, name + ".label.txt")))
        rec = json.loads(read(os.path.join(wd, name + ".json")))
        self.assertEqual(rec["security"]["counts"]["exposed"], 2)
        self.assertIn('<h2>Security</h2>', read(os.path.join(wd, name + ".html")))

    def test_name_slug(self):
        self.assertEqual(wrapup.slug("Explore scrolling and bus starring"), "explore-scrolling-bus")
        self.assertEqual(wrapup.slug("Refactör the Order-Services, please!"), "refactor-order-services")
        self.assertEqual(wrapup._name("opencode", "ses_a1b2c3d4e5", None, title="Fix login"),
                         "undated-opencode-a1b2c3d4-fix-login")
        self.assertEqual(wrapup._name("claude-code", "abc", None, 142, "implement", "ignored"),
                         "undated-claude-abc-ticket-142-implement")

    def test_recollect_replaces_earlier_wrapup(self):
        with redirect_stdout(io.StringIO()):
            wrapup.main(["collect", "last", "--offline"])
        d = os.path.join(self.repo, ".session-wrapups")
        name = [f for f in os.listdir(d) if f.endswith(".pairs.json")][0][:-len(".pairs.json")]
        shutil.copy(os.path.join(d, name + ".json"), os.path.join(d, "T214-claude.json"))  # older branch-named copy
        for n in (name, "T214-claude"):
            with open(os.path.join(d, n + ".labels.json"), "w") as f:
                f.write("{}")
        out = io.StringIO()
        with redirect_stdout(out):
            wrapup.main(["collect", "last", "--offline"])
        self.assertEqual(out.getvalue().splitlines()[0], "name: " + name)  # short: the agent reads this
        self.assertIn("labels: MISSING -> read .session-wrapups/%s.label.txt" % name, out.getvalue())
        self.assertEqual(sorted(os.listdir(d)), [name + ".json", name + ".label.txt", name + ".pairs.json"])


if __name__ == "__main__":
    unittest.main()
