# 0001 — Scripts are Python 3.9+ stdlib, started by a launcher

The skill runs on machines we don't control, where the only safe assumptions are `git` and the coding agent itself. All extraction and rendering is written in Python 3 using only the standard library, kept compatible with 3.9. A small POSIX `sh` launcher (`bin/wrapup`) finds `python3` or `python` and checks that it is at least 3.9. On machines with Nix but no global Python it falls back to `nix shell nixpkgs#python3`; otherwise it exits with a clear message.

Python 3 is available on nearly every Linux distro and in WSL. On macOS, `/usr/bin/python3` (3.9) comes with the Xcode Command Line Tools, which any developer who uses `git` already has. The 3.9 limit follows from that macOS version.

## Considered options

- **Node 24 with native TypeScript type stripping**: nicer to write, but Node is not guaranteed. Claude Code's native installer no longer brings it, so the skill would fail on bare machines.
- **Go static binary per platform, downloaded from a GitHub release**: runs everywhere including native Windows, but needs a release pipeline and a network fetch on first run, and the code can't be edited in place.
- **POSIX sh + jq**: `jq` is not universal, and diff parsing plus HTML escaping become fragile.

## Consequences

- Native Windows is not supported (WSL is).
- No language features newer than 3.9 (no `match`, no `X | Y` type unions at runtime). nixpkgs no longer ships 3.9, so the dev shell uses current Python 3 plus `vermin --target=3.9`, and CI runs the tests on 3.9.
