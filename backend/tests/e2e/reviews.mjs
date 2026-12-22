// Started by test_reviews.py
import { createRequire } from "node:module";
const task = JSON.parse(process.argv[2]);
const { chromium, expect } = createRequire(`${task.packages}/`)("@playwright/test");

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1200, height: 900 } });
await context.addCookies([{ ...task.cookie, url: task.url, httpOnly: true, sameSite: "Lax" }]);
const page = await context.newPage();
page.setDefaultTimeout(10_000);
const problems = [];
page.on("pageerror", (error) => problems.push(error.message));
page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
let shots = 0;
const shot = () => page.screenshot({ path: `${task.shots}/${++shots}.png`, fullPage: true });
const button = (name) => page.getByRole("button", { name, exact: true });
const tab = (name) => page.getByRole("tab", { name }).click();
const slow = { timeout: 30_000 };

try {
  await page.goto(`${task.url}/products`);
  await page.getByRole("link", { name: "Orders" }).click();
  await page.getByRole("tab", { name: "Suites" }).click();
  await page.getByRole("button", { name: /^Generate/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Instructions").fill("Only the public page");
  await shot();
  await dialog.getByRole("button", { name: "Generate" }).click();

  await expect(page.getByRole("heading", { name: "First plan" })).toBeVisible(slow);
  await tab("Activity");
  await expect(page.getByText("I have a plan.")).toBeVisible();
  await shot();
  await button("Request changes").click();
  await dialog.getByLabel("What should change?").fill("Name the risks");
  await dialog.getByRole("button", { name: "Request changes" }).click();
  await tab("Result");
  await expect(page.getByRole("heading", { name: "Better plan" })).toBeVisible(slow);
  await shot();

  await page.goto(task.url);
  await page.getByRole("link", { name: /^Run #/ }).click(); // My reviews
  await tab("Comments (1)");
  await expect(page.getByText("Name the risks")).toBeVisible();
  await tab(/Changes/);
  await page.getByRole("button", { name: /Edit .*plan\.md/ }).click();
  await dialog.locator(".monaco-editor").first().click();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.type("Edited in the browser");
  await shot();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("+Edited in the browser")).toBeVisible();
  await shot();
  await button("Approve & merge").click();

  await page.getByRole("link", { name: /writer/ }).click();
  await tab("Result");
  await expect(page.getByText("with one scenario")).toBeVisible(slow);
  await tab(/Changes/);
  await expect(page.getByText("+Feature: Public page")).toBeVisible();
  await button("Approve & merge").click();
  await expect(button("Run tests now")).toBeVisible();
  await shot();
  await button("Run tests now").click();
  await expect(page.getByText("1 passed")).toBeVisible({ timeout: 40_000 });
  await shot();
  console.log(JSON.stringify({ problems }));
} catch (error) {
  await shot();
  console.error(error, problems);
  process.exitCode = 1;
} finally {
  await browser.close();
}
