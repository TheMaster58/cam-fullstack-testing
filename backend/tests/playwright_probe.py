"""Opens the HTML report in a browser, as a signed-in person."""

from __future__ import annotations

import json
import subprocess
from http.cookiejar import Cookie
from pathlib import Path
from typing import Any

from tests.template.conftest import npm

SCRIPT = """
import { createRequire } from "node:module";
const { chromium } = createRequire(process.argv[2] + "/")("@playwright/test");
const [url, name, value] = process.argv.slice(3);
const browser = await chromium.launch();
const context = await browser.newContext();
await context.addCookies([{ name, value, url, httpOnly: true, sameSite: "Lax" }]);
const page = await context.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("response", (r) => r.status() >= 400 && errors.push(`${r.status()} ${new URL(r.url()).pathname}`));
await page.goto(url);
await page.getByText(/\\bbad\\b/).first().click({ timeout: 10000 });
await page.getByText(/expected status 201/).first().waitFor({ timeout: 10000 });
const origin = await page.evaluate(() => self.origin);
const read = () => { try { return document.cookie; } catch { return "blocked"; } };
const cookies = await page.evaluate(read);
const wrong = errors.filter((e) => !e.includes("favicon"));
console.log(JSON.stringify({ details: true, origin, cookies, errors: wrong }));
await browser.close();
"""


def open_report(url: str, cookie: Cookie, packages: Path) -> Any:
    done = subprocess.run(
        [npm("node"), "--input-type=module", "-", str(packages), url, cookie.name, cookie.value or ""],
        input=SCRIPT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)
