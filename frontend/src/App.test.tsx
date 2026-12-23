import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { ada, bob, error, renderApp, signedOut } from "./test/app";

/** What the start page asks for */
const home = Object.fromEntries(
  ["dashboard", "dashboard/reviews", "products", "environments"].map((name) => [
    `GET /api/${name}`,
    { body: [] },
  ]),
);

test("signed out: shows the login page and remembers where you were", async () => {
  const { location } = renderApp("/users?sort=role", { "GET /api/me": signedOut });
  const link = await screen.findByRole("link", { name: "Sign in with GitHub" });
  expect(link).toHaveAttribute("href", "/api/auth/login?next=%2Fusers%3Fsort%3Drole");
  expect(location()).toBe("/login?next=%2Fusers%3Fsort%3Drole");
});

test.each([
  ["not_member", /not a member/],
  ["approval_needed", /approve this app/],
  ["expired", /took too long/],
  ["denied", /cancelled/],
  ["github_unavailable", /GitHub did not answer/],
  ["something-new", /did not work/],
])("login error %s is explained", async (code, message) => {
  renderApp(`/login?error=${code}`, { "GET /api/me": signedOut });
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getByRole("link", { name: "Sign in with GitHub" })).toBeVisible();
});

test("the login page sends signed-in users on", async () => {
  const { location } = renderApp("/login?next=%2Fusers", {
    "GET /api/me": { body: ada },
    "GET /api/users": { body: [ada] },
  });
  await waitFor(() => expect(location()).toBe("/users"));
});

test("the login page never sends users to another site", async () => {
  const { location } = renderApp("/login?next=%2F%2Fevil.example", { ...home, "GET /api/me": { body: ada } });
  await screen.findByRole("navigation");
  expect(location()).toBe("/");
});

test("admins see their name and all entries", async () => {
  renderApp("/", { ...home, "GET /api/me": { body: ada } });
  const nav = await screen.findByRole("navigation");
  expect(within(nav).getByRole("link", { name: "Home" })).toBeVisible();
  expect(within(nav).getByRole("link", { name: "Users" })).toBeVisible();
  expect(screen.getByText("Ada Lovelace")).toBeVisible();
});

test("viewers do not see admin entries, and get a clear answer if they open one", async () => {
  renderApp("/users", { "GET /api/me": { body: bob } });
  const nav = await screen.findByRole("navigation");
  expect(within(nav).queryByRole("link", { name: "Users" })).toBeNull();
  expect(screen.getByText("bob")).toBeVisible(); // no name on GitHub: the login is shown
  expect(screen.getByRole("alert")).toHaveTextContent("This page is for admins");
});

test("unknown page", async () => {
  renderApp("/nope", { "GET /api/me": { body: bob } });
  expect(await screen.findByText("Page not found")).toBeVisible();
  expect(screen.getByRole("navigation")).toBeVisible();
});

test("sign out", async () => {
  let signedIn = true;
  const { calls, location } = renderApp("/", {
    ...home,
    "GET /api/me": () => (signedIn ? { body: ada } : signedOut),
    "POST /api/auth/logout": () => {
      signedIn = false;
      return { status: 204 };
    },
  });
  await userEvent.click(await screen.findByRole("button", { name: /Ada Lovelace/ }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Sign out" }));
  expect(await screen.findByRole("link", { name: "Sign in with GitHub" })).toBeVisible();
  expect(calls.map((c) => c.call)).toContain("POST /api/auth/logout");
  expect(location()).toBe("/login");
});

test("a session that ends while the app is open leads to the login page", async () => {
  const { location } = renderApp("/users", { "GET /api/me": { body: ada }, "GET /api/users": signedOut });
  expect(await screen.findByRole("link", { name: "Sign in with GitHub" })).toBeVisible();
  expect(location()).toBe("/login?next=%2Fusers");
});

test("when the server is down the app says so and can try again", async () => {
  let up = false;
  renderApp("/", {
    ...home,
    "GET /api/me": () => (up ? { body: ada } : { status: 502, body: "Bad gateway" }),
  });
  expect(await screen.findByRole("alert")).toHaveTextContent("The server did not answer as expected (502)");
  up = true;
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("navigation")).toBeVisible();
});

test("users: change a role", async () => {
  let role = "viewer";
  const { calls } = renderApp("/users", {
    "GET /api/me": { body: ada },
    "GET /api/users": () => ({ body: [ada, { ...bob, role }] }),
    "PUT /api/users/2/role": (body) => {
      role = (body as { role: string }).role;
      return { body: { ...bob, role } };
    },
  });
  await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Role of bob" }), "qa");
  await waitFor(() => expect(screen.getByRole("combobox", { name: "Role of bob" })).toHaveValue("qa"));
  expect(calls).toContainEqual({ call: "PUT /api/users/2/role", body: { role: "qa" } });
});

test("users: their names in GitLab", async () => {
  let gitlab_username: string | null = null;
  const { calls } = renderApp("/users", {
    "GET /api/me": { body: ada },
    "GET /api/users": () => ({ body: [{ ...bob, gitlab_username }] }),
    "PUT /api/users/2/gitlab": (body) => {
      gitlab_username = (body as { username: string }).username;
      return { body: { ...bob, gitlab_username } };
    },
  });
  const field = await screen.findByRole("textbox", { name: "GitLab name of bob" });
  await userEvent.click(field);
  await userEvent.tab(); // nothing was changed
  await userEvent.type(field, "bob.b{Enter}");
  await waitFor(() =>
    expect(calls).toContainEqual({ call: "PUT /api/users/2/gitlab", body: { username: "bob.b" } }),
  );
  expect(calls.filter((c) => c.call.startsWith("PUT"))).toHaveLength(1);
  expect(await screen.findByDisplayValue("bob.b")).toBeVisible();
});

test("users: the server's reason is shown when a change is refused", async () => {
  renderApp("/users", {
    "GET /api/me": { body: ada },
    "GET /api/users": { body: [ada] },
    "PUT /api/users/1/role": error(409, "configured_admin", "ada is an admin by ADMIN_GITHUB_LOGINS"),
  });
  const role = await screen.findByRole("combobox", { name: "Role of ada" });
  await userEvent.selectOptions(role, "viewer");
  expect(await screen.findByRole("alert")).toHaveTextContent("ada is an admin by ADMIN_GITHUB_LOGINS");
  expect(role).toHaveValue("admin");
});
