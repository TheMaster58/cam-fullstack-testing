/** The pages where admins configure agents and what they use. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { ada, bob, error, type FakeApi, renderApp } from "./test/app";

const admin: FakeApi = { "GET /api/me": { body: ada } };
const viewer: FakeApi = { "GET /api/me": { body: bob } };
const T1 = "2026-12-01T10:00:00.000001Z";
const T2 = "2026-12-02T10:00:00.000002Z";

const version = (n: number, content: string) => ({
  id: `v${n}`,
  version: n,
  content,
  note: n > 1 ? `Note ${n}` : null,
  created_by: "ada",
  created_at: T1,
});
const prompt = {
  id: "p1",
  name: "writer",
  description: null,
  active_version_id: "v2",
  updated_at: T1,
  versions: [version(2, "Write tests."), version(1, "Write.")],
};
const skill = {
  id: "k1",
  name: "style",
  description: "How",
  content: "Be brief.",
  files: {},
  updated_at: T1,
};
const script = {
  id: "c1",
  name: "count",
  description: null,
  interpreter: "python",
  content: "print(1)",
  timeout_s: 300,
  updated_at: T1,
};
const mcpTool = (name: string) => ({ name, description: `Does ${name}`, input_schema: {} });
const server = {
  id: "m1",
  name: "playwright",
  description: null,
  type: "local",
  enabled: true,
  command: "playwright-mcp",
  args: ["--headless", "--isolated"],
  env: { MODE: "fast" },
  url: null,
  headers: {},
  timeout_ms: null,
  tools: [mcpTool("click"), mcpTool("open")],
  updated_at: T1,
};
const helper = {
  id: "a2",
  name: "explorer",
  display_name: null,
  description: "Explores",
  model: null,
  enabled: true,
  updated_at: T1,
};
const agent = {
  ...helper,
  id: "a1",
  name: "bdd-writer",
  description: "Writes",
  reasoning_effort: null,
  prompt_id: "p1",
  pinned_prompt_version_id: null,
  infer: true,
  tools: [{ kind: "builtin", name: "files.read", mcp_server_id: null }],
  skill_ids: ["k1"],
  script_ids: [],
  subagent_ids: [],
  issues: [],
};
const step = (position: number, name: string) => ({
  position,
  name,
  agent_id: position === 1 ? "a1" : "a2",
  agent_name: position === 1 ? "bdd-writer" : "explorer",
  input_template: "{input}",
  requires_approval: true,
});
const pipeline = {
  id: "l1",
  name: "bdd",
  description: null,
  steps: [step(1, "Write"), step(2, "Check")],
  updated_at: T1,
};
const tools = {
  custom: [{ name: "call_api", description: "Calls an API", input_schema: {} }],
  builtin: [
    { name: "files.read", description: "Read and search files", risky: false },
    { name: "shell", description: "Run any shell command on the host", risky: true },
  ],
};
const lists: FakeApi = {
  "GET /api/agents": { body: [agent, helper] },
  "GET /api/prompts": {
    body: [{ id: "p1", name: "writer", description: null, active_version: 2, updated_at: T1 }],
  },
  "GET /api/skills": { body: [skill] },
  "GET /api/scripts": { body: [script] },
  "GET /api/mcp-servers": { body: [server] },
  "GET /api/pipelines": { body: [pipeline] },
  "GET /api/tools": { body: tools },
  "GET /api/agents/a1": { body: agent },
  "GET /api/prompts/p1": { body: prompt },
  "GET /api/skills/k1": { body: skill },
  "GET /api/scripts/c1": { body: script },
  "GET /api/mcp-servers/m1": { body: server },
  "GET /api/pipelines/l1": { body: pipeline },
};
const AREAS = [
  ["agents", "a1", "bdd-writer", "New agent"],
  ["prompts", "p1", "writer", "New prompt"],
  ["skills", "k1", "style", "New skill"],
  ["scripts", "c1", "count", "New script"],
  ["mcp-servers", "m1", "playwright", "New MCP server"],
  ["pipelines", "l1", "bdd", "New pipeline"],
] as const;

const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
/** Typing "{" with userEvent has a special meaning. */
const fill = async (label: string | RegExp, value: string) =>
  fireEvent.change(await screen.findByLabelText(label), { target: { value } });
const sent = (calls: { call: string; body: unknown }[], call: string) =>
  calls.filter((c) => c.call === call).map((c) => c.body);

describe.each(AREAS)("%s", (area, id, name, create) => {
  test("list, open, and what only admins may do", async () => {
    const { location } = renderApp(`/${area}`, { ...admin, ...lists });
    await userEvent.click(await screen.findByRole("link", { name }));
    expect(location()).toBe(`/${area}/${id}`);
    expect((await screen.findAllByLabelText(/^Name/))[0]).toHaveValue(name);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled(); // nothing to save
  });

  test("empty, and an error", async () => {
    let broken = true;
    renderApp(`/${area}`, {
      ...admin,
      [`GET /api/${area}`]: () => (broken ? error(500, "x", "It broke") : { body: [] }),
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("It broke");
    broken = false;
    await click("Try again");
    expect(await screen.findByText(/^There are no .* yet/)).toBeVisible();
    expect(screen.getByRole("link", { name: create })).toHaveAttribute("href", `/${area}/new`);
  });

  test("viewers read", async () => {
    const { calls } = renderApp(`/${area}`, { ...viewer, ...lists });
    await userEvent.click(await screen.findByRole("link", { name }));
    expect((await screen.findAllByLabelText(/^Name/))[0]).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Save|Delete|Discard|Discover/ })).toBeNull();
    expect(calls.map((c) => c.call)).not.toContain("GET /api/secrets");
  });

  test("viewers cannot open the form for a new one", async () => {
    renderApp(`/${area}/new`, { ...viewer, ...lists });
    expect(await screen.findByRole("alert")).toHaveTextContent("for admins");
  });

  test("deleting something in use says by what", async () => {
    renderApp(`/${area}`, {
      ...admin,
      ...lists,
      [`DELETE /api/${area}/${id}`]: error(409, "in_use", "It is used by the agent x"),
    });
    await click(`Delete ${name}`);
    await click("Delete");
    expect(await screen.findByRole("alert")).toHaveTextContent("used by the agent x");
  });

  test("somebody else was faster", async () => {
    let current: { updated_at: string; description: string | null } = lists[
      `GET /api/${area}/${id}`
    ] as never;
    current = (current as unknown as { body: typeof current }).body;
    const put = `PUT /api/${area}/${id}`;
    const { calls } = renderApp(`/${area}/${id}`, {
      ...admin,
      ...lists,
      [`GET /api/${area}/${id}`]: () => ({ body: current }),
      [put]: error(409, "changed", "It was changed in the meantime. Reload it and try again."),
    });
    await fill(/^Description/, "Mine");
    await click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("changed in the meantime");
    expect(screen.getByLabelText(/^Description/)).toHaveValue("Mine"); // still there, to copy it
    expect(calls.find((c) => c.call === put)?.version).toBe(T1);
    current = { ...current, description: "Theirs", updated_at: T2 };
    await click("Load the current version");
    await waitFor(() => expect(screen.getByLabelText(/^Description/)).toHaveValue("Theirs"));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("unsaved changes", () => {
  test("leaving asks first", async () => {
    const { location } = renderApp("/skills/k1", { ...admin, ...lists });
    await fill(/^Description/, "Changed");
    await userEvent.click(screen.getByRole("link", { name: "Agents" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(location()).toBe("/skills/k1");
    await userEvent.click(dialog.getByRole("button", { name: "Stay" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByLabelText(/^Description/)).toHaveValue("Changed");

    await userEvent.click(screen.getByRole("link", { name: "Agents" }));
    await click("Leave without saving");
    await waitFor(() => expect(location()).toBe("/agents"));
  });

  test("closing the browser tab asks too, but only while something is unsaved", async () => {
    renderApp("/skills/k1", { ...admin, ...lists });
    await screen.findByLabelText(/^Description/);
    const closing = () => !window.dispatchEvent(new Event("beforeunload", { cancelable: true }));
    expect(closing()).toBe(false);
    await fill(/^Description/, "Changed");
    expect(closing()).toBe(true);
    await click("Discard changes");
    expect(screen.getByLabelText(/^Description/)).toHaveValue("How");
    expect(closing()).toBe(false);
  });

  test("after saving nobody is asked, and the next save is based on the new version", async () => {
    let n = 1;
    const put = "PUT /api/skills/k1";
    const { calls, location } = renderApp("/skills/k1", {
      ...admin,
      ...lists,
      [put]: (body) => ({ body: { ...skill, ...(body as object), updated_at: `2026-12-0${++n}T10:00:00Z` } }),
    });
    await fill(/^Description/, "One");
    await click("Save");
    expect(await screen.findByText("Saved")).toBeVisible();
    await fill(/^Description/, "Two");
    await click("Save");
    await waitFor(() => expect(sent(calls, put)).toHaveLength(2));
    expect(calls.filter((c) => c.call === put).map((c) => c.version)).toEqual([T1, "2026-12-02T10:00:00Z"]);
    await screen.findByText("Saved");
    await userEvent.click(screen.getByRole("link", { name: "Agents" }));
    await waitFor(() => expect(location()).toBe("/agents"));
  });
});

test("nothing can be typed while it is being saved, or by viewers", async () => {
  let finish = () => {};
  const saved = new Promise<void>((resolve) => (finish = resolve));
  renderApp("/skills/k1", {
    ...admin,
    ...lists,
    "PUT /api/skills/k1": async () => (await saved, { body: skill }),
  });
  expect(await screen.findByLabelText("Text")).not.toHaveAttribute("readonly");
  await fill(/^Description/, "Changed");
  await click("Save");
  await waitFor(() => expect(screen.getByLabelText("Text")).toHaveAttribute("readonly"));
  finish();
  await waitFor(() => expect(screen.getByLabelText("Text")).not.toHaveAttribute("readonly"));
});

test("a failed reload keeps what was typed", async () => {
  let broken = false;
  renderApp("/skills/k1", {
    ...admin,
    ...lists,
    "GET /api/skills/k1": () => (broken ? error(500, "x", "It broke") : { body: skill }),
    "PUT /api/skills/k1": error(409, "changed", "It was changed in the meantime"),
  });
  await fill(/^Description/, "Mine");
  await click("Save");
  broken = true;
  await click("Load the current version");
  expect(await screen.findByText("It broke")).toBeVisible();
  expect(screen.getByLabelText(/^Description/)).toHaveValue("Mine");
});

test.each([
  ["/agents/a1", "GET /api/skills"],
  ["/pipelines/l1", "GET /api/agents"],
])("%s stays when a refresh of its choices fails", async (path, request) => {
  let broken = false;
  const { calls } = renderApp(path, {
    ...admin,
    ...lists,
    [request]: () => (broken ? error(500, "x", "It broke") : (lists[request] as { body: unknown })),
    [`PUT /api${path}`]: lists[`GET /api${path}`]!,
  });
  await fill(/^Description/, "Mine");
  broken = true;
  await click("Save"); // refreshes the lists
  await waitFor(() => expect(sent(calls, request)).toHaveLength(2));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(screen.getByRole("button", { name: "Save" })).toBeVisible();
});

describe("agents", () => {
  test("tools are grouped by where they come from, and risky ones are marked", async () => {
    const { calls } = renderApp("/agents/a1", { ...admin, ...lists, "PUT /api/agents/a1": { body: agent } });
    const builtin = within(await screen.findByRole("group", { name: "Copilot" }));
    expect(builtin.getByRole("checkbox", { name: /files\.read/ })).toBeChecked();
    expect(builtin.getByRole("checkbox", { name: /shell/ })).toHaveAccessibleDescription(/any shell command/);
    expect(builtin.getByText("Risky")).toBeVisible();
    expect(within(screen.getByRole("group", { name: "This app" })).getByText("call_api")).toBeVisible();

    const mcp = within(screen.getByRole("group", { name: "MCP server playwright" }));
    await userEvent.click(mcp.getByRole("checkbox", { name: /^click/ }));
    await userEvent.click(mcp.getByRole("checkbox", { name: /^All tools/ }));
    expect(mcp.getByRole("checkbox", { name: /^open/ })).toBeDisabled(); // part of "all"
    await userEvent.click(screen.getByRole("checkbox", { name: /^explorer/ }));
    expect(screen.queryByRole("checkbox", { name: /^bdd-writer/ })).toBeNull(); // not its own sub-agent
    await click("Save");
    await waitFor(() => expect(sent(calls, "PUT /api/agents/a1")).toHaveLength(1));
    expect(sent(calls, "PUT /api/agents/a1")[0]).toEqual({
      name: "bdd-writer",
      display_name: null,
      description: "Writes",
      model: null,
      reasoning_effort: null,
      prompt_id: "p1",
      pinned_prompt_version_id: null,
      infer: true,
      enabled: true,
      tools: [
        { kind: "builtin", name: "files.read", mcp_server_id: null },
        { kind: "mcp", name: "*", mcp_server_id: "m1" },
      ],
      skill_ids: ["k1"],
      script_ids: [],
      subagent_ids: ["a2"],
    });
  });

  test("problems appear next to the form after saving", async () => {
    const issues = [
      { severity: "error", agent: "bdd-writer", message: "Agent 'bdd-writer' has no prompt" },
      { severity: "warning", agent: "bdd-writer", message: "No tools have been discovered yet" },
    ];
    renderApp("/agents/a1", {
      ...admin,
      ...lists,
      "PUT /api/agents/a1": { body: { ...agent, prompt_id: null, issues } },
    });
    const state = within(await screen.findByRole("region", { name: "Can it run?" }));
    expect(state.getByText(/no problems/i)).toBeVisible();
    await userEvent.selectOptions(screen.getByLabelText(/^Prompt$/), "");
    await click("Save");
    expect(await state.findByText(/has no prompt/)).toBeVisible();
    expect(state.getByText(/discovered yet/)).toBeVisible();
    expect(state.queryByText(/no problems/i)).toBeNull();
  });

  test("a tool that is gone stays visible until it is removed", async () => {
    const gone = { kind: "mcp", name: "drag", mcp_server_id: "m1" };
    renderApp("/agents/a1", {
      ...admin,
      ...lists,
      "GET /api/agents/a1": { body: { ...agent, tools: [gone] } },
    });
    const box = await screen.findByRole("checkbox", { name: /^drag/ });
    expect(box).toBeChecked();
    expect(box).toHaveAccessibleDescription(/does not have it/);
  });

  test("pin a version of the prompt; another prompt forgets it", async () => {
    const other = { id: "p9", name: "other", description: null, active_version: 1, updated_at: T1 };
    const { calls } = renderApp("/agents/a1", {
      ...admin,
      ...lists,
      "GET /api/prompts": { body: [{ ...prompt, active_version: 2 }, other] },
      "GET /api/prompts/p9": { body: { ...prompt, id: "p9", versions: [] } },
      "PUT /api/agents/a1": { body: agent },
    });
    await screen.findByRole("option", { name: /^Version 1/ });
    await userEvent.selectOptions(screen.getByLabelText(/^Version of the prompt/), "v1");
    await userEvent.selectOptions(screen.getByLabelText(/^Prompt$/), "p9");
    await click("Save");
    await waitFor(() =>
      expect(sent(calls, "PUT /api/agents/a1")[0]).toMatchObject({
        prompt_id: "p9",
        pinned_prompt_version_id: null,
      }),
    );
  });

  test("create one and stay on its page", async () => {
    const { location } = renderApp("/agents/new", {
      ...admin,
      ...lists,
      "POST /api/agents": { status: 201, body: agent },
    });
    await fill(/^Name/, "bdd-writer");
    await click("Save");
    await waitFor(() => expect(location()).toBe("/agents/a1"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("prompts", () => {
  test("a new text becomes a new version", async () => {
    const post = "POST /api/prompts/p1/versions";
    const saved = {
      ...prompt,
      versions: [version(3, "Better."), ...prompt.versions],
      active_version_id: "v3",
    };
    const { calls } = renderApp("/prompts/p1", { ...admin, ...lists, [post]: { status: 201, body: saved } });
    expect(await screen.findByLabelText("Text")).toHaveValue("Write tests.");
    await fill("Text", "Better.");
    await fill(/^What changed/, "Shorter");
    await click("Save");
    expect(await screen.findByText("Version 3")).toBeVisible();
    expect(sent(calls, post)).toEqual([{ content: "Better.", note: "Shorter", activate: true }]);
    expect(calls.some((c) => c.call.startsWith("PUT"))).toBe(false); // name and description are the same
    expect(screen.getByLabelText(/^What changed/)).toHaveValue("");
  });

  test("name and text together: the second request is based on the first", async () => {
    const post = "POST /api/prompts/p1/versions";
    const { calls } = renderApp("/prompts/p1", {
      ...admin,
      ...lists,
      "PUT /api/prompts/p1": { body: { ...prompt, name: "author", updated_at: T2 } },
      [post]: { status: 201, body: { ...prompt, name: "author" } },
    });
    await fill(/^Name/, "author");
    await fill("Text", "Better.");
    await click("Save");
    await waitFor(() => expect(calls.find((c) => c.call === post)?.version).toBe(T2));
  });

  test("activate an old version, and compare", async () => {
    const back = { ...prompt, active_version_id: "v1", updated_at: T2 };
    renderApp("/prompts/p1", {
      ...admin,
      ...lists,
      "POST /api/prompts/p1/versions/v1/activate": { body: back },
    });
    await click("Compare version 1");
    expect(await screen.findByRole("figure", { name: /Differences/ })).toHaveTextContent(
      "Write. → Write tests.",
    );
    await userEvent.selectOptions(screen.getByLabelText("After"), "v1");
    expect(await screen.findByRole("figure", { name: /Differences/ })).toHaveTextContent("Write. → Write.");
    await click("Activate version 1");
    await waitFor(() => expect(screen.getByLabelText("Text")).toHaveValue("Write."));
    expect(screen.queryByRole("button", { name: "Activate version 1" })).toBeNull();
  });

  test("viewers can compare versions too", async () => {
    renderApp("/prompts/p1", { ...viewer, ...lists });
    await click("Compare version 1");
    expect(await screen.findByRole("figure", { name: /Differences/ })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Activate/ })).toBeNull();
  });

  test("create one", async () => {
    const { calls } = renderApp("/prompts/new", {
      ...admin,
      ...lists,
      "POST /api/prompts": { status: 201, body: prompt },
    });
    await fill(/^Name/, "writer");
    await fill("Text", "Use {input}.");
    await click("Save");
    await waitFor(() =>
      expect(sent(calls, "POST /api/prompts")).toEqual([
        { name: "writer", description: null, content: "Use {input}.", note: null },
      ]),
    );
  });
});

test("skills: extra files", async () => {
  const { calls } = renderApp("/skills/k1", { ...admin, ...lists, "PUT /api/skills/k1": { body: skill } });
  await click("Add a file");
  await fill(/^Path of file 1/, "examples/api.md");
  await fill("Text of file 1", "# API");
  await click("Add a file");
  await fill(/^Path of file 2/, "examples/api.md");
  await click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent("examples/api.md is there twice");
  await click("Remove file 2");
  await click("Save");
  await waitFor(() =>
    expect(sent(calls, "PUT /api/skills/k1")).toEqual([
      { name: "style", description: "How", content: "Be brief.", files: { "examples/api.md": "# API" } },
    ]),
  );
});

test("scripts: change the text and the time limit", async () => {
  const { calls } = renderApp("/scripts/c1", { ...admin, ...lists, "PUT /api/scripts/c1": { body: script } });
  await fill("Text", "echo {x}");
  await userEvent.selectOptions(screen.getByLabelText(/^Language/), "bash");
  await fill(/^Time limit/, "20");
  await click("Save");
  await waitFor(() =>
    expect(sent(calls, "PUT /api/scripts/c1")).toEqual([
      { name: "count", description: null, interpreter: "bash", content: "echo {x}", timeout_s: 20 },
    ]),
  );
});

test("scripts: viewers are told that the text is for admins", async () => {
  renderApp("/scripts/c1", {
    ...viewer,
    ...lists,
    "GET /api/scripts/c1": { body: { ...script, content: null } },
  });
  expect(await screen.findByText(/Only admins can see/)).toBeVisible();
  expect(screen.queryByLabelText("Text")).toBeNull();
});

describe("MCP servers", () => {
  test("a local server", async () => {
    const put = "PUT /api/mcp-servers/m1";
    const { calls } = renderApp("/mcp-servers/m1", { ...admin, ...lists, [put]: { body: server } });
    expect(await screen.findByLabelText(/^Arguments/)).toHaveValue("--headless\n--isolated");
    expect(screen.queryByLabelText(/^Address/)).toBeNull();
    await fill(/^Arguments/, "--key\n${secret:A}\n\n--name=a b");
    await fill(/^Variables/, "MODE=slow");
    await click("Save");
    await waitFor(() => expect(sent(calls, put)).toHaveLength(1));
    expect(sent(calls, put)[0]).toEqual({
      name: "playwright",
      description: null,
      type: "local",
      command: "playwright-mcp",
      args: ["--key", "${secret:A}", "--name=a b"],
      env: { MODE: "slow" },
      url: null,
      headers: {},
      timeout_ms: null,
      enabled: true,
    });
  });

  test("a remote server", async () => {
    const post = "POST /api/mcp-servers";
    const { calls } = renderApp("/mcp-servers/new", {
      ...admin,
      ...lists,
      [post]: { status: 201, body: server },
    });
    await fill(/^Name/, "jira");
    await userEvent.selectOptions(screen.getByLabelText(/^Type/), "http");
    expect(screen.queryByLabelText(/^Command/)).toBeNull();
    await fill(/^Address/, "https://jira.example/mcp");
    await fill(/^Headers/, "Authorization: Bearer ${secret:JIRA}");
    await click("Save");
    await waitFor(() => expect(sent(calls, post)).toHaveLength(1));
    expect(sent(calls, post)[0]).toMatchObject({
      type: "http",
      url: "https://jira.example/mcp",
      command: null,
      headers: { Authorization: "Bearer ${secret:JIRA}" },
    });
  });

  test("discover its tools", async () => {
    renderApp("/mcp-servers/m1", {
      ...admin,
      ...lists,
      "POST /api/mcp-servers/m1/discover": {
        body: { tools: [mcpTool("drag")], missing: [{ agent: "bdd-writer", tool: "click" }] },
      },
    });
    expect(await screen.findByText("click")).toBeVisible();
    await click("Discover tools");
    expect(await screen.findByText("drag")).toBeVisible();
    expect(screen.queryByText("open")).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent("bdd-writer uses click");
    await fill(/^Description/, "x");
    expect(screen.getByRole("button", { name: "Discover tools" })).toBeDisabled(); // it uses what is saved
  });

  test("why discovery failed", async () => {
    renderApp("/mcp-servers/m1", {
      ...admin,
      ...lists,
      "POST /api/mcp-servers/m1/discover": error(503, "no_worker", "The worker for agents is not running"),
    });
    await click("Discover tools");
    expect(await screen.findByRole("alert")).toHaveTextContent("worker for agents is not running");
  });

  test("viewers do not see the settings", async () => {
    const hidden = { ...server, command: null, args: null, env: null, headers: null };
    renderApp("/mcp-servers/m1", { ...viewer, ...lists, "GET /api/mcp-servers/m1": { body: hidden } });
    expect(await screen.findByText(/Only admins can see/)).toBeVisible();
    expect(screen.queryByLabelText(/^Command/)).toBeNull();
    expect(screen.getByText("open")).toBeVisible();
  });
});

describe("pipelines", () => {
  test("reorder, remove and add steps; new ones need approval", async () => {
    const put = "PUT /api/pipelines/l1";
    const { calls } = renderApp("/pipelines/l1", { ...admin, ...lists, [put]: { body: pipeline } });
    expect(await screen.findByRole("button", { name: "Move step 1 up" })).toBeDisabled();
    await click("Move step 2 up");
    expect(within(screen.getByRole("group", { name: "Step 1" })).getByLabelText(/^Name/)).toHaveValue(
      "Check",
    );
    await click("Remove step 2");
    await click("Add a step");
    const added = within(screen.getByRole("group", { name: "Step 2" }));
    expect(added.getByRole("switch", { name: /^Requires approval/ })).toBeChecked();
    fireEvent.change(added.getByLabelText(/^Name/), { target: { value: "Review" } });
    await userEvent.selectOptions(added.getByLabelText(/^Agent/), "a1");
    await click("Save");
    await waitFor(() => expect(sent(calls, put)).toHaveLength(1));
    const { steps } = sent(calls, put)[0] as { steps: object[] };
    expect(steps).toEqual([
      { name: "Check", agent_id: "a2", input_template: "{input}", requires_approval: true },
      { name: "Review", agent_id: "a1", input_template: "{input}\n\n{previous}", requires_approval: true },
    ]);
  });

  test("a pipeline that is running cannot change", async () => {
    renderApp("/pipelines/l1", {
      ...admin,
      ...lists,
      "PUT /api/pipelines/l1": error(
        409,
        "run_active",
        "Pipeline 'bdd' cannot change while it is used by run #7",
      ),
    });
    await userEvent.click((await screen.findAllByRole("switch", { name: /^Requires approval/ }))[0]!);
    await click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("run #7");
    expect(screen.queryByRole("button", { name: "Load the current version" })).toBeNull();
  });
});
