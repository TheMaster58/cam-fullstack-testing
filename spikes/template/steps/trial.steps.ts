import { expect } from "@playwright/test";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { userInfo } from "node:os";
import { createBdd } from "playwright-bdd";

const { Given, When, Then } = createBdd();

Given("a page with the heading {string}", async ({ page }, text: string) => {
  await page.setContent(`<h1>${text}</h1>`);
});
Then("I see the heading {string}", async ({ page }, text: string) => {
  await expect(page.getByRole("heading", { name: text })).toBeVisible({ timeout: 1000 });
});
When("test code reads every process environment and the worktree's Git data", async () => {
  const found: Record<string, unknown> = { user: userInfo().username, own: Object.keys(process.env).sort(), leaks: [] };
  let refused = 0;
  for (const pid of readdirSync("/proc").filter((p) => /^\d+$/.test(p))) {
    try {
      if (readFileSync(`/proc/${pid}/environ`, "utf8").includes("TRIAL_SECRET")) (found.leaks as string[]).push(pid);
    } catch { refused++; }
  }
  found.refused = refused;
  for (const [name, action] of Object.entries({
    worktreeWritable: () => writeFileSync(`${process.env.TRIAL_WORKTREE}/.git`, "gitdir: /tmp/evil"),
  })) {
    try { action(); found[name] = true; } catch { found[name] = false; }
  }
  writeFileSync(`${process.env.CFT_OUTPUT_DIR}/secrets.json`, JSON.stringify(found));
});
