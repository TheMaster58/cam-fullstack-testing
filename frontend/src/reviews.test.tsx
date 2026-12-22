/** Generate runs: what every step shows, and what reviewers can do. */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { ada, bob, error, FakeEventSource, type FakeApi, renderApp } from "./test/app";

const SHA = "a".repeat(40);
const NEWER = "b".repeat(40);
const FILE = "products/orders/features/a.feature";
const run = {
  id: 7,
  kind: "generate",
  status: "awaiting_review",
  suite: { id: "s1", name: "Smoke" },
  product: { id: "p1", name: "Orders", slug: "orders" },
  environment: { id: "e1", name: "Quality", slug: "qa" },
  ref: null,
  commit_sha: null,
  totals: null,
  error: null,
  cancel_requested: false,
  triggered_by: "ada",
  created_at: "2026-12-22T10:00:00Z",
  started_at: "2026-12-22T10:00:01Z",
  finished_at: null,
};
const step = {
  id: "st1",
  run_id: 7,
  position: 1,
  step_name: "Plan",
  agent_name: "test-planner",
  requires_approval: true,
  status: "in_review",
  attempt: 1,
  feedback: null,
  error: null,
  branch: "b1",
  mr_iid: 3,
  mr_url: "https://gitlab.test/mr/3",
  merge_sha: null,
  reviewed_by: null,
  reviewed_via: null,
  started_at: "2026-12-22T10:00:01Z",
  finished_at: null,
};
const writer = {
  ...step,
  id: "st2",
  position: 2,
  step_name: "Write",
  agent_name: "bdd-writer",
  status: "waiting",
  mr_iid: null,
  mr_url: null,
};
const mr = { state: "opened", sha: SHA, draft: false, has_conflicts: false, problem: null };
const details = {
  ...step,
  output_md: "The **plan** is ready",
  prompt_version_ids: {},
  mr,
  diff: [
    { path: FILE, old_path: FILE, change: "added", text: "@@ -0,0 +1 @@\n+Feature: A\n", truncated: false },
  ],
  comments: [
    { author: "rolf", body: "Why?", path: FILE, line: 1, created_at: "2026-12-22T10:05:00Z", via: "gitlab" },
  ],
  git_problem: null,
};

type Values = Record<string, unknown>;
/** The state of the server. Tests change it, and actions get the answers of `more`. */
function server(first: Values = {}, more: FakeApi = {}, whole: Values = {}, second: Values = {}) {
  const state = { step: { ...details, ...first } as Values, run: { ...run, ...whole } as Values };
  const api: FakeApi = {
    "GET /api/me": { body: ada },
    "GET /api/runs/7": () => ({ body: state.run }),
    "GET /api/runs/7/steps": () => ({ body: [state.step, { ...writer, ...second }] }),
    "GET /api/steps/st1": () => ({ body: state.step }),
    "GET /api/steps/st2": () => ({
      body: { ...writer, output_md: null, prompt_version_ids: null, mr: null, diff: [], comments: [], git_problem: null, ...second }, // prettier-ignore
    }),
    ...more,
  };
  return { state, api };
}
const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const tab = async (name: string | RegExp) => userEvent.click(await screen.findByRole("tab", { name }));
const dialog = async () => within(await screen.findByRole("dialog"));

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});

// What a step shows

test("a step in review: its result, changes and comments", async () => {
  renderApp("/runs/7", server().api);
  expect(await screen.findByText("plan")).toHaveProperty("tagName", "STRONG");
  const steps = within(screen.getByRole("navigation", { name: "Steps" }));
  expect(steps.getByRole("link", { name: /test-planner.*In review/ })).toHaveAttribute(
    "aria-current",
    "step",
  );
  expect(steps.getByRole("link", { name: /bdd-writer.*Not started/ })).toBeVisible();
  expect(screen.getByRole("link", { name: /Open in GitLab/ })).toHaveAttribute("href", step.mr_url);
  expect(screen.getByText(/bdd-writer starts/)).toBeVisible(); // what happens next
  await tab("Changes (1)");
  expect(screen.getByText(FILE)).toBeVisible();
  expect(screen.getByText("+Feature: A")).toBeVisible();
  await tab("Comments (1)");
  expect(screen.getByText("Why?")).toBeVisible();
  expect(screen.getByText(/rolf/)).toHaveTextContent(`${FILE}, line 1`);
});

test("an agent's text cannot bring HTML, scripts or remote images", async () => {
  const output_md =
    'Hi <img src="https://evil.test/a.png"> ![pic](https://evil.test/b.png) [bad](javascript:alert(1)) [good](https://ok.test)\n\n| a |\n|---|\n| b |';
  renderApp("/runs/7", server({ output_md }).api);
  const good = await screen.findByRole("link", { name: "good" });
  expect(good).toHaveAttribute("href", "https://ok.test");
  expect(good).toHaveAttribute("rel", expect.stringContaining("noreferrer"));
  expect(screen.getByText("bad").getAttribute("href") ?? "").not.toContain("javascript");
  expect(document.querySelector('img[src*="evil"]')).toBeNull();
  expect(screen.getByRole("cell", { name: "b" })).toBeVisible();
});

test.each([
  ["queued", {}, /free worker/],
  ["running", {}, /is working/],
  ["merged", { reviewed_by: "rita", reviewed_via: "gitlab" }, /Approved by rita in GitLab/],
  ["rejected", { reviewed_by: "ada", reviewed_via: "app" }, /Rejected by ada/],
  ["cancelled", {}, /This run was stopped/],
  ["failed", { error: "The sign-in has expired" }, /The sign-in has expired/],
])("a step that is %s explains what comes next", async (status, values, text) => {
  const whole = { status: status === "failed" ? "error" : status === "merged" ? "queued" : status };
  renderApp("/runs/7?step=1", server({ status, ...values }, {}, whole).api);
  expect((await screen.findAllByText(text))[0]).toBeVisible();
  expect(screen.queryByRole("button", { name: /Approve|Request changes/ })).toBeNull();
});

test("a step that has not started", async () => {
  renderApp("/runs/7?step=2", server().api);
  expect(await screen.findByText(/starts when/)).toBeVisible();
  expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
});

test("a step that shares the merge request of the next one says so", async () => {
  const both = { requires_approval: false };
  renderApp("/runs/7?step=1", server(both, {}, {}, { status: "in_review", mr_iid: 3 }).api);
  expect(await screen.findByText(/together with bdd-writer/)).toBeVisible();
});

test("viewers can look only", async () => {
  renderApp("/runs/7", { ...server().api, "GET /api/me": { body: bob } });
  expect(await screen.findByText("plan")).toBeVisible();
  expect(screen.queryByRole("button", { name: /Approve|Request|Reject|Stop|Rebase|Re-run/ })).toBeNull();
  await tab(/Changes/);
  expect(screen.queryByRole("button", { name: /Edit/ })).toBeNull();
  await tab(/Comments/);
  expect(screen.queryByRole("textbox")).toBeNull();
});

test("the activity: what the agent did, live", async () => {
  renderApp(
    "/runs/7",
    server({ status: "running", output_md: null, mr: null }, {}, { status: "running" }).api,
  );
  await screen.findByText(/is working/);
  const source = FakeEventSource.last!;
  const send = (id: number, type: string, payload: object, step_id = "st1") =>
    act(() =>
      source.onmessage?.({
        data: JSON.stringify({ type, payload, step_id, agent: "test-planner", created_at: id ? "2026-12-22T10:00:05Z" : null }), // prettier-ignore
        lastEventId: String(id),
      }),
    );
  send(1, "tool.start", { id: "c1", tool: "call_api", arguments: { path: "/orders" } });
  send(2, "tool.end", { id: "c1", tool: "call_api", result: "200 OK" });
  send(3, "tests.end", { status: "failed", totals: { passed: 2, failed: 1 } });
  send(4, "rules.broken", { problems: ["package.json was modified"] });
  send(5, "message", { text: "Another step" }, "st2");
  send(0, "message.delta", { text: "I am wri" });
  send(0, "message.delta", { text: "ting" });
  expect(screen.getByText(/call_api/)).toBeVisible();
  expect(screen.getByText(/2 passed, 1 failed/)).toBeVisible();
  expect(screen.getByText(/package.json was modified/)).toBeVisible();
  expect(screen.getByText("I am writing")).toBeVisible();
  expect(screen.queryByText("Another step")).toBeNull();
  send(6, "message", { text: "I am writing a plan" });
  expect(screen.queryByText("I am writing")).toBeNull();
  expect(screen.getByText("I am writing a plan")).toBeVisible();
});

// Approving

test("approve: sends the commit on the screen", async () => {
  const { state, api } = server();
  const { calls } = renderApp("/runs/7", {
    ...api,
    "POST /api/steps/st1/merge": () => {
      state.step = { ...details, status: "merged", reviewed_by: "ada", reviewed_via: "app" };
      state.run = { ...run, status: "queued" };
      return { body: state.step };
    },
  });
  await click("Approve & merge");
  expect(await screen.findByText(/Approved by ada/)).toBeVisible();
  expect(calls).toContainEqual({ call: "POST /api/steps/st1/merge", body: { head_sha: SHA } });
});

test("approve: not while a newer commit is not shown", async () => {
  const { state, api } = server();
  const { calls } = renderApp("/runs/7", {
    ...api,
    "POST /api/steps/st1/merge": () => {
      state.step = { ...details, mr: { ...mr, sha: NEWER }, diff: [{ ...details.diff[0], text: "@@ -0,0 +1 @@\n+Feature: B\n" }] }; // prettier-ignore
      return error(409, "branch_moved", "The merge request changed. Review it again.");
    },
  });
  await tab(/Changes/);
  await click("Approve & merge");
  expect(await screen.findByText("The merge request changed. Review it again.")).toBeVisible();
  expect(await screen.findByText(/newer commit/)).toBeVisible();
  expect(screen.getByText("+Feature: A")).toBeVisible(); // nothing changes under the reviewer's eyes
  expect(screen.getByRole("button", { name: "Approve & merge" })).toBeDisabled();
  await click("Show the new version");
  expect(screen.getByText("+Feature: B")).toBeVisible();
  expect(screen.getByRole("button", { name: "Approve & merge" })).toBeEnabled();
  await click("Approve & merge");
  await waitFor(() => expect(calls.at(-1)).toBeDefined());
  expect(calls).toContainEqual({ call: "POST /api/steps/st1/merge", body: { head_sha: NEWER } });
});

test.each([
  ["the merge request", null],
  ["only its changes", mr],
])("approve: not without seeing the changes, when %s could not be loaded", async (_, mr) => {
  const git_problem = "GitLab cannot be reached";
  renderApp("/runs/7", server({ mr, diff: [], comments: [], git_problem }).api);
  expect(await screen.findByText(/GitLab cannot be reached/)).toBeVisible();
  expect(screen.getByText("plan")).toBeVisible();
  expect(screen.getByRole("button", { name: "Approve & merge" })).toBeDisabled();
});

test("buttons are disabled while an action runs", async () => {
  const { promise: waiting, resolve: answer } = Promise.withResolvers<object>();
  renderApp("/runs/7", server({}, { "POST /api/steps/st1/merge": () => waiting }).api);
  await click("Approve & merge");
  for (const name of ["Request changes", "Reject", "Re-run on latest main", "Rebase"])
    expect(screen.getByRole("button", { name })).toBeDisabled();
  act(() => answer({ body: step }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled());
});

test("somebody has already decided in GitLab", async () => {
  const { state, api } = server();
  renderApp("/runs/7?step=1", {
    ...api,
    "POST /api/steps/st1/merge": () => {
      state.step = { ...details, status: "rejected", reviewed_by: "rolf", reviewed_via: "gitlab" };
      state.run = { ...run, status: "rejected" };
      return error(409, "already_decided", "Somebody has already closed the merge request in GitLab");
    },
  });
  await click("Approve & merge");
  expect(await screen.findByText(/Rejected by rolf in GitLab/)).toBeVisible();
  expect(screen.getByText("Somebody has already closed the merge request in GitLab")).toBeVisible();
});

test("a conflict offers a way out", async () => {
  const problem = "There are conflicts with the target branch";
  const { api } = server({ mr: { ...mr, has_conflicts: true, problem } });
  const { calls } = renderApp("/runs/7", { ...api, "POST /api/steps/st1/rerun": { body: step } });
  expect(await screen.findByText(new RegExp(problem))).toBeVisible();
  expect(screen.getByRole("button", { name: "Approve & merge" })).toBeDisabled();
  await click("Re-run on latest main");
  await userEvent.click((await dialog()).getByRole("button", { name: "Re-run" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls).toContainEqual({ call: "POST /api/steps/st1/rerun", body: { feedback: null, fresh: true } });
});

// The other decisions

test("request changes, with the comments of the merge request", async () => {
  const { api } = server();
  const { calls } = renderApp("/runs/7", { ...api, "POST /api/steps/st1/request-changes": { body: step } });
  await click("Request changes");
  const form = await dialog();
  await userEvent.type(form.getByLabelText(/What should change/), "Shorter");
  expect(form.getByRole("checkbox", { name: /1 comment/ })).toBeChecked();
  await userEvent.click(form.getByRole("button", { name: "Request changes" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const body = { feedback: "Shorter", include_mr_comments: true };
  expect(calls).toContainEqual({ call: "POST /api/steps/st1/request-changes", body });
});

test("reject: asks first, and shows why it did not work", async () => {
  const { api } = server();
  const { calls } = renderApp("/runs/7", {
    ...api,
    "POST /api/steps/st1/reject": error(502, "gitlab_failed", "GitLab cannot be reached"),
  });
  await click("Reject");
  const form = await dialog();
  expect(calls.some((c) => c.call.startsWith("POST"))).toBe(false);
  await userEvent.click(form.getByRole("button", { name: "Reject" }));
  expect(await form.findByRole("alert")).toHaveTextContent("GitLab cannot be reached");
});

test("re-run after a failure, with the feedback that the agent has not seen", async () => {
  const { api } = server({ status: "failed", error: "Broken", feedback: "Shorter" }, {}, { status: "error" });
  const { calls } = renderApp("/runs/7", { ...api, "POST /api/steps/st1/rerun": { body: step } });
  await click("Re-run");
  const form = await dialog();
  expect(form.getByLabelText(/What should change/)).toHaveValue("Shorter");
  await userEvent.click(form.getByRole("button", { name: "Re-run" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const body = { feedback: "Shorter", fresh: false };
  expect(calls).toContainEqual({ call: "POST /api/steps/st1/rerun", body });
});

test("comment", async () => {
  const { state, api } = server();
  const { calls } = renderApp("/runs/7", {
    ...api,
    "POST /api/steps/st1/comment": () => {
      state.step = {
        ...details,
        comments: [{ ...details.comments[0], author: "ada", body: "Nice", via: "app" }],
      };
      return { status: 204 };
    },
  });
  await tab(/Comments/);
  await userEvent.type(screen.getByLabelText("New comment"), "Nice");
  await click("Comment");
  await waitFor(() => expect(screen.getByLabelText("New comment")).toHaveValue(""));
  expect(await screen.findByText("Nice")).toBeVisible();
  expect(calls).toContainEqual({ call: "POST /api/steps/st1/comment", body: { body: "Nice" } });
});

test("edit a file: starts from the version on the screen, then shows the new one", async () => {
  const { state, api } = server();
  const queries: string[] = [];
  const { calls } = renderApp("/runs/7", {
    ...api,
    "GET /api/products/p1/file": (_, query) => {
      queries.push(query.toString());
      return { body: { path: "features/a.feature", text: "Feature: A\n", size: 11 } };
    },
    "POST /api/steps/st1/edit": () => {
      state.step = { ...details, mr: { ...mr, sha: NEWER }, diff: [{ ...details.diff[0], text: "@@ -0,0 +1 @@\n+Feature: C\n" }] }; // prettier-ignore
      return { body: { head_sha: NEWER } };
    },
  });
  await tab(/Changes/);
  await click(`Edit ${FILE}`);
  const editor = await (await dialog()).findByLabelText(FILE);
  expect(new URLSearchParams(queries[0]).get("ref")).toBe(SHA);
  expect(new URLSearchParams(queries[0]).get("path")).toBe("features/a.feature");
  await userEvent.clear(editor);
  await userEvent.type(editor, "Feature: C");
  await click("Save");
  expect(await screen.findByText("+Feature: C")).toBeVisible();
  expect(screen.queryByText(/newer commit/)).toBeNull(); // it is their own
  expect(screen.getByRole("button", { name: "Approve & merge" })).toBeEnabled();
  const body = { path: FILE, content: "Feature: C", base_sha: SHA };
  expect(calls).toContainEqual({ call: "POST /api/steps/st1/edit", body });
});

// Before and after

test("after the last merge: run the tests that were merged", async () => {
  const merged = { status: "merged", reviewed_by: "ada", reviewed_via: "app", merge_sha: NEWER };
  const { api } = server(merged, {}, { status: "completed" }, merged);
  const { calls, location } = renderApp("/runs/7", {
    ...api,
    "POST /api/suites/s1/runs": { status: 201, body: { ...run, id: 8, kind: "execute", status: "queued" } },
    "GET /api/runs/8": { body: { ...run, id: 8, kind: "execute", status: "queued" } },
  });
  await click("Run tests now");
  await waitFor(() => expect(location()).toBe("/runs/8"));
  const body = { environment_id: "e1", ref: NEWER };
  expect(calls).toContainEqual({ call: "POST /api/suites/s1/runs", body });
});

const suite = {
  id: "s1",
  product_id: "p1",
  name: "Smoke",
  kind: "api",
  tag_expression: "",
  default_environment_id: "e2",
  destructive: false,
  pipeline_id: "pl1",
  spec: "Test the orders",
};
const product: FakeApi = {
  "GET /api/me": { body: ada },
  "GET /api/products/p1": { body: { id: "p1", slug: "orders", name: "Orders", description: "" } },
  "GET /api/environments": {
    body: [
      { id: "e1", slug: "qa", name: "Quality", color: "blue", is_production: false },
      { id: "e2", slug: "prod", name: "Production", color: "red", is_production: true },
    ],
  },
  "GET /api/suites": { body: [suite, { ...suite, id: "s2", name: "Old", pipeline_id: null }] },
  "GET /api/pipelines": { body: [{ id: "pl1", name: "bdd", steps: [] }] },
};

test("generate: start the agents of a suite", async () => {
  const { calls, location } = renderApp("/products/p1/suites", {
    ...product,
    ...server().api,
    "POST /api/suites/s1/generate": { status: 201, body: run },
  });
  expect(await screen.findByRole("button", { name: "Generate Old" })).toBeDisabled(); // no pipeline
  await click("Generate Smoke");
  const form = await dialog();
  expect(form.queryByRole("option", { name: "Production" })).toBeNull();
  expect(form.getByText("Test the orders")).toBeVisible();
  await userEvent.type(form.getByLabelText(/^Instructions/), "Only GET");
  await userEvent.click(form.getByRole("button", { name: "Generate" }));
  await waitFor(() => expect(location()).toBe("/runs/7"));
  const body = { environment_id: "e1", instructions: "Only GET" };
  expect(calls).toContainEqual({ call: "POST /api/suites/s1/generate", body });
});

test("dashboard: my reviews", async () => {
  const other = { ...run, id: 9, triggered_by: "rita" };
  renderApp("/", {
    ...product,
    "GET /api/products": { body: [] },
    "GET /api/dashboard": { body: [] },
    "GET /api/dashboard/reviews": {
      body: [
        { run, step, mine: true },
        { run: other, step: { ...step, position: 2 }, mine: false },
      ],
    },
  });
  const [first, second] = (await screen.findAllByRole("row", { name: /test-planner/ })).map((r) => within(r));
  expect(first!.getByRole("link", { name: /Run #7/ })).toHaveAttribute("href", "/runs/7?step=1");
  expect(first!.getByText("Yours")).toBeVisible();
  expect(second!.getByRole("link", { name: /Run #9/ })).toHaveAttribute("href", "/runs/9?step=2");
  expect(second!.queryByText("Yours")).toBeNull();
});
