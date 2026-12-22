/** Notifications, trends, the audit log and warnings about GitLab. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { ada, bob, type FakeApi, renderApp } from "./test/app";

const admin: FakeApi = { "GET /api/me": { body: ada } };
const viewer: FakeApi = { "GET /api/me": { body: bob } };
const qa = { id: "e1", slug: "qa", name: "Quality", color: "blue", is_production: false };
const orders = { id: "p1", slug: "orders", name: "Orders", description: "" };
const run = {
  id: 7,
  kind: "generate",
  status: "awaiting_review",
  suite: { id: "s1", name: "Smoke" },
  product: orders,
  environment: qa,
};
const note = {
  id: 30,
  kind: "review",
  run,
  agent: "bdd-writer",
  position: 2,
  created_at: "2026-12-22T10:00:00Z",
  unread: true,
};
const failed = {
  ...note,
  id: 20,
  kind: "failed",
  run: { ...run, id: 6, kind: "execute" },
  agent: null,
  position: null,
  unread: false,
};
const home: FakeApi = Object.fromEntries(
  ["dashboard", "dashboard/reviews", "products", "environments"].map((n) => [`GET /api/${n}`, { body: [] }]),
);

test("notifications: show what is new, and count as read when they were seen", async () => {
  const api: FakeApi = {
    ...viewer,
    ...home,
    "GET /api/notifications": { body: { unread: 1, items: [note, failed] } },
    "POST /api/notifications/read": { status: 204 },
  };
  const { calls, location } = renderApp("/", api);
  await userEvent.click(await screen.findByRole("button", { name: "Notifications, 1 new" }));
  const list = await screen.findByRole("list", { name: "Notifications" });
  const [first, second] = within(list).getAllByRole("link");
  expect(first).toHaveTextContent("bdd-writer has finished: review the result");
  expect(first).toHaveTextContent("Run #7 · Smoke · Quality");
  expect(first).toHaveAttribute("href", "/runs/7?step=2");
  expect(second).toHaveTextContent("Run #6");
  expect(second).toHaveTextContent("Failed");
  expect(second).toHaveAttribute("href", "/runs/6");
  await waitFor(() =>
    expect(calls).toContainEqual({ call: "POST /api/notifications/read", body: { up_to: 30 } }),
  );
  expect(await screen.findByRole("button", { name: "Notifications" })).toBeInTheDocument();
  await userEvent.click(second!);
  expect(location()).toBe("/runs/6");
  await waitFor(() => expect(screen.queryByRole("list", { name: "Notifications" })).not.toBeInTheDocument());
});

test("notifications: nothing new", async () => {
  const { calls } = renderApp("/", { ...viewer, ...home });
  await userEvent.click(await screen.findByRole("button", { name: "Notifications" }));
  await waitFor(() => expect(screen.getByText(/Nothing has happened/)).toBeVisible());
  expect(calls.map((c) => c.call)).not.toContain("POST /api/notifications/read");
});

const scenario = {
  product: orders,
  project: "api",
  feature_path: "products/orders/features/a.feature",
  scenario_name: "A new order",
  runs: 9,
  flaky: 4,
  average_ms: 1500,
  last_run_id: 12,
};
const trends = {
  days: [
    { day: "2026-12-20", runs: 2, passed: 3, failed: 1 },
    { day: "2026-12-22", runs: 1, passed: 4, failed: 0 },
  ],
  flaky: [scenario],
  slowest: [{ ...scenario, scenario_name: "A big order", average_ms: 12_000, flaky: 0 }],
};
const trendsPage = (body: unknown, queries: string[] = []): FakeApi => ({
  ...viewer,
  "GET /api/products": { body: [orders] },
  "GET /api/environments": { body: [qa] },
  "GET /api/trends": (_, query) => {
    queries.push(query.toString());
    return { body };
  },
});

test("trends: pass rate, flaky and slow scenarios", async () => {
  renderApp("/trends", trendsPage(trends));
  const chart = await screen.findByRole("img", { name: /Pass rate per day/ });
  fireEvent.keyDown(chart, { key: "ArrowLeft" }); // the newest day is the first one
  fireEvent.keyDown(chart, { key: "ArrowLeft" });
  expect(await screen.findByRole("status")).toHaveTextContent("75 %");
  expect(screen.getByRole("status")).toHaveTextContent("3 of 4 passed in 2 runs");

  const table = screen.getByRole("table", { name: "Pass rate per day", hidden: true });
  expect(within(table).getAllByRole("row", { hidden: true })[1]).toHaveTextContent("100 %");
  const flaky = screen.getByRole("table", { name: "Flaky scenarios" });
  expect(within(flaky).getByRole("row", { name: /A new order/ })).toHaveTextContent("4 of 9 runs");
  const slow = screen.getByRole("table", { name: "Slowest scenarios" });
  expect(within(slow).getByRole("row", { name: /A big order/ })).toHaveTextContent("12 s");
  expect(within(slow).getByRole("link", { name: "#12" })).toHaveAttribute("href", "/runs/12");
});

test("trends: filters are kept in the address", async () => {
  const queries: string[] = [];
  const { location } = renderApp("/trends", trendsPage(trends, queries));
  await userEvent.selectOptions(await screen.findByLabelText("Period"), "Last 90 days");
  await userEvent.selectOptions(screen.getByLabelText("Product"), "Orders");
  await userEvent.selectOptions(screen.getByLabelText("Environment"), "Quality");
  await waitFor(() => expect(queries.at(-1)).toBe("product_id=p1&environment_id=e1&days=90"));
  expect(location()).toBe("/trends?days=90&product=p1&environment=e1");
});

test("trends: no runs yet", async () => {
  renderApp("/trends", trendsPage({ days: [], flaky: [], slowest: [] }));
  expect(await screen.findByText(/No tests have run in this time/)).toBeVisible();
});

const entry = {
  id: 200,
  created_at: "2026-12-22T10:00:00Z",
  user: "ada",
  action: "changed",
  kind: "role",
  name: "bob",
  details: "viewer → qa",
};

test("audit log: who changed what, in pages", async () => {
  const pages: Record<string, unknown[]> = {
    "": Array.from({ length: 100 }, (_, i) => ({ ...entry, id: 200 - i })),
    "101": [{ ...entry, id: 100, action: "deleted", kind: "secret", name: "OLD_SECRET", details: "" }],
  };
  renderApp("/audit-log", {
    ...admin,
    "GET /api/audit-log": (_, query) => ({ body: pages[query.get("before") ?? ""] }),
  });
  const rows = await screen.findAllByRole("row", { name: /ada changed role bob viewer → qa/ });
  expect(rows).toHaveLength(100);
  await userEvent.click(screen.getByRole("button", { name: "Show older changes" }));
  expect(await screen.findByRole("row", { name: /ada deleted secret OLD_SECRET/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Show older changes" })).not.toBeInTheDocument();
});

test("audit log: only for admins", async () => {
  renderApp("/audit-log", viewer);
  expect(await screen.findByText("This page is for admins")).toBeVisible();
  expect(screen.queryByRole("link", { name: "Audit log" })).not.toBeInTheDocument();
});

test("a problem with GitLab is shown to admins", async () => {
  const problem = "The GitLab access token expires on 2027-01-03.";
  const health = { "GET /api/health": { body: { gitlab: "warning", gitlab_problem: problem } } };
  renderApp("/", { ...admin, ...home, ...health });
  expect(await screen.findByText(problem)).toBeVisible();
});

test("others cannot do anything about it", async () => {
  const health = { "GET /api/health": { body: { gitlab: "error", gitlab_problem: "Oh no" } } };
  const { calls } = renderApp("/", { ...viewer, ...home, ...health });
  expect(await screen.findByText(/You can look at everything/)).toBeVisible();
  expect(calls.map((c) => c.call)).not.toContain("GET /api/health");
});
