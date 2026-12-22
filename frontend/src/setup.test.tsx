/** The pages where admins describe what is tested: environments, products, services and secrets. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { ada, bob, error, type FakeApi, renderApp } from "./test/app";

const admin: FakeApi = { "GET /api/me": { body: ada } };
const viewer: FakeApi = { "GET /api/me": { body: bob } };
const qa = { id: "e1", slug: "qa", name: "Quality", color: "blue", is_production: false };
const prod = { id: "e2", slug: "prod", name: "Production", color: "red", is_production: true };
const orders = { id: "p1", slug: "orders", name: "Orders", description: "All about orders" };
const qaSettings = {
  environment_id: "e1",
  base_url: "https://orders.qa",
  auth_type: "client_credentials",
  token_url: "https://login.qa/token",
  client_id: "cft",
  auth_secret: "ORDERS_SECRET",
  scope: null,
  token_ttl_override_s: null,
  env: { REGION: "eu" },
  enabled: true,
};
const ordersApi = { id: "s1", name: "orders-api", kind: "api", environments: [qaSettings] };
const secret = {
  name: "ORDERS_SECRET",
  description: "Login",
  updated_at: "2026-12-01T10:00:00Z",
  used_by: ["orders/orders-api in qa"],
};
const productPage: FakeApi = {
  "GET /api/environments": { body: [qa, prod] },
  "GET /api/products/p1": { body: orders },
  "GET /api/products/p1/services": { body: [ordersApi] },
  "GET /api/secrets": { body: [secret] },
};
const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));

test("environments: create one", async () => {
  const list = [prod];
  const { calls } = renderApp("/environments", {
    ...admin,
    "GET /api/environments": () => ({ body: list }),
    "POST /api/environments": () => {
      list.push(qa);
      return { status: 201, body: qa };
    },
  });
  await click("New environment");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Short name/), "qa");
  await userEvent.type(dialog.getByLabelText(/^Name/), "Quality");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("row", { name: /Quality/ })).toBeVisible();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls).toContainEqual({
    call: "POST /api/environments",
    body: { slug: "qa", name: "Quality", color: "gray", is_production: false },
  });
});

test("environments: the short name cannot be changed later", async () => {
  const { calls } = renderApp("/environments", {
    ...admin,
    "GET /api/environments": { body: [prod] },
    "PUT /api/environments/e2": { body: prod },
  });
  await click("Edit prod");
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.queryByLabelText(/^Short name/)).toBeNull();
  expect(dialog.getByRole("checkbox", { name: /Production/ })).toBeChecked();
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls).toContainEqual({
      call: "PUT /api/environments/e2",
      body: { name: "Production", color: "red", is_production: true },
    }),
  );
});

test("environments: change the order", async () => {
  const { calls } = renderApp("/environments", {
    ...admin,
    "GET /api/environments": { body: [qa, prod] },
    "PUT /api/environments/order": { status: 204 },
  });
  await click("Move prod up");
  await waitFor(() =>
    expect(calls).toContainEqual({ call: "PUT /api/environments/order", body: { ids: ["e2", "e1"] } }),
  );
  expect(screen.getByRole("button", { name: "Move qa up" })).toBeDisabled();
});

test("environments: deleting asks first and shows why it was refused", async () => {
  const { calls } = renderApp("/environments", {
    ...admin,
    "GET /api/environments": { body: [qa] },
    "DELETE /api/environments/e1": error(409, "in_use", "Environment 'qa' is used by orders/orders-api"),
  });
  await click("Delete qa");
  const dialog = within(await screen.findByRole("dialog"));
  expect(calls.some((c) => c.call.startsWith("DELETE"))).toBe(false);
  await userEvent.click(dialog.getByRole("button", { name: "Delete" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("used by orders/orders-api");
});

test("viewers can look, but have no buttons for changes", async () => {
  renderApp("/environments", { ...viewer, "GET /api/environments": { body: [qa] } });
  expect(await screen.findByRole("row", { name: /Quality/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: /New|Edit|Delete|Move/ })).toBeNull();
});

test("products: create one and open it", async () => {
  const { location } = renderApp("/products", {
    ...admin,
    ...productPage,
    "GET /api/products": { body: [] },
    "POST /api/products": { status: 201, body: orders },
  });
  expect(await screen.findByText(/no products yet/i)).toBeVisible();
  await click("New product");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Short name/), "orders");
  await userEvent.type(dialog.getByLabelText(/^Name/), "Orders");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(location()).toBe("/products/p1"));
});

test("a form keeps its text and shows the server's reason", async () => {
  renderApp("/products", {
    ...admin,
    "GET /api/products": { body: [orders] },
    "POST /api/products": error(409, "already_exists", "Product 'orders' already exists"),
  });
  await click("New product");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Short name/), "orders");
  await userEvent.type(dialog.getByLabelText(/^Name/), "Again");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("already exists");
  expect(dialog.getByLabelText(/^Name/)).toHaveValue("Again");
});

test("services: the grid shows what is set up where", async () => {
  renderApp("/products/p1", { ...admin, ...productPage });
  const row = within(await screen.findByRole("row", { name: /orders-api/ }));
  expect(row.getByRole("button", { name: "orders-api in qa" })).toHaveTextContent("https://orders.qa");
  expect(row.getByRole("button", { name: "orders-api in prod" })).toHaveTextContent("Not set up");
});

test("services: viewers see the grid without buttons, and secrets are not requested", async () => {
  const { calls } = renderApp("/products/p1", { ...viewer, ...productPage });
  const row = within(await screen.findByRole("row", { name: /orders-api/ }));
  expect(row.getByText("https://orders.qa")).toBeVisible();
  expect(row.queryByRole("button")).toBeNull();
  expect(calls.map((c) => c.call)).not.toContain("GET /api/secrets");
});

test("services: add one", async () => {
  const { calls } = renderApp("/products/p1", {
    ...admin,
    ...productPage,
    "POST /api/products/p1/services": { status: 201, body: { ...ordersApi, id: "s2", name: "web" } },
  });
  await click("New service");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Name/), "web");
  await userEvent.selectOptions(dialog.getByLabelText(/^Kind/), "web");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls).toContainEqual({
      call: "POST /api/products/p1/services",
      body: { name: "web", kind: "web" },
    }),
  );
});

test("service settings: only the fields that the login type needs", async () => {
  const { calls } = renderApp("/products/p1", {
    ...admin,
    ...productPage,
    "PUT /api/services/s1/environments/e2": { body: { ...qaSettings, environment_id: "e2" } },
  });
  await click("orders-api in prod");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Address/), "https://orders.prod");
  expect(dialog.queryByLabelText(/^Secret/)).toBeNull();
  await userEvent.selectOptions(dialog.getByLabelText(/^Login/), "static_bearer");
  expect(dialog.queryByLabelText(/^Client ID/)).toBeNull();
  await userEvent.selectOptions(dialog.getByLabelText(/^Secret/), "ORDERS_SECRET");
  await userEvent.type(dialog.getByLabelText(/^Variables/), "REGION=eu=1{enter}{enter} MODE = fast ");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls).toContainEqual({
    call: "PUT /api/services/s1/environments/e2",
    body: {
      base_url: "https://orders.prod",
      auth_type: "static_bearer",
      token_url: null,
      client_id: null,
      auth_secret: "ORDERS_SECRET",
      scope: null,
      token_ttl_override_s: null,
      env: { REGION: "eu=1", MODE: "fast" },
      enabled: true,
    },
  });
});

test("service settings: a variable without a value is explained and nothing is sent", async () => {
  const { calls } = renderApp("/products/p1", { ...admin, ...productPage });
  await click("orders-api in qa");
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByLabelText(/^Variables/)).toHaveValue("REGION=eu");
  await userEvent.type(dialog.getByLabelText(/^Variables/), "{enter}MODE");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("“MODE” must look like NAME=value");
  expect(calls.some((c) => c.call.startsWith("PUT"))).toBe(false);
});

test.each([
  [true, "Got a token. The service answered with status 200."],
  [false, "The service cannot be reached. Check the address and the network."],
])("service settings: save and test (ok: %s)", async (ok, message) => {
  const { calls } = renderApp("/products/p1", {
    ...admin,
    ...productPage,
    "PUT /api/services/s1/environments/e1": { body: qaSettings },
    "POST /api/services/s1/environments/e1/test": { body: { ok, message } },
  });
  await click("orders-api in qa");
  await click("Save and test");
  expect(await screen.findByText(message)).toBeVisible();
  const order = calls.map((c) => c.call).filter((c) => c.includes("/environments/e1"));
  expect(order).toEqual([
    "PUT /api/services/s1/environments/e1",
    "POST /api/services/s1/environments/e1/test",
  ]);
  expect(screen.getByRole("dialog")).toBeVisible();
});

test("service settings: remove", async () => {
  const { calls } = renderApp("/products/p1", {
    ...admin,
    ...productPage,
    "DELETE /api/services/s1/environments/e1": { status: 204 },
  });
  await click("orders-api in qa");
  await click("Remove");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls.map((c) => c.call)).toContain("DELETE /api/services/s1/environments/e1");
});

test("secrets: create one; the value is typed hidden and never shown", async () => {
  const { calls } = renderApp("/secrets", {
    ...admin,
    "GET /api/secrets": { body: [secret] },
    "PUT /api/secrets/API_KEY": { status: 204 },
  });
  expect(await screen.findByRole("row", { name: /ORDERS_SECRET.*orders\/orders-api in qa/ })).toBeVisible();
  await click("New secret");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Name/), "API_KEY");
  expect(dialog.getByLabelText(/^Value/)).toHaveAttribute("type", "password");
  await userEvent.type(dialog.getByLabelText(/^Value/), " hunter2 ");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls).toContainEqual({
    call: "PUT /api/secrets/API_KEY",
    body: { value: " hunter2 ", description: null },
  });
});

test("secrets: a new secret does not replace an existing one by accident", async () => {
  const { calls } = renderApp("/secrets", { ...admin, "GET /api/secrets": { body: [secret] } });
  await click("New secret");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Name/), "ORDERS_SECRET");
  await userEvent.type(dialog.getByLabelText(/^Value/), "x");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("already exists");
  expect(calls.some((c) => c.call.startsWith("PUT"))).toBe(false);
});

test("secrets: a description can be removed", async () => {
  const { calls } = renderApp("/secrets", {
    ...admin,
    "GET /api/secrets": { body: [secret] },
    "PUT /api/secrets/ORDERS_SECRET": { status: 204 },
  });
  await click("Replace ORDERS_SECRET");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Value/), "new");
  await userEvent.clear(dialog.getByLabelText(/^Description/));
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  // null would keep the old one
  await waitFor(() =>
    expect(calls).toContainEqual({
      call: "PUT /api/secrets/ORDERS_SECRET",
      body: { value: "new", description: "" },
    }),
  );
});

test("secrets: replace a value", async () => {
  const { calls } = renderApp("/secrets", {
    ...admin,
    "GET /api/secrets": { body: [secret] },
    "PUT /api/secrets/ORDERS_SECRET": { status: 204 },
  });
  await click("Replace ORDERS_SECRET");
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByLabelText(/^Value/)).toHaveValue("");
  await userEvent.type(dialog.getByLabelText(/^Value/), "new");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls).toContainEqual({
      call: "PUT /api/secrets/ORDERS_SECRET",
      body: { value: "new", description: "Login" },
    }),
  );
});
