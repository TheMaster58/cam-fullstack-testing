/** What every step can use. Product steps import Given, When and Then from here. */
import { createBdd, test as base } from "playwright-bdd";
import { Api } from "./api.ts";
import { allServices } from "./services.ts";

export const test = base.extend<{ api: Api }>({
  /** Requests to the API under test, and the values saved by the scenario. */
  api: async ({}, use, testInfo) => {
    const api = new Api();
    await use(api);
    const history = api.history();
    if (history && testInfo.status !== testInfo.expectedStatus) {
      await testInfo.attach("requests", { body: history, contentType: "text/plain" });
    }
  },

  /** The website's address, for page.goto("/path"). */
  baseURL: async ({}, use) => {
    const web = allServices().filter((s) => s.kind === "web" && s.base_url);
    await use(web.length === 1 ? web[0].base_url! : undefined);
  },

  /** Browsers start signed in, except in scenarios with the tag @signed-out. */
  storageState: async ({ $tags }, use) => {
    await use($tags.includes("@signed-out") ? undefined : process.env.CFT_LOGIN_SESSION);
  },

  // Checked here, because Playwright prepares `storageState` for API tests too.
  context: async ({ context, $tags }, use) => {
    const { CFT_LOGIN_ERROR } = process.env;
    if (CFT_LOGIN_ERROR && !$tags.includes("@signed-out")) throw new Error(CFT_LOGIN_ERROR);
    await use(context);
  },
});

export const { Given, When, Then } = createBdd(test);
