import { act, render } from "@testing-library/react";
import { createMemoryRouter } from "react-router";
import { vi } from "vitest";
import { App, routes } from "../App";
import type { User } from "../api/client";

export const ada: User = { id: "1", login: "ada", name: "Ada Lovelace", avatar_url: null, role: "admin" };
export const bob: User = { id: "2", login: "bob", name: null, avatar_url: null, role: "viewer" };

type Reply = { status?: number; body?: unknown };
export type FakeApi = Record<
  string,
  Reply | ((body: unknown, query: URLSearchParams) => Reply | Promise<Reply>)
>;

export const error = (status: number, code: string, message: string): Reply => ({
  status,
  body: { error: { code, message } },
});
export const signedOut = error(401, "not_signed_in", "Sign in first");

/** What the frame around every page asks for. Tests can give their own answers. */
const QUIET: FakeApi = {
  "GET /api/notifications": { body: { unread: 0, items: [] } },
  "GET /api/health": { body: { gitlab: "ok", gitlab_problem: null } },
};

/** Shows the real app at `path`. The keys of `api` look like "GET /api/me". Returns the calls it received. */
export function renderApp(path: string, api: FakeApi) {
  const calls: { call: string; body: unknown; version?: string }[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const { pathname, searchParams } = new URL(request.url);
    const call = `${request.method} ${pathname}`;
    const text = await request.text();
    const body: unknown = text ? JSON.parse(text) : undefined;
    const version = request.headers.get("If-Match");
    const quiet = api[call] ? undefined : QUIET[call];
    if (quiet) return Response.json((quiet as Reply).body);
    calls.push({ call, body, ...(version && { version }) });
    const entry = api[call];
    if (!entry) throw new Error(`The test has no answer for ${call}`);
    const reply = typeof entry === "function" ? await entry(body, searchParams) : entry;
    if (reply.status === 204) return new Response(null, { status: 204 });
    return Response.json(reply.body, { status: reply.status ?? 200 });
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(<App router={router} />);
  const location = () => router.state.location.pathname + router.state.location.search;
  return { calls, location, router };
}

/** Replaces the browser's EventSource. The newest one is `FakeEventSource.last`. */
export class FakeEventSource extends EventTarget {
  static readonly CLOSED = 2;
  static all: FakeEventSource[] = [];
  static get last() {
    return FakeEventSource.all.at(-1);
  }
  readonly url: string;
  readyState = 1;
  onmessage: ((event: { data: string; lastEventId: string }) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(url: string) {
    super();
    this.url = url;
    FakeEventSource.all.push(this);
  }
  close() {
    this.readyState = FakeEventSource.CLOSED;
  }
  send(id: number, type: string, payload: object) {
    act(() => this.onmessage?.({ data: JSON.stringify({ type, payload }), lastEventId: String(id) }));
  }
  end() {
    act(() => void this.dispatchEvent(new Event("end")));
  }
  /** The server refused, so the browser does not connect again by itself. */
  fail() {
    this.close();
    act(() => this.onerror?.());
  }
}
