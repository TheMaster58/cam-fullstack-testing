"""Phase 0 trials. Runs in the container built from the Dockerfile next to it; results: docs/trial-notes.md.

docker build -t cft-trial spikes
docker run --rm -e CAM_TEST_GITHUB_TOKEN -v "<repo>/spikes/_out:/out" cft-trial
"""

import asyncio
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

OUT, DATA = Path("/out"), Path("/data")
ALLOWED = {"PATH": os.environ["PATH"], "HOME": "/home/pwuser", "PLAYWRIGHT_BROWSERS_PATH": "/ms-playwright"}


def sh(*cmd, cwd=None, **kw):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True, **kw).stdout.strip()


def worktree() -> Path:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@localhost"]
    repo, mirror, tree = DATA / "src", DATA / "mirror", DATA / "run" / "work"
    shutil.copytree("/spikes/template", repo)
    sh("git", "init", "-qb", "main", cwd=repo)
    sh("git", "add", "-A", cwd=repo)
    sh(*git, "commit", "-qm", "x", cwd=repo)
    sh("git", "clone", "-q", "--mirror", str(repo), str(mirror))
    sh("git", "worktree", "add", "-q", "--detach", str(tree), "main", cwd=mirror)
    return tree


def run_tests(tree: Path) -> dict:
    """Trials 2 and 3: a linked node_modules, and tests as pwuser in a copy of the worktree."""
    copy, output = DATA / "run" / "tests", DATA / "run" / "output"
    shutil.copytree(tree, copy, ignore=shutil.ignore_patterns(".git"))
    (copy / "node_modules").symlink_to("/opt/template/node_modules")
    output.mkdir()
    sh("chown", "-Rh", "pwuser:pwuser", str(copy), str(output))
    result = {}
    env = {**ALLOWED, "CFT_OUTPUT_DIR": str(output), "TRIAL_WORKTREE": str(tree)}
    for name, cmd in {"bddgen": ["npx", "bddgen"], "playwright": ["npx", "playwright", "test"]}.items():
        started = time.monotonic()
        done = subprocess.run(cmd, cwd=copy, env=env, user="pwuser", group="pwuser", extra_groups=[],
                              capture_output=True, text=True, timeout=90)
        result[name] = {"exit": done.returncode, "s": round(time.monotonic() - started, 1),
                        "log": (done.stdout + done.stderr)[-600:]}
    report = output / "report.json"
    result["stats"] = json.loads(report.read_text())["stats"] if report.exists() else None
    secrets = output / "secrets.json"
    result["test_code_saw"] = json.loads(secrets.read_text()) if secrets.exists() else None
    return result


def serve(handler, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


# A sandboxed page has no localStorage, and the report stops without it.
SHIM = """<script>(() => { const make = () => { const m = new Map(); return {
  getItem: k => m.get(k) ?? null, setItem: (k, v) => void m.set(k, String(v)), removeItem: k => void m.delete(k),
  clear: () => m.clear(), key: i => [...m.keys()][i] ?? null, get length() { return m.size; } }; };
  for (const n of ["localStorage", "sessionStorage"]) Object.defineProperty(window, n, { value: make() });
})()</script>"""


def report() -> dict:
    """Trial 4: the HTML report with and without the sandbox header."""
    results = {}
    html = DATA / "run" / "output" / "html"
    page = (html / "index.html").read_text()
    (html / "shim.html").write_text(page.replace("<head>", "<head>" + SHIM, 1))
    for port, policy, name in ((9001, None, "index.html"), (9002, "sandbox allow-scripts", "index.html"),
                               (9003, "sandbox allow-scripts", "shim.html")):
        class Handler(SimpleHTTPRequestHandler):
            csp = policy

            def __init__(self, *args):
                super().__init__(*args, directory=str(html))

            def end_headers(self):
                if self.csp:
                    self.send_header("Content-Security-Policy", self.csp)
                self.send_header("Set-Cookie", "session=top-secret")
                super().end_headers()

            def log_message(self, *args): ...

        serve(Handler, port)
        done = subprocess.run(["node", "/spikes/report.mjs", f"http://localhost:{port}/{name}",
                               str(OUT / f"report-{port}.png")], capture_output=True, text=True, timeout=60)
        results[f"{policy or 'no header'}: {name}"] = json.loads(done.stdout) if done.returncode == 0 else done.stderr[-500:]
    return results


class App(BaseHTTPRequestHandler):
    """A page that knows the user only if the browser session was prepared."""

    def do_GET(self):
        name = "Ada-7781" if "session=prepared" in (self.headers.get("Cookie") or "") else "Please sign in"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(f"<h1>{name}</h1>".encode())

    def log_message(self, *args): ...


WRAPPER = """#!/bin/sh
{ echo "cwd=$(pwd)"; echo "user=$(id -un)"; env | cut -d= -f1 | sort | tr '\\n' ' '; } > /tmp/mcp-info
exec setpriv --reuid=pwuser --regid=pwuser --init-groups env -i PATH="$PATH" HOME=/home/pwuser \\
  PLAYWRIGHT_BROWSERS_PATH=/ms-playwright playwright-mcp "$@"
"""


async def mcp(tree: Path) -> dict:
    """Trial 1: Playwright MCP with a prepared session, driven by Copilot."""
    from cam._sdk import CopilotSdkClient
    from cam.context import RunContext
    from cam.spec import AgentSpec, SessionSpec

    serve(App, 9100)
    private = DATA / "run" / "private"
    private.mkdir()
    cookie = {"name": "session", "value": "prepared", "domain": "localhost", "path": "/", "expires": -1,
              "httpOnly": True, "secure": False, "sameSite": "Lax"}
    (private / "state.json").write_text(json.dumps({"cookies": [cookie], "origins": []}))
    snapshots = tree / ".playwright-mcp"
    snapshots.mkdir()
    sh("chown", "-R", "pwuser", str(private), str(snapshots))
    wrapper = Path("/usr/local/bin/cft-playwright-mcp")
    wrapper.write_text(WRAPPER)
    wrapper.chmod(0o755)
    chromium = next(Path("/ms-playwright").glob("chromium-*/chrome-linux*/chrome"))
    server = {"type": "stdio", "command": str(wrapper), "tools": ["*"], "env": {}, "args": [
        "--headless", "--isolated", "--no-sandbox", "--storage-state", "../private/state.json",
        # Agents may ask for a snapshot as a file. By default it lands in /tmp, which CAM does not let them read.
        "--output-dir", ".playwright-mcp", "--executable-path", str(chromium)]}
    agent = AgentSpec(name="explorer", display_name=None, description=None, prompt="You explore web pages.",
                      prompt_version_id=uuid4(), model=None, reasoning_effort=None, infer=True, custom_tools=[],
                      mcp_tool_names=["playwright-browser_navigate", "playwright-browser_snapshot"],
                      builtin_tools=["view", "glob", "grep", "rg"], mcp_servers=["playwright"], skills=[])
    events, cancel = [], asyncio.Event()
    # MCP servers get a copy of this environment, so secrets must be gone before Copilot starts.
    github_token = os.environ.pop("CAM_TEST_GITHUB_TOKEN")

    async def token(reason): return github_token
    async def emit(type, data): ...

    client, started = CopilotSdkClient(), time.monotonic()
    result = {"chromium": str(chromium)}
    await client.start()
    result["copilot_start_s"] = round(time.monotonic() - started, 1)
    try:
        result["answer"] = await client.run(
            SessionSpec(agent, [], {"playwright": server}, {}, []),
            "Open http://localhost:9100 in the browser and reply with the exact text of its heading."
            + os.environ.get("EXTRA", ""),
            workdir=tree, skills_dir=None, token_provider=token, on_event=events.append, cancel=cancel,
            ctx_factory=lambda name: RunContext("r", 1, name, tree, {}, emit, cancel), timeout_s=90)
    except Exception as exc:
        result["error"] = repr(exc)[:500]
    finally:
        await client.stop()
    result["tools"] = [e.data.get("tool") for e in events if e.type == "tool.start"]
    result["order"] = [f"{e.type} {e.data.get('tool')}" for e in events if e.type.startswith("tool.")]
    result["tool_results"] = [str(e.data.get("result"))[:700] for e in events if e.type == "tool.end"]
    result["tool_errors"] = [str(e.data)[:400] for e in events if e.type == "tool.error"]
    info = Path("/tmp/mcp-info")
    result["mcp_process"] = info.read_text() if info.exists() else None
    result["copilot_files"] = sh("sh", "-c", "du -sh /root/.cache/* /root/.copilot* 2>/dev/null || true")
    return result


async def main() -> None:
    os.environ["TRIAL_SECRET"] = "x"
    tree = worktree()
    if os.environ.get("ONLY") == "mcp":
        print(json.dumps({"mcp": await mcp(tree)}, indent=1))
        return
    tests, browser = await asyncio.gather(asyncio.to_thread(run_tests, tree), mcp(tree))
    results = {"tests": tests, "mcp": browser, "report": await asyncio.to_thread(report)}
    text = json.dumps(results, indent=1)
    (OUT / "results.json").write_text(text)
    print(text)


asyncio.run(main())
