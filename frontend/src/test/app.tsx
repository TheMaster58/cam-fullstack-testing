import { render } from "@testing-library/react";
import { createMemoryRouter } from "react-router";
import { vi } from "vitest";
import { App, routes } from "../App";
import type { User } from "../api/client";

export const ada: User = { id: "1", login: "ada", name: "Ada Lovelace", avatar_url: null, role: "admin" };
export const bob: User = { id: "2", login: "bob", name: null, avatar_url: null, role: "viewer" };

type Reply = { status?: number; body?: unknown };
export type FakeApi = Record<string, Reply | ((body: unknown) => Reply)>;

export const error = (status: number, code: string, message: string): Reply => ({
  status,
  body: { error: { code, message } },
});
export const signedOut = error(401, "not_signed_in", "Sign in first");

/** Shows the real app at `path`. The keys of `api` look like "GET /api/me". Returns the calls it received. */
export function renderApp(path: string, api: FakeApi) {
  const calls: { call: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const call = `${request.method} ${new URL(request.url).pathname}`;
    const text = await request.text();
    const body: unknown = text ? JSON.parse(text) : undefined;
    calls.push({ call, body });
    const entry = api[call];
    if (!entry) throw new Error(`The test has no answer for ${call}`);
    const reply = typeof entry === "function" ? entry(body) : entry;
    if (reply.status === 204) return new Response(null, { status: 204 });
    return Response.json(reply.body, { status: reply.status ?? 200 });
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(<App router={router} />);
  const location = () => router.state.location.pathname + router.state.location.search;
  return { calls, location, router };
}
