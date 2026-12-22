import { type DataTable, defineParameterType } from "playwright-bdd";
import { Given, Then, When } from "../fixtures.ts";
import { service } from "../services.ts";

defineParameterType({ name: "method", regexp: /GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS/, transformer: (s) => s });
defineParameterType({
  name: "value", // "text", 12.5, true, false or null
  regexp: /"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?|true|false|null/,
  transformer: (s) => (s.startsWith('"') ? s.slice(1, -1).replaceAll('\\"', '"') : JSON.parse(s)),
});

Given("I am authenticated to {string}", async ({ api }, name: string) => {
  api.use(service(name), { authenticated: true });
});
Given("I am not authenticated", async ({ api }) => {
  api.signOut();
});
Given("I am not authenticated to {string}", async ({ api }, name: string) => {
  api.use(service(name), { authenticated: false });
});

When("I send a {method} request to {string}", async ({ api }, method: string, path: string) => {
  await api.send({ method, path: api.fill(path, encodeURIComponent) });
});
When(
  "I send a {method} request to {string} with JSON body:",
  async ({ api }, method: string, path: string, body: string) => {
    await api.send({ method, path: api.fill(path, encodeURIComponent), body: api.fillJson(body) });
  },
);
When(
  "I send a {method} request to {string} with query:",
  async ({ api }, method: string, path: string, table: DataTable) => {
    const query = new URLSearchParams(table.raw().map(([name, value]) => [name, api.fill(value)]));
    const filled = api.fill(path, encodeURIComponent);
    await api.send({ method, path: `${filled}${filled.includes("?") ? "&" : "?"}${query}` });
  },
);
When(
  "I send a {method} request to {string} with headers:",
  async ({ api }, method: string, path: string, table: DataTable) => {
    const headers = Object.fromEntries(table.raw().map(([name, value]) => [name, api.fill(value)]));
    await api.send({ method, path: api.fill(path, encodeURIComponent), headers });
  },
);

Then("the response status should be {int}", async ({ api }, status: number) => {
  if (api.status !== status) api.fail(`expected status ${status}, got ${api.status}`);
});
Then("the response body should contain fields:", async ({ api }, table: DataTable) => {
  const missing = table
    .raw()
    .flat()
    .filter((path) => path && !api.field(path).exists);
  if (missing.length) api.fail(`missing: ${missing.join(", ")}`);
});
Then("the response field {string} should equal {value}", async ({ api }, path: string, value: unknown) => {
  const expected = typeof value === "string" ? api.fill(value) : value;
  const actual = api.value(path);
  if (actual !== expected) {
    api.fail(`${path}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
});
Then("the response field {string} should match {string}", async ({ api }, path: string, pattern: string) => {
  const actual = api.value(path);
  if (!new RegExp(pattern).test(String(actual))) {
    api.fail(`${path}: ${JSON.stringify(actual)} does not match ${pattern}`);
  }
});
When("I save the response field {string} as {string}", async ({ api }, path: string, name: string) => {
  if (!/^[A-Za-z_]\w*$/.test(name)) throw new Error(`"${name}": use letters, digits and "_"`);
  api.saved.set(name, api.value(path));
});
