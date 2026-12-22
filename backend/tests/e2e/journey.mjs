// Started by test_app.py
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

try {
  await page.goto(task.url);
  await expect(page.getByText("No tests have run yet")).toBeVisible();
  await page.getByRole("link", { name: "products", exact: true }).click();
  await page.getByRole("link", { name: "Orders" }).click();

  await page.getByRole("tab", { name: "Tests" }).click();
  await page.getByRole("link", { name: "all.feature" }).click();
  await expect(page.getByText("Scenario: The shop greets me")).toBeVisible();
  await shot();

  await page.getByRole("tab", { name: "Suites" }).click();
  await page.getByRole("button", { name: "New suite" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Smoke");
  await dialog.getByLabel("Tags").fill("@smoke");
  await dialog.getByLabel("Default environment").selectOption("QA");
  await shot();
  await dialog.getByRole("button", { name: "Save" }).click();
  await page.getByRole("button", { name: "Run Smoke" }).click();
  await dialog.getByRole("button", { name: "Run" }).click();

  await expect(page.getByRole("heading", { name: /Run #\d+/ })).toBeVisible();
  await expect(page.getByText(/of 2 scenarios/)).toBeVisible({ timeout: 40_000 });
  await shot();
  const failure = page.getByRole("region", { name: /greets me/ });
  await expect(failure.getByText('Then I should see the heading "Goodbye"')).toBeVisible({ timeout: 40_000 });
  const image = failure.getByRole("img", { name: "screenshot" });
  await expect(image).toBeVisible();
  const loaded = await image.evaluate(async (element) => (await element.decode(), element.naturalWidth > 0));
  await shot();

  await page.getByRole("link", { name: "Home" }).click();
  await expect(page.getByRole("row", { name: /Orders.*50 %.*1 of 2 passed/ })).toBeVisible();
  await shot();
  console.log(JSON.stringify({ screenshot: loaded, problems }));
} catch (error) {
  await shot();
  console.error(error, problems);
  process.exitCode = 1;
} finally {
  await browser.close();
}
