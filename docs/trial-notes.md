# Trial results (Phase 0)

Run on 2026-12-22 in a container close to the future worker image: Playwright 1.66.1 (`noble`), `playwright-bdd` 10.0.0, `@playwright/mcp` 0.0.88, CAM 0.1.0. Repeat with [`spikes/trial.py`](../spikes/trial.py) after changing one of these versions.

| # | Question | Answer |
|---|---|---|
| 1 | Does Playwright MCP start in the agent's working folder and use a prepared browser session? | **Yes**, with the options below |
| 2 | Do `bddgen` and Playwright work with a linked `node_modules`? | **Yes** |
| 3 | Can tests run as `pwuser` without reaching the worker's secrets? | **Yes**, from a copy of the worktree |
| 4 | Does the HTML report work when sandboxed? | **Only with a small addition** |

## 1. Playwright MCP
```
playwright-mcp --headless --isolated --no-sandbox --storage-state ../private/state.json
               --output-dir .playwright-mcp --executable-path <the image's Chromium>
```
- `--executable-path`: the package brings an alpha version of Playwright that expects a browser the image does not have.
- `--no-sandbox`: Chromium's own sandbox does not start in Docker. `@playwright/test` turns it off by default too.
- `--output-dir`: agents sometimes ask for a page snapshot as a file. By default that file lands in `/tmp`, which CAM does not let agents read, and the agent then reports that the page is empty (2 of 11 runs). With the folder inside the working folder, and the `files.read` tools, 6 of 6 runs worked, 3 of them asking for a file. The folder must be writable for `pwuser` and ignored by Git.
- It is started through a wrapper that switches to `pwuser` and clears the environment, because some of its tools run code.

## 2. Secrets in the worker's environment
**Copilot passes its whole environment to every MCP server.** The trial's MCP server saw `CAM_TEST_GITHUB_TOKEN`. After removing a variable from `os.environ` before Copilot starts, MCP servers no longer get it (confirmed). A server running as root could still read the original values in `/proc/<worker>/environ`. So:
- The worker reads its settings, then removes the secret ones from `os.environ` before CAM starts.
- Every local MCP server runs through the wrapper, as `pwuser`.

## 3. Tests as an unprivileged user
- Started with `user="pwuser"` and only `PATH`, `HOME`, `PLAYWRIGHT_BROWSERS_PATH` and the `CFT_` variables. Test code that searched every `/proc/*/environ` found no secret.
- Tests run in a **copy** of the worktree without `.git`. If they could write to the worktree, they could point its `.git` file at a prepared repository, and the worker's next `git` command would run that repository's hooks as root. It also keeps generated files out of commits.
- Linking `node_modules` to the image's copy works; nothing is installed per run.

## 4. HTML report
- With `Content-Security-Policy: sandbox allow-scripts` the report cannot read our cookies, but it stops with an error because `localStorage` is missing.
- Adding a small script to `index.html` that provides an in-memory `localStorage` fixes that: details and screenshots appear. The one feature that fails is the button that copies an error as a prompt.
- Traces are offered as downloads; the viewer was not tested in the sandbox.

## 5. Other facts for the worker image
- The Copilot runtime (250 MB) is downloaded on first use. `python -m copilot download-runtime` puts it into the image.
- The image is about 4.3 GB, mostly browsers.
- TypeScript must stay at 5.x: `openapi-typescript` does not support 7.
