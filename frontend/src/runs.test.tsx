/** Suites, runs, the test files and the dashboard. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { ada, bob, error, FakeEventSource, type FakeApi, renderApp } from "./test/app";

const qa = { id: "e1", slug: "qa", name: "Quality", color: "blue", is_production: false };
const prod = { id: "e2", slug: "prod", name: "Production", color: "red", is_production: true };
const orders = { id: "p1", slug: "orders", name: "Orders", description: "" };
const suite = {
  id: "s1",
  product_id: "p1",
  name: "Smoke",
  kind: "api",
  tag_expression: "@smoke",
  default_environment_id: "e1",
  destructive: false,
  pipeline_id: "pl1",
  spec: "Test the orders",
};
const none = { passed: 0, failed: 0, flaky: 0, skipped: 0, not_run: 0 };
const run = {
  id: 12,
  kind: "execute",
  status: "failed",
  suite: { id: "s1", name: "Smoke" },
  product: { id: "p1", name: "Orders", slug: "orders" },
  environment: { id: "e1", name: "Quality", slug: "qa" },
  ref: "main",
  commit_sha: "d92e8d83aa0b1c2d3e4f",
  totals: { ...none, passed: 3, failed: 1 },
  error: null,
  cancel_requested: false,
  triggered_by: "ada",
  created_at: "2026-12-22T10:00:00Z",
  started_at: "2026-12-22T10:00:01Z",
  finished_at: "2026-12-22T10:01:06Z",
};
const running = { ...run, status: "running", totals: null, finished_at: null };
const passed = {
  id: "r1",
  project: "api",
  feature_path: "products/orders/features/create.feature",
  feature_name: "Create orders",
  scenario_name: "A new order",
  tags: ["@smoke"],
  status: "passed",
  duration_ms: 30,
  retries: 0,
  failed_step: null,
  error_message: null,
  attachments: [],
};
const failed = {
  ...passed,
  id: "r2",
  scenario_name: "An empty order",
  status: "failed",
  duration_ms: 1530,
  retries: 1,
  failed_step: "Then the response status should be 400",
  error_message: "expected status 400, got 500",
  attachments: [
    { name: "screenshot", content_type: "image/png", path: "attachments/a b/x#1.png" },
    { name: "trace", content_type: "application/zip", path: "attachments/a b/trace.zip" },
  ],
};
const base: FakeApi = {
  "GET /api/me": { body: ada },
  "GET /api/environments": { body: [qa, prod] },
  "GET /api/products": { body: [orders] },
  "GET /api/products/p1": { body: orders },
  "GET /api/suites": { body: [suite] },
  "GET /api/pipelines": { body: [{ id: "pl1", name: "bdd", steps: [] }] },
  "GET /api/dashboard/reviews": { body: [] },
};
const viewer: FakeApi = { ...base, "GET /api/me": { body: bob } };
const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});

// Suites

test("suites: create one", async () => {
  const list: unknown[] = [];
  const { calls } = renderApp("/products/p1/suites", {
    ...base,
    "GET /api/suites": () => ({ body: list }),
    "POST /api/suites": () => {
      list.push(suite);
      return { status: 201, body: suite };
    },
  });
  expect(await screen.findByText(/no suites yet/i)).toBeVisible();
  await click("New suite");
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.type(dialog.getByLabelText(/^Name/), "Smoke");
  await userEvent.selectOptions(dialog.getByLabelText(/^Tests/), "api");
  await userEvent.type(dialog.getByLabelText(/^Tags/), "@smoke");
  await userEvent.selectOptions(dialog.getByLabelText(/^Default environment/), "e1");
  await userEvent.selectOptions(dialog.getByLabelText(/^Pipeline/), "bdd");
  await userEvent.type(dialog.getByLabelText(/^What to test/), "Test the orders");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("row", { name: /Smoke.*@smoke.*Quality/ })).toBeVisible();
  const body = { ...suite, id: undefined };
  expect(calls).toContainEqual({ call: "POST /api/suites", body });
});

test("suites: edit one, and see why it is refused", async () => {
  const { calls } = renderApp("/products/p1/suites", {
    ...base,
    "PUT /api/suites/s1": error(422, "invalid_request", "the tag expression is not complete"),
  });
  await click("Edit Smoke");
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByLabelText(/^Tags/)).toHaveValue("@smoke");
  await userEvent.click(dialog.getByRole("checkbox", { name: /Changes data/ }));
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("not complete");
  expect(calls.at(-1)?.body).toMatchObject({
    destructive: true,
    kind: "api",
    pipeline_id: "pl1",
    spec: "Test the orders",
  });
});

test("suites: start a run and follow it", async () => {
  const { calls, location } = renderApp("/products/p1/suites", {
    ...base,
    "POST /api/suites/s1/runs": { status: 201, body: { ...running, status: "queued" } },
    "GET /api/runs/12": { body: { ...running, status: "queued", started_at: null } },
  });
  await click("Run Smoke");
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByLabelText(/^Environment/)).toHaveValue("e1");
  await userEvent.click(dialog.getByRole("button", { name: "Run" }));
  await waitFor(() => expect(location()).toBe("/runs/12"));
  expect(calls).toContainEqual({
    call: "POST /api/suites/s1/runs",
    body: { environment_id: "e1", ref: null },
  });
  expect(await screen.findByText("Waiting")).toBeVisible();
});

test("suites: destructive ones do not offer production", async () => {
  renderApp("/products/p1/suites", {
    ...base,
    "GET /api/suites": { body: [{ ...suite, destructive: true, default_environment_id: null }] },
  });
  await click("Run Smoke");
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByRole("option", { name: "Quality" })).toBeInTheDocument();
  expect(dialog.queryByRole("option", { name: "Production" })).toBeNull();
});

test("suites: viewers can look only", async () => {
  renderApp("/products/p1/suites", viewer);
  expect(await screen.findByRole("row", { name: /Smoke/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: /New|Run|Edit|Delete/ })).toBeNull();
});

// Runs

test("runs: the list, with older ones on request", async () => {
  const older = { ...run, id: 3, status: "error", totals: null, error: "GitLab is down" };
  const many = Array.from({ length: 50 }, (_, i) => ({ ...run, id: 60 - i }));
  renderApp("/runs", {
    ...base,
    "GET /api/runs": (_, query) => ({ body: query.get("before") === "11" ? [older] : many }),
  });
  const row = await screen.findByRole("row", { name: /#60 / });
  expect(row).toHaveTextContent(/Failed.*Orders.*Smoke.*Quality.*3 passed, 1 failed/);
  expect(within(row).getByRole("link", { name: "#60" })).toHaveAttribute("href", "/runs/60");
  await click("Show older runs");
  expect(await screen.findByRole("row", { name: /#3 / })).toHaveTextContent("Could not run");
  expect(screen.queryByRole("button", { name: "Show older runs" })).toBeNull();
});

test("runs: none yet, in one product", async () => {
  const seen: string[] = [];
  renderApp("/products/p1/runs", {
    ...base,
    "GET /api/runs": (_, query) => {
      seen.push(query.get("product_id") ?? "");
      return { body: [] };
    },
  });
  expect(await screen.findByText(/no runs yet/i)).toBeVisible();
  expect(seen).toEqual(["p1"]);
});

test("runs: loading them failed", async () => {
  let broken = true;
  renderApp("/runs", {
    ...base,
    "GET /api/runs": () => (broken ? error(500, "internal_error", "Something went wrong.") : { body: [run] }),
  });
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
  broken = false;
  await click("Try again");
  expect(await screen.findByRole("link", { name: "#12" })).toBeVisible();
});

// One run

const finished: FakeApi = {
  ...base,
  "GET /api/runs/12": { body: run },
  "GET /api/runs/12/results": { body: [passed, failed] },
};

test("a finished run: failures first, with everything that explains them", async () => {
  renderApp("/runs/12", finished);
  const problem = within(await screen.findByRole("region", { name: /An empty order/ }));
  expect(problem.getByText("Then the response status should be 400")).toBeVisible();
  expect(problem.getByText("expected status 400, got 500")).toBeVisible();
  expect(problem.getByRole("img", { name: /screenshot/i })).toHaveAttribute(
    "src",
    "/api/runs/12/artifacts/attachments/a%20b/x%231.png",
  );
  expect(problem.getByRole("link", { name: /trace/ })).toHaveAttribute(
    "href",
    "/api/runs/12/artifacts/attachments/a%20b/trace.zip",
  );
  expect(problem.getByText(/trace.playwright.dev/)).toBeVisible();
  expect(problem.getByText("Repeated once")).toBeVisible();
  const names = screen.getAllByRole("button", { name: /order/ }).map((b) => b.textContent);
  expect(names[0]).toContain("An empty order");
  expect(names[1]).toContain("A new order");
  expect(screen.getByRole("link", { name: "Playwright report" })).toHaveAttribute(
    "href",
    "/api/runs/12/report",
  );
  expect(screen.getByText("d92e8d83")).toBeVisible();
  expect(screen.getByText(/1 min 5 s/)).toBeVisible();
  expect(FakeEventSource.all).toEqual([]);
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
});

test("a finished run: history of a scenario", async () => {
  renderApp("/runs/12", {
    ...finished,
    "GET /api/runs/12/results/r2/history": {
      body: [
        { run_id: 12, status: "failed", duration_ms: 1530 },
        { run_id: 9, status: "passed", duration_ms: 20 },
      ],
    },
  });
  const problem = within(await screen.findByRole("region", { name: /An empty order/ }));
  await userEvent.click(problem.getByRole("button", { name: "Show history" }));
  expect(await problem.findByRole("link", { name: "Run #9: Passed" })).toHaveAttribute("href", "/runs/9");
});

test("a run that could not be carried out", async () => {
  renderApp("/runs/12", {
    ...finished,
    "GET /api/runs/12": {
      body: { ...run, status: "error", totals: none, error: "No scenario has the tags" },
    },
    "GET /api/runs/12/results": { body: [] },
  });
  expect(await screen.findByRole("alert")).toHaveTextContent("No scenario has the tags");
  expect(screen.queryByRole("link", { name: "Playwright report" })).toBeNull();
});

test("a live run: progress, then the results", async () => {
  let current: object = running;
  renderApp("/runs/12", { ...finished, "GET /api/runs/12": () => ({ body: current }) });
  expect(await screen.findByText("Running")).toBeVisible();
  const source = FakeEventSource.last!;
  expect(source.url).toBe("/api/runs/12/events");
  source.send(1, "log", { text: "Installing" });
  source.send(2, "tests.begin", { total: 4 });
  source.send(3, "test.end", { title: "Create orders > A new order", status: "passed", duration_ms: 30 });
  source.send(4, "test.retry", { title: "Create orders > An empty order" });
  expect(screen.getByText("1 of 4 scenarios")).toBeVisible();
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "25");
  expect(screen.getByText("Create orders > A new order")).toBeVisible();
  // After a lost connection, events can come a second time
  source.send(3, "test.end", { title: "Create orders > A new order", status: "passed", duration_ms: 30 });
  expect(screen.getByText("1 of 4 scenarios")).toBeVisible();
  current = run;
  source.end();
  expect(await screen.findByRole("region", { name: /An empty order/ })).toBeVisible();
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(source.readyState).toBe(FakeEventSource.CLOSED);
});

test("a live run: no longer waiting as soon as its tests begin", async () => {
  let current = { ...running, status: "queued" };
  renderApp("/runs/12", { ...finished, "GET /api/runs/12": () => ({ body: current }) });
  expect(await screen.findByText("Waiting")).toBeVisible();
  current = running;
  FakeEventSource.last!.send(1, "tests.begin", { total: 4 });
  expect(await screen.findByText("Running")).toBeVisible();
});

test("a live run: connects again when the server was away", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    renderApp("/runs/12", { ...finished, "GET /api/runs/12": { body: running } });
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    FakeEventSource.last!.send(1, "tests.begin", { total: 4 });
    FakeEventSource.last!.fail();
    await vi.advanceTimersByTimeAsync(4000);
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(2));
    FakeEventSource.last!.send(1, "tests.begin", { total: 4 });
    FakeEventSource.last!.send(2, "test.end", { title: "A > b", status: "failed", duration_ms: 3 });
    expect(screen.getByText("1 of 4 scenarios")).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
});

test("a live run: stop it", async () => {
  let current = running;
  const { calls } = renderApp("/runs/12", {
    ...finished,
    "GET /api/runs/12": () => ({ body: current }),
    "POST /api/runs/12/cancel": () => {
      current = { ...running, cancel_requested: true };
      return { status: 202, body: { status: "running", cancel_requested: true } };
    },
  });
  await click("Stop");
  expect(await screen.findByRole("button", { name: "Stopping" })).toBeDisabled();
  expect(calls.some((c) => c.call === "POST /api/runs/12/cancel")).toBe(true);
});

test("a live run: viewers cannot stop it", async () => {
  renderApp("/runs/12", { ...finished, ...viewer, "GET /api/runs/12": { body: running } });
  expect(await screen.findByText("Running")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
});

// Test files

test("tests: browse the files of a product", async () => {
  const { location } = renderApp("/products/p1/tests", {
    ...base,
    "GET /api/products/p1/tree": {
      body: { ref: "main", commit_sha: "d92e8d83aa", files: ["README.md", "features/api/create.feature"] },
    },
    "GET /api/products/p1/file": (_, query) => ({
      body:
        query.get("path") === "README.md"
          ? { path: "README.md", text: null, size: 2_000_000 }
          : { path: "features/api/create.feature", text: "Feature: Create orders", size: 22 },
    }),
  });
  await userEvent.click(await screen.findByRole("link", { name: "create.feature" }));
  expect(await screen.findByText("Feature: Create orders")).toBeVisible();
  expect(location()).toBe("/products/p1/tests?file=features%2Fapi%2Fcreate.feature");
  await userEvent.click(screen.getByRole("link", { name: "README.md" }));
  expect(await screen.findByText(/cannot be shown/)).toBeVisible();
});

test("tests: none yet, or GitLab is missing", async () => {
  renderApp("/products/p1/tests", {
    ...base,
    "GET /api/products/p1/tree": { body: { ref: "main", commit_sha: "d92e8d83aa", files: [] } },
  });
  expect(await screen.findByText(/no tests yet/i)).toHaveTextContent("products/orders");
});

// Dashboard

test("dashboard: how every product is doing", async () => {
  const seen: string[][] = [];
  renderApp("/", {
    ...base,
    "GET /api/dashboard": {
      body: [
        {
          product_id: "p1",
          environment_id: "e1",
          passed: 299,
          failed: 1,
          errors: 1,
          last_run_id: 12,
          finished_at: "2026-12-22T10:01:06Z",
        },
      ],
    },
    "GET /api/runs": (_, query) => {
      seen.push(query.getAll("status"));
      return { body: [run] };
    },
  });
  const row = within(await screen.findByRole("row", { name: /Orders.*99 %/ })); // not rounded up to 100
  expect(row.getByText("299 of 300 passed")).toBeVisible();
  expect(row.getByText("1 suite could not run")).toBeVisible();
  expect(row.getByText("No runs")).toBeVisible();
  expect(await screen.findByRole("link", { name: "#12" })).toBeVisible();
  expect(seen).toEqual([["failed", "error"]]);
});

test("dashboard: before the first run", async () => {
  renderApp("/", { ...base, "GET /api/dashboard": { body: [] }, "GET /api/runs": { body: [] } });
  expect(await screen.findByText(/No tests have run yet/)).toBeVisible();
});
