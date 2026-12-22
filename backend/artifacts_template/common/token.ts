/** Access tokens for the services. They must never appear in messages or reports. */
import type { Service } from "./services.ts";

const cache = new Map<string, string | null>();
const seen = new Set<string>();

/** A token, or null if the service needs none. */
export async function token(service: Service, { refresh = false } = {}): Promise<string | null> {
  if (service.auth_type === "none" || service.auth_type === "ui_login") return null;
  const known = cache.get(service.name);
  if (known !== undefined && !refresh) return known;
  const found = await fetchToken(service.name, refresh);
  if (found) seen.add(found);
  cache.set(service.name, found);
  return found;
}

/** Without a run key, the token comes from a variable, and asking again would not change it. */
export const canRefresh = () => !!process.env.CFT_RUN_KEY;

async function fetchToken(name: string, refresh: boolean): Promise<string | null> {
  const { CFT_API_URL, CFT_RUN_KEY, CFT_RUN_ID } = process.env;
  if (!CFT_RUN_KEY) {
    const variable = `TOKEN_${name.toUpperCase().replaceAll("-", "_")}`;
    const value = process.env[variable];
    if (!value) throw new Error(`There is no token for ${name}: set the variable ${variable}`);
    return value;
  }
  const url = `${CFT_API_URL}/internal/runs/${CFT_RUN_ID}/services/${name}/token${refresh ? "?refresh=1" : ""}`;
  let reason: string;
  try {
    const response = await fetch(url, {
      headers: { "X-Run-Key": CFT_RUN_KEY },
      signal: AbortSignal.timeout(30_000),
    });
    const body = await response.json();
    if (response.ok) return body.token;
    reason = body.error?.message ?? `status ${response.status}`;
  } catch (error) {
    reason = (error as Error).message;
  }
  throw new Error(`There is no token for ${name}: ${reason}`);
}

/** Services sometimes repeat the token in an answer. */
export function redact(text: string): string {
  for (const value of seen) text = text.replaceAll(value, "***");
  return text;
}
