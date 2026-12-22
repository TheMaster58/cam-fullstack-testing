import { existsSync } from "node:fs";
import { defineConfig, devices } from "@playwright/test";
import { defineBddConfig } from "playwright-bdd";
import { PRODUCT } from "./common/services.ts";

const output = process.env.CFT_OUTPUT_DIR ?? "test-results";
const demoServer = `products/${PRODUCT}/demo-server.mjs`; // only the example has one

export default defineConfig({
  testDir: defineBddConfig({
    features: `products/${PRODUCT}/features/**/*.feature`,
    steps: ["common/fixtures.ts", "common/steps/*.ts", `products/${PRODUCT}/steps/**/*.ts`],
  }),
  outputDir: `${output}/attachments`,
  globalSetup: "./common/login.ts",
  fullyParallel: true,
  forbidOnly: true,
  retries: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [
    // CAM Fullstack Testing reads the progress lines; people get a list.
    [process.env.CFT_OUTPUT_DIR ? "./common/progress-reporter.ts" : "list"],
    ["json", { outputFile: `${output}/report.json` }],
    ["junit", { outputFile: `${output}/junit.xml` }],
    ["html", { outputFolder: `${output}/html`, open: "never" }],
  ],
  use: {
    ...devices["Desktop Chrome"],
    actionTimeout: 10_000,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "api", grepInvert: /@ui\b/ }, // everything else, so that no scenario is left out silently
    { name: "ui", grep: /@ui\b/ },
  ],
  webServer: existsSync(demoServer)
    ? { command: `node ${demoServer}`, url: "http://localhost:4010", reuseExistingServer: true }
    : undefined,
});
