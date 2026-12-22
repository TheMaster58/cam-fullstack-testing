// Started by test_configuration.py
import { createRequire } from "node:module";
const task = JSON.parse(process.argv[2]);
const { chromium, expect } = createRequire(`${task.packages}/`)("@playwright/test");

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1300, height: 900 } });
await context.addCookies([{ ...task.cookie, url: task.url, httpOnly: true, sameSite: "Lax" }]);
const page = await context.newPage();
page.setDefaultTimeout(10_000);
const problems = [];
page.on("pageerror", (error) => problems.push(error.message));
page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
let shots = 0;
const shot = () => page.screenshot({ path: `${task.shots}/${++shots}.png`, fullPage: true });

const button = (name) => page.getByRole("button", { name, exact: true });
const open = (name) => page.getByRole("navigation").getByRole("link", { name, exact: true }).click();
const save = async () => {
  await button("Save").click();
  await expect(button("Save")).toBeDisabled();
};
/** Types into the real editor. */
const write = async (text) => {
  const editor = page.getByRole("textbox", { name: "Text", exact: true });
  await editor.focus();
  await page.keyboard.press("Control+A");
  await page.keyboard.type(text);
};

try {
  await page.goto(task.url);
  await open("Prompts");
  await page.getByRole("link", { name: "New prompt" }).click();
  await page.getByLabel("Name").fill("bdd-writer");
  await write("# Task\nWrite tests for {input}.");
  await save();
  await expect(page.getByRole("heading", { name: "Prompt bdd-writer" })).toBeVisible();
  await expect(page.getByText("Version 1", { exact: true })).toBeVisible();

  await write("# Task\nWrite short tests for {input}.");
  await page.getByLabel("What changed").fill("Shorter tests");
  await save();
  await expect(page.getByText("Version 2", { exact: true })).toBeVisible();
  await button("Compare version 1").click();
  const comparison = page.getByRole("figure", { name: /Differences/ });
  await expect(comparison.locator(".char-insert").first()).toBeVisible(); // computed by the web worker
  await shot();
  await button("Activate version 1").click();
  await expect(button("Activate version 2")).toBeVisible();
  await expect(page.locator(".view-lines").first()).toContainText(/Write.tests.for/);

  // Leaving with unsaved changes
  await write("Forget me");
  await open("Agents");
  await button("Stay").click();
  await expect(page.locator(".view-lines").first()).toContainText(/Forget.me/);
  await open("Agents");
  await button("Leave without saving").click();

  for (const name of ["explorer", "bdd-writer"]) {
    await open("Agents");
    await page.getByRole("link", { name: "New agent" }).click();
    await page.getByLabel("Name").first().fill(name);
    await page.getByLabel("Prompt", { exact: true }).selectOption("bdd-writer");
    await page.getByRole("group", { name: "Copilot" }).getByLabel("files.read").check();
    await save();
    await expect(page.getByRole("heading", { name: `Agent ${name}` })).toBeVisible();
    await expect(page.getByText("No problems found")).toBeVisible();
  }
  await shot();

  await open("Pipelines");
  await page.getByRole("link", { name: "New pipeline" }).click();
  await page.getByLabel("Name").first().fill("bdd-test-writer");
  const step = (number) => page.getByRole("group", { name: `Step ${number}` });
  await step(1).getByLabel("Name").fill("Write");
  await step(1).getByRole("combobox").selectOption("bdd-writer");
  await button("Add a step").click();
  await step(2).getByLabel("Name").fill("Explore");
  await step(2).getByRole("combobox").selectOption("explorer");
  await step(2).getByRole("switch").click();
  await button("Move step 2 up").click();
  await shot();
  await save();
  await expect(page.getByRole("heading", { name: "Pipeline bdd-test-writer" })).toBeVisible();

  // The editor changes mixed line ends, but that is not a change by a person.
  await open("Prompts");
  await page.getByRole("link", { name: "mixed-lines" }).click();
  await expect(page.locator(".view-lines").first()).toContainText("three");
  await expect(page.getByText("Unsaved changes")).toBeHidden();
  await open("Pipelines");
  await expect(page.getByRole("cell", { name: "Explore → Write" })).toBeVisible();
  console.log(JSON.stringify({ problems }));
} catch (error) {
  await shot();
  console.error(error, problems);
  process.exitCode = 1;
} finally {
  await browser.close();
}
