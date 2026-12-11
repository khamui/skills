"""Stack-independent project facts, read at the Base commit."""
import json
import os
import re
import subprocess

from util import run

LANGS = {
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".py": "Python", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin",
    ".scala": "Scala", ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".fs": "F#", ".swift": "Swift",
    ".m": "Objective-C", ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".hpp": "C++",
    ".dart": "Dart", ".ex": "Elixir", ".exs": "Elixir", ".erl": "Erlang", ".clj": "Clojure",
    ".hs": "Haskell", ".ml": "OCaml", ".lua": "Lua", ".r": "R", ".jl": "Julia", ".zig": "Zig",
    ".nix": "Nix", ".sh": "Shell", ".bash": "Shell", ".vue": "Vue", ".svelte": "Svelte",
    ".html": "HTML", ".css": "CSS", ".scss": "SCSS", ".sass": "SCSS", ".less": "Less",
    ".sql": "SQL",
}
SKIP_DIRS = re.compile(r"(^|/)(node_modules|vendor|dist|build|out|target|\.git|coverage|"
                       r"\.next|\.angular|__pycache__|\.venv|venv)/")
TEST_FILE = re.compile(
    r"(\.(spec|test)\.[A-Za-z]+$)|((^|/)test_[^/]+\.py$)|([^/]+_test\.(py|go)$)|"
    r"((^|/)(tests?|__tests__|spec)/)|([^/]+Tests?\.(java|kt|cs)$)|(_spec\.rb$)")
E2E_FILE = re.compile(r"(^|/)(e2e|cypress|playwright|end-to-end)(/|\.)")
E2E_CONFIG = re.compile(r"(^|/)(playwright\.config\.[a-z]+|cypress\.config\.[a-z]+|cypress\.json|"
                        r"wdio\.conf\.[a-z]+|nightwatch\.conf\.[a-z]+|protractor\.conf\.[a-z]+)$")
E2E_NAMES = [("playwright", "Playwright"), ("cypress", "Cypress"), ("wdio", "WebdriverIO"),
             ("nightwatch", "Nightwatch"), ("protractor", "Protractor")]
CASES = [
    (re.compile(r"\.(ts|tsx|js|jsx|mjs|cjs|vue)$"), re.compile(r"^\s*(it|test)(\.each\([^)]*\))?\s*\(", re.M)),
    (re.compile(r"\.py$"), re.compile(r"^\s*(async\s+)?def test_", re.M)),
    (re.compile(r"\.go$"), re.compile(r"^func Test", re.M)),
    (re.compile(r"\.rs$"), re.compile(r"#\[(tokio::)?test\]")),
    (re.compile(r"\.(java|kt)$"), re.compile(r"@Test\b")),
    (re.compile(r"\.cs$"), re.compile(r"\[(Fact|Test|TestMethod|Theory)\]")),
    (re.compile(r"\.rb$"), re.compile(r"^\s*it\s+['\"]", re.M)),
    (re.compile(r"\.php$"), re.compile(r"function test\w+|@test\b")),
]
UNIT_RUNNERS = [("jest", "Jest"), ("vitest", "Vitest"), ("karma", "Karma"), ("jasmine", "Jasmine"),
                ("mocha", "Mocha"), ("pytest", "pytest")]
NPM_FRAMEWORKS = [("@angular/core", "Angular"), ("next", "Next.js"), ("nuxt", "Nuxt"),
                  ("@remix-run/react", "Remix"), ("@sveltejs/kit", "SvelteKit"), ("svelte", "Svelte"),
                  ("react", "React"), ("vue", "Vue"), ("solid-js", "Solid"), ("astro", "Astro"),
                  ("@nestjs/core", "NestJS"), ("express", "Express"), ("fastify", "Fastify"),
                  ("hono", "Hono"), ("electron", "Electron")]
PY_FRAMEWORKS = [("django", "Django"), ("fastapi", "FastAPI"), ("flask", "Flask"),
                 ("starlette", "Starlette")]
GO_FRAMEWORKS = [("gin-gonic/gin", "Gin"), ("labstack/echo", "Echo"), ("gofiber/fiber", "Fiber"),
                 ("go-chi/chi", "chi")]
RUST_FRAMEWORKS = [("axum", "Axum"), ("actix-web", "Actix Web"), ("rocket", "Rocket"),
                   ("tauri", "Tauri"), ("bevy", "Bevy")]


def _major(v):
    m = re.search(r"\d+(\.\d+)?", v or "")
    if not m:
        return None
    major = m.group(0).split(".")[0]
    return major if major != "0" else m.group(0)


def _ver(v):
    m = re.search(r"\d+(\.\d+)?", v or "")
    return m.group(0) if m else None


class Tree:
    """Tracked files and blob contents at one commit."""

    def __init__(self, root, commit):
        self.root, self.commit = root, commit
        out = run(["git", "ls-tree", "-r", "-l", "--full-tree", commit], cwd=root)
        self.files = {}
        for line in out.splitlines():
            meta, path = line.split("\t", 1)
            parts = meta.split()
            if parts[1] != "blob":
                continue
            size = int(parts[3]) if parts[3].isdigit() else 0
            self.files[path] = (parts[2], size)

    def read_many(self, paths, max_size=1_000_000):
        """{path: text} for paths, via one `git cat-file --batch`."""
        wanted = [p for p in paths if p in self.files and self.files[p][1] <= max_size]
        if not wanted:
            return {}
        data = "".join(self.files[p][0] + "\n" for p in wanted).encode()
        p = subprocess.run(["git", "cat-file", "--batch"], cwd=self.root, input=data,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
        buf, out, pos = p.stdout, {}, 0
        for path in wanted:
            nl = buf.index(b"\n", pos)
            header = buf[pos:nl].split()
            size = int(header[2]) if len(header) > 2 else 0
            out[path] = buf[nl + 1:nl + 1 + size].decode("utf-8", "replace")
            pos = nl + 1 + size + 1
        return out

    def read(self, path):
        return self.read_many([path]).get(path)


def _languages(source):
    counts = {}
    for path in source:
        lang = LANGS.get(os.path.splitext(path)[1].lower())
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    total = sum(counts.values()) or 1
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    return [{"name": n, "share": round(100 * c / total)} for n, c in ranked[:3] if 100 * c / total >= 5]


def _npm(text, frameworks, runtimes, tools):
    try:
        pkg = json.loads(text)
    except ValueError:
        return
    deps = {}
    for k in ("dependencies", "devDependencies", "peerDependencies"):
        deps.update(pkg.get(k) or {})
    for dep, name in NPM_FRAMEWORKS:
        if dep in deps:
            frameworks.append({"name": name, "version": _major(deps[dep])})
            if name in ("Next.js", "Nuxt", "SvelteKit", "Remix"):
                break  # meta-framework implies its UI library
            if name == "Angular":
                break
    if "typescript" in deps:
        frameworks.append({"name": "TypeScript", "version": _ver(deps["typescript"])})
    node = (pkg.get("engines") or {}).get("node")
    if node and _major(node):
        runtimes.append({"name": "Node", "version": _major(node)})
    for dep, name in UNIT_RUNNERS:
        if dep in deps or any(dep in k for k in deps):
            tools.add(name)


def _stack(tree):
    frameworks, runtimes, tools = [], [], set()
    names = tree.files
    root_files = {p for p in names if "/" not in p}
    manifests = [p for p in names if not SKIP_DIRS.search(p) and os.path.basename(p) in (
        "package.json", "pyproject.toml", "requirements.txt", "go.mod", "Cargo.toml", "Gemfile",
        "composer.json", "pom.xml", "build.gradle", "build.gradle.kts", ".nvmrc", ".node-version",
        ".python-version", ".ruby-version", "rust-toolchain.toml", "rust-toolchain")
        or p.endswith(".csproj")]
    # Prefer root manifests, then shallowest.
    manifests.sort(key=lambda p: (p.count("/"), p))
    texts = tree.read_many(manifests[:20])
    for path in manifests[:20]:
        text, base = texts.get(path) or "", os.path.basename(path)
        if base == "package.json":
            _npm(text, frameworks, runtimes, tools)
        elif base in ("pyproject.toml", "requirements.txt"):
            low = text.lower()
            for dep, name in PY_FRAMEWORKS:
                if re.search(r"(^|[\s\"'])%s\b" % dep, low, re.M):
                    frameworks.append({"name": name, "version": None})
                    break
            m = re.search(r"requires-python\s*=\s*[\"'][^\d]*(\d+\.\d+)", text)
            if m:
                runtimes.append({"name": "Python", "version": m.group(1)})
            if "pytest" in low:
                tools.add("pytest")
        elif base == "go.mod":
            m = re.search(r"^go (\d+\.\d+)", text, re.M)
            runtimes.append({"name": "Go", "version": m.group(1) if m else None})
            for dep, name in GO_FRAMEWORKS:
                if dep in text:
                    frameworks.append({"name": name, "version": None})
                    break
        elif base == "Cargo.toml":
            for dep, name in RUST_FRAMEWORKS:
                if re.search(r"^%s\s*=" % re.escape(dep), text, re.M):
                    frameworks.append({"name": name, "version": None})
                    break
        elif base == "Gemfile":
            if re.search(r"gem ['\"]rails['\"]", text):
                frameworks.append({"name": "Rails", "version": None})
        elif base == "composer.json":
            for dep, name in (("laravel/framework", "Laravel"), ("symfony/framework-bundle", "Symfony")):
                if dep in text:
                    frameworks.append({"name": name, "version": None})
                    break
        elif base in ("pom.xml", "build.gradle", "build.gradle.kts"):
            if "spring-boot" in text:
                frameworks.append({"name": "Spring Boot", "version": None})
        elif path.endswith(".csproj"):
            m = re.search(r"<TargetFramework>([^<]+)<", text)
            if m:
                runtimes.append({"name": ".NET", "version": m.group(1)})
        elif base in (".nvmrc", ".node-version") and path in root_files:
            if _major(text):
                runtimes.insert(0, {"name": "Node", "version": _major(text)})
        elif base == ".python-version" and path in root_files:
            runtimes.insert(0, {"name": "Python", "version": _ver(text)})
        elif base == ".ruby-version" and path in root_files:
            runtimes.insert(0, {"name": "Ruby", "version": _ver(text)})
        elif base.startswith("rust-toolchain"):
            runtimes.append({"name": "Rust", "version": _ver(text)})
    return _dedupe(frameworks), _dedupe(runtimes), sorted(tools)


def _dedupe(items):
    seen, out = set(), []
    for it in items:
        if it["name"] not in seen:
            seen.add(it["name"])
            out.append(it)
    return out


def facts(root, commit):
    tree = Tree(root, commit)
    source = [p for p in tree.files if not SKIP_DIRS.search(p)
              and os.path.splitext(p)[1].lower() in LANGS and ".min." not in p]
    texts = tree.read_many(source)
    loc = sum(t.count("\n") for t in texts.values())
    tests = [p for p in source if TEST_FILE.search(p)]
    unit = [p for p in tests if not E2E_FILE.search(p)]
    e2e = [p for p in tests if E2E_FILE.search(p)]

    def cases(paths):
        n = 0
        for p in paths:
            for ext, pat in CASES:
                if ext.search(p):
                    n += len(pat.findall(texts.get(p, "")))
                    break
        return n

    e2e_configs = [p for p in tree.files if E2E_CONFIG.search(p) and not SKIP_DIRS.search(p)]
    e2e_tool = None
    for key, name in E2E_NAMES:
        if any(key in os.path.basename(p) for p in e2e_configs):
            e2e_tool = name
            break
    frameworks, runtimes, tools = _stack(tree)
    return {
        "commit": commit,
        "languages": _languages(source),
        "frameworks": frameworks,
        "runtimes": runtimes,
        "source_files": len(source),
        "loc": loc,
        "unit_tests": {"files": len(unit), "cases": cases(unit), "runners": tools},
        "e2e_tests": {"files": len(e2e), "cases": cases(e2e), "tool": e2e_tool,
                      "configured": bool(e2e_configs)},
    }


def read_at(root, commit, path):
    try:
        return run(["git", "show", "%s:%s" % (commit, path)], cwd=root)
    except subprocess.CalledProcessError:
        return None
