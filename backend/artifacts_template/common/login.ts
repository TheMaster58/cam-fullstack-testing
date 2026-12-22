/**
 * Signs in to the product's website once, before the tests. They all start with this session.
 *
 * It runs here and not in a test, because Playwright writes everything a test types, and with it the
 * password, into the report.
 */
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "@playwright/test";
import { allServices, PRODUCT, service } from "./services.ts";

export default async function setup() {
  if (!uiTestsSelected()) return;
  const web = allServices().filter((s) => s.auth_type === "ui_login" && !s.problem);
  if (web.length === 0) return;
  // Not in the output folder: people can open that, and the session is as good as the password.
  const folder = mkdtempSync(path.join(tmpdir(), "cft-login-"));
  const file = path.join(folder, "session.json");
  try {
    if (web.length > 1) throw new Error("only one service with a login page is possible");
    await signIn(web[0].name, file);
    process.env.CFT_LOGIN_SESSION = file;
  } catch (error) {
    // Tests that need no login can still run.
    const reason = hidePassword((error as Error).message);
    process.env.CFT_LOGIN_ERROR = `The login to ${web.map((s) => s.name).join(", ")} failed: ${reason}`;
  }
  return () => rmSync(folder, { recursive: true, force: true });
}

async function signIn(name: string, file: string) {
  const code = `products/${PRODUCT}/login.ts`;
  if (!existsSync(code)) throw new Error(`${code} is missing. The README shows an example.`);
  const { UI_USER: user, UI_PASSWORD: password } = process.env;
  if (!user || !password) throw new Error("the variables UI_USER and UI_PASSWORD are not set");
  const { login } = await import(pathToFileURL(path.resolve(code)).href);
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ baseURL: service(name).base_url });
    context.setDefaultTimeout(30_000);
    await login(await context.newPage(), { user, password });
    writeFileSync(file, JSON.stringify(await context.storageState()), { mode: 0o600 });
  } finally {
    await browser.close();
  }
}

function hidePassword(text: string): string {
  const password = process.env.UI_PASSWORD;
  return password ? text.replaceAll(password, "***") : text;
}

function uiTestsSelected(): boolean {
  const chosen: string[] = [];
  let naming = false; // --project=api, --project api, or --project api ui
  for (const arg of process.argv) {
    if (arg.startsWith("--project=")) chosen.push(arg.slice("--project=".length));
    else if (naming && !arg.startsWith("-")) chosen.push(arg);
    naming = arg.startsWith("--project") || (naming && !arg.startsWith("-"));
  }
  return chosen.length === 0 || chosen.some((name) => name !== "api");
}
