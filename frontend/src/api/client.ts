import createClient, { type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type User = components["schemas"]["UserOut"];
export type UserRow = components["schemas"]["UserRowOut"];
export type Role = components["schemas"]["Role"];
export type Environment = components["schemas"]["EnvironmentOut"];
export type Service = components["schemas"]["ServiceOut"];
export type ServiceSettings = components["schemas"]["SettingsIn"];
export type Suite = components["schemas"]["SuiteOut"];
export type Run = components["schemas"]["RunOut"];
export type RunStatus = components["schemas"]["RunStatus"];
export type Result = components["schemas"]["ResultOut"];
export type ResultStatus = components["schemas"]["ResultStatus"];
export type Step = components["schemas"]["StepOut"];
export type StepDetails = components["schemas"]["StepDetailsOut"];
export type StepStatus = components["schemas"]["StepStatus"];
export type FileDiff = components["schemas"]["FileDiffOut"];
export type ReviewComment = components["schemas"]["CommentOut"];
export type Notification = components["schemas"]["NotificationOut"];
export type TrendDay = components["schemas"]["DayOut"];
export type TrendScenario = components["schemas"]["ScenarioOut"];
export type DashboardCell = components["schemas"]["CellOut"];
export type Secret = components["schemas"]["SecretOut"];

/** Why the server refused. `code` is for programs, `message` for people. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

/** Every failed request throws an ApiError, so callers only handle results. */
const throwErrors: Middleware = {
  async onResponse({ response }) {
    if (response.ok) return;
    const body: unknown = await response.json().catch(() => null);
    const { code, message } = (body as { error?: { code?: string; message?: string } } | null)?.error ?? {};
    throw new ApiError(
      response.status,
      code ?? "unexpected",
      message ?? `The server did not answer as expected (${response.status}).`,
    );
  },
  onError() {
    return new ApiError(0, "unreachable", "The server cannot be reached.");
  },
};

const client = createClient<paths>({
  baseUrl: window.location.origin,
  fetch: (request) => globalThis.fetch(request),
});
client.use(throwErrors);

/** The result of a request, e.g. `await call(api.GET("/api/me"))`. */
export async function call<T>(request: Promise<{ data?: T }>): Promise<T> {
  return (await request).data as T;
}

export const api = client;
