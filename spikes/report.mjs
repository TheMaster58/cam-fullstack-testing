// Opens the HTML report the way the API would serve it. Usage: node report.mjs <url> <screenshot>
import { createRequire } from "node:module";
const { chromium } = createRequire("/opt/template/")("@playwright/test");
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1100, height: 800 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
const result = {};
try {
  await page.goto(process.argv[2]);
  await page.getByText("Failing on purpose").first().click({ timeout: 5000 });
  await page.getByText(/Goodbye/).first().waitFor({ timeout: 5000 });
  result.detailsShown = true;
  const img = page.locator("img").last();
  await img.scrollIntoViewIfNeeded({ timeout: 5000 });
  result.screenshotShown = await img.evaluate((i) => i.complete && i.naturalWidth > 0);
} catch (e) { result.failed = e.message.slice(0, 400); }
result.origin = await page.evaluate(() => self.origin);
result.cookies = await page.evaluate(() => { try { return document.cookie || "(empty)"; } catch (e) { return `blocked: ${e.name}`; } });
result.errors = [...new Set(errors)].map((e) => e.slice(0, 250));
await page.screenshot({ path: process.argv[3] });
console.log(JSON.stringify(result));
await browser.close();
