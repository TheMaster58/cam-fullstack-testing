import { defineConfig, devices } from "@playwright/test";
import { defineBddConfig } from "playwright-bdd";

const out = process.env.CFT_OUTPUT_DIR!;
export default defineConfig({
  testDir: defineBddConfig({ features: "features/**/*.feature", steps: "steps/**/*.ts" }),
  outputDir: `${out}/attachments`,
  reporter: [["json", { outputFile: `${out}/report.json` }], ["html", { outputFolder: `${out}/html`, open: "never" }]],
  use: { ...devices["Desktop Chrome"], trace: "retain-on-failure", screenshot: "only-on-failure" },
});
