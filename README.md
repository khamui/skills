# skills

Agent skills that work in both [Claude Code](https://code.claude.com) and [OpenCode](https://opencode.ai). Each top-level folder is one self-contained skill.

| Skill | What it does |
|---|---|
| [`session-wrapup`](session-wrapup/) | Turns a finished coding-agent session into a factual HTML wrap-up, for comparing agent + model runs on the same ticket. |

## Develop

```sh
git clone https://github.com/khamui/skills.git && cd skills
nix develop            # optional: Python 3, vermin, gh, glab, jq. Any Python ≥ 3.9 works without Nix.

# Make the working copy the installed skill, so edits are live on the next run:
mkdir -p ~/.claude/skills
ln -s "$PWD/session-wrapup" ~/.claude/skills/session-wrapup

python3 -m unittest discover -s session-wrapup/tests
vermin -t=3.9- --violations --no-tips session-wrapup/   # stays 3.9-compatible
```

Design notes for `session-wrapup`: [spec](session-wrapup/docs/spec.md), [glossary](session-wrapup/GLOSSARY.md), [decisions](session-wrapup/docs/adr/).

## Install

Requirements: `git` and Python ≥ 3.9 (`python3` or `python` on PATH). Optional: `gh` or `glab` (logged in) to show GitHub or GitLab tickets, and `opencode` to wrap up OpenCode sessions. Linux, macOS and WSL are supported; native Windows is not.

Copy or symlink the skill folder into a skills directory your agent reads:

| Agent | Global | Per project |
|---|---|---|
| Claude Code | `~/.claude/skills/` | `.claude/skills/` |
| OpenCode | `~/.config/opencode/skills/`, also reads `~/.claude/skills/` and `~/.agents/skills/` | `.opencode/skills/`, also `.claude/skills/` and `.agents/skills/` |

`~/.claude/skills/` covers both agents:

```sh
git clone https://github.com/khamui/skills.git ~/src/skills
mkdir -p ~/.claude/skills
ln -s ~/src/skills/session-wrapup ~/.claude/skills/session-wrapup
```

Update with `git -C ~/src/skills pull`.

## License

MIT
