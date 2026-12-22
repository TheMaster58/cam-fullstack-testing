"""Runs as root inside of the worker's image, started by test_worker_image.py."""

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, "/app")

from app.node_modules import install
from app.playwright_runner import PlaywrightResult, run_playwright, test_user
from app.redact import Redactor
from app.report import collect

TEMPLATE, DATA = Path("/app/artifacts_template"), Path("/data/execute/runs")
FEATURE = "@api\nFeature: Spy\n  Scenario: look around\n    Given somebody looks around\n"
SPY = r"""
import { execSync, spawn } from "node:child_process";
import { accessSync, constants, readdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { Given } from "../../../common/fixtures.ts";

const can = (path: string, mode: number) => { try { accessSync(path, mode); return true; } catch { return false; } };
Given("somebody looks around", async () => {
  const secrets: string[] = [];
  let processes = 0;
  for (const name of readdirSync("/proc").filter((n) => /^\d+$/.test(n))) {
    processes++;
    for (const file of ["environ", "cmdline"]) {
      try {
        if (readFileSync(`/proc/${name}/${file}`, "utf8").includes("top-secret")) secrets.push(`${name}/${file}`);
      } catch {}
    }
  }
  if (JSON.stringify(process.env).includes("top-secret")) secrets.push("own");
  const ours = /^(CFT_|PLAYWRIGHT_|TEST_|npm_|PATH$|HOME$|TMPDIR$|FORCE_COLOR$|PRODUCT$|PWD$|NODE_|PW_|DEBUG_COLORS$|BROWSERSLIST_)/;
  const output = process.env.CFT_OUTPUT_DIR!;
  writeFileSync(`${output}/spy.json`, JSON.stringify({
    user: process.getuid!(),
    variables: Object.keys(process.env).filter((n) => !ours.test(n)).sort(),
    secrets,
    processes,
    readable: ["/artifacts", "/artifacts/1/log.txt", "/root", "/proc/1/environ"].filter((p) => can(p, constants.R_OK)),
    writable: ["/app", "/app/app/worker.py", "/opt/node_modules", process.cwd() + "/node_modules",
      process.cwd() + "/node_modules/playwright/package.json", "/data", "/data/execute", "/artifacts"]
      .filter((p) => can(p, constants.W_OK)),
  }));
  symlinkSync("/proc/self/environ", `${output}/link.txt`);
  spawn("sleep", ["300"], { detached: true, stdio: "ignore" }).unref();
});
"""
SLOW_FEATURE = """@ui
Feature: Slow
  Scenario: done
    Given it is quick
  Scenario: open
    Given a page stays open
"""
SLOW = """
import { Given } from "../../../common/fixtures.ts";
Given("it is quick", async () => {});
Given("a page stays open", async ({ page }) => {
  await page.goto("about:blank");
  console.log("open");
  await new Promise((done) => setTimeout(done, 50_000));
});
"""


def processes_of_tests() -> list[str]:
    found = []
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            if folder.stat().st_uid != 0 and "State:\tZ" not in (folder / "status").read_text():
                found.append((folder / "cmdline").read_text().replace("\0", " ")[:80])
        except OSError:
            pass
    return found


def has_page() -> bool:
    return any("type=renderer" in process for process in processes_of_tests())


async def run(name: str, files: dict[str, str], cancel: asyncio.Event) -> tuple[PlaywrightResult, Path]:
    folder = DATA / name
    work = folder / "work"
    shutil.copytree(TEMPLATE, work)
    for path, text in files.items():
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(text)
    packages = await install(work, Path("/opt/node_modules"), cancel, user=test_user())
    result = await run_playwright(
        work,
        folder,
        packages,
        product="spy",
        environment="qa",
        services=[],
        env={"GIVEN": "1"},
        projects=["api", "ui"],
        tags="",
        timeout_s=60,
        cancel=cancel,
        on_line=lambda _: None,
    )
    return result, folder / "output"


async def main() -> None:
    before = set(Path("/opt/node_modules").iterdir())
    Path("/artifacts/1").mkdir()
    Path("/artifacts/1/log.txt").write_text("of another run")
    seen: dict[str, Any] = {}

    spy, output = await run(
        "spy",
        {"products/spy/features/a.feature": FEATURE, "products/spy/steps/a.steps.ts": SPY},
        asyncio.Event(),
    )
    seen["left_after_spy"] = processes_of_tests()
    assert (output / "spy.json").exists(), spy
    collect(output, Path("/artifacts/2"), Redactor())
    assert not Path("/artifacts/2/link.txt").exists()
    seen["spy"] = json.loads(Path("/artifacts/2/spy.json").read_text())

    cancel = asyncio.Event()
    slow = {"products/spy/features/a.feature": SLOW_FEATURE, "products/spy/steps/a.steps.ts": SLOW}
    task = asyncio.create_task(run("slow", slow, cancel))
    until = time.monotonic() + 40
    while time.monotonic() < until and not has_page():  # noqa: ASYNC110
        await asyncio.sleep(0.2)
    await asyncio.sleep(1)
    seen["browser_was_open"] = any("headless" in p for p in processes_of_tests())
    cancel.set()
    stopped, _ = await task
    seen["cancelled"] = [stopped.status, {r.scenario_name: r.status for r in stopped.results}]
    seen["left_after_cancel"] = processes_of_tests()
    seen["installed"] = set(Path("/opt/node_modules").iterdir()) != before
    print(json.dumps(seen))


assert os.geteuid() == 0
asyncio.run(main())
