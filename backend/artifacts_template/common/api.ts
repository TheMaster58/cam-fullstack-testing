/**
 * Sends requests to the API under test and remembers the last answer.
 *
 * It uses `fetch` and not Playwright's `request`, because Playwright writes the headers of its requests,
 * and with them the access token, into traces and error messages.
 */
import { join, onlyService, type Service } from "./services.ts";
import { canRefresh, redact, token } from "./token.ts";

type Answer = { status: number; statusText: string; text: string; json?: unknown };
type Request = { method: string; path: string; body?: string; headers?: Record<string, string> };

export class Api {
  readonly saved = new Map<string, unknown>();
  private service?: Service & { base_url: string };
  private authenticated = true;
  private answer?: Answer;
  private log: string[] = [];

  use(service: Service & { base_url: string }, { authenticated }: { authenticated: boolean }) {
    this.service = service;
    this.authenticated = authenticated;
  }

  /** From now on without a token, but still with the same service. */
  signOut() {
    this.authenticated = false;
  }

  async send(request: Request): Promise<void> {
    this.answer = undefined;
    const service = (this.service ??= onlyService("api"));
    const url = join(service, request.path);
    let bearer = this.authenticated ? await token(service) : null;
    let response = await this.fetch(url, request, bearer);
    if (response.status === 401 && bearer && canRefresh()) {
      // It may have ended early. If the service refuses the new one too, the test sees the 401.
      bearer = await token(service, { refresh: true });
      response = await this.fetch(url, request, bearer);
    }
    const text = await response.text();
    this.answer = { status: response.status, statusText: response.statusText, text };
    try {
      this.answer.json = JSON.parse(text);
    } catch {
      // checked by the steps that need JSON
    }
    this.log.push(
      `${request.method} ${url}\n${request.body ?? ""}\n→ ${response.status} ${response.statusText}\n${text}`,
    );
  }

  private async fetch(url: string, { method, body, headers }: Request, bearer: string | null) {
    const all = new Headers({ Accept: "application/json", ...headers });
    if (body !== undefined && !all.has("Content-Type")) all.set("Content-Type", "application/json");
    if (bearer) all.set("Authorization", `Bearer ${bearer}`);
    try {
      return await fetch(url, { method, body, headers: all, signal: AbortSignal.timeout(30_000) });
    } catch (error) {
      const { message, cause } = error as Error;
      throw new Error(`${method} ${url} got no answer: ${(cause as Error | undefined)?.message || message}`);
    }
  }

  get status(): number {
    return this.last.status;
  }

  /** Whether the answer has this field, and its value. Paths look like `items[0].sku`. */
  field(path: string): { exists: boolean; value: unknown } {
    if (this.last.json === undefined) this.fail("the answer is not JSON");
    let value: unknown = this.last.json;
    for (const [part, index] of path.matchAll(/\[(\d+)\]|[^.[\]]+/g)) {
      const key = index ?? part;
      if (typeof value !== "object" || value === null || !Object.hasOwn(value, key)) {
        return { exists: false, value: undefined };
      }
      value = (value as Record<string, unknown>)[key];
    }
    return { exists: true, value };
  }

  /** The value of a field that must exist. */
  value(path: string): unknown {
    const { exists, value } = this.field(path);
    if (!exists) this.fail(`${path}: there is no such field`);
    return value;
  }

  fail(message: string): never {
    const { status, statusText, text } = this.last;
    const shown = text.length > 2000 ? `${text.slice(0, 2000)}…` : text;
    throw new Error(redact(`${message}\n\nThe answer was ${status} ${statusText}\n${shown}`));
  }

  private get last(): Answer {
    if (!this.answer) throw new Error("Send a request first");
    return this.answer;
  }

  /** Fills in saved values: "/orders/{orderId}". */
  fill(text: string, encode: (value: string) => string = (value) => value): string {
    return text.replace(/\{([A-Za-z_]\w*)\}/g, (_, name) => encode(String(this.get(name))));
  }

  /** In JSON, {number} keeps the type of the saved value, and "{number}" is always a text. */
  fillJson(text: string): string {
    const filled = text.replace(/"(?:[^"\\]|\\.)*"|\{([A-Za-z_]\w*)\}/g, (part, name) =>
      name ? JSON.stringify(this.get(name)) : this.fill(part, (value) => JSON.stringify(value).slice(1, -1)),
    );
    try {
      JSON.parse(filled);
    } catch (error) {
      throw new Error(`The body in the step is not valid JSON: ${(error as Error).message}\n${filled}`);
    }
    return filled;
  }

  private get(name: string): unknown {
    if (this.saved.has(name)) return this.saved.get(name);
    const known = [...this.saved.keys()].join(", ") || "none";
    throw new Error(`There is no saved value named ${name}. Saved so far: ${known}`);
  }

  /** All requests and answers, for the report of a failed test. */
  history(): string {
    return redact(this.log.join("\n\n"));
  }
}
