// Started by test_operation.py
import { createRequire } from "node:module";
const task = JSON.parse(process.argv[2]);
const { chromium, expect } = createRequire(`${task.packages}/`)("@playwright/test");

const browser = await chromium.launch();
const problems = [];
async function open(options) {
  const context = await browser.newContext({ viewport: { width: 1200, height: 900 }, ...options });
  await context.addCookies([{ ...task.cookie, url: task.url, httpOnly: true, sameSite: "Lax" }]);
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  return page;
}
const page = await open();
let shots = 0;
const shot = (of = page) => of.screenshot({ path: `${task.shots}/${++shots}.png`, fullPage: true });

try {
  await page.goto(task.url);
  await page.getByRole("button", { name: "Notifications, 7 new" }).click();
  await expect(page.getByRole("list", { name: "Notifications" }).getByRole("link")).toHaveCount(7);
  // Playwright also calls transparent things visible
  await expect(page.getByRole("dialog")).toHaveCSS("opacity", "1");
  await shot();
  await page.keyboard.press("Escape");
  await page.reload();
  await expect(page.getByRole("button", { name: "Notifications", exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Trends" }).click();
  const chart = page.getByRole("img", { name: /Pass rate/ });
  const box = await chart.boundingBox();
  await page.mouse.move(box.x + box.width - 60, box.y + 60);
  await expect(page.getByRole("status")).toContainText("100 %");
  await page.mouse.move(box.x + box.width / 2, box.y + 60);
  await expect(page.getByRole("status")).toContainText("of 41 passed in 1 run");
  await shot();
  await page.getByLabel("Period").selectOption("Last 7 days");
  await expect(page.getByRole("row", { name: /Pay/ }).first()).toContainText("3 of 3 runs");
  await shot();

  await page.getByRole("link", { name: "Audit log" }).click();
  await expect(page.getByRole("row", { name: /created suite All/ })).toBeVisible();
  await shot();

  const dark = await open({ colorScheme: "dark", viewport: { width: 420, height: 800 } });
  await dark.goto(`${task.url}/trends`);
  await expect(dark.getByRole("img", { name: /Pass rate/ })).toBeVisible();
  await shot(dark);
  console.log(JSON.stringify({ problems }));
} catch (error) {
  await shot();
  console.error(error, problems);
  process.exitCode = 1;
} finally {
  await browser.close();
}
