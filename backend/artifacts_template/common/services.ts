/** The services of the product, in the environment that was chosen for this run. */
import { existsSync, readFileSync } from "node:fs";

export type Service = {
  name: string;
  kind: "api" | "web";
  base_url: string | null;
  auth_type: "none" | "client_credentials" | "static_bearer" | "ui_login";
  problem?: string | null;
};

export const PRODUCT = process.env.PRODUCT || "example";
const FILE = process.env.CFT_SERVICES || `products/${PRODUCT}/services.json`;

export function allServices(): Service[] {
  if (!existsSync(FILE)) throw new Error(`${FILE} is missing. The README says what goes in there.`);
  const entries: Record<string, Omit<Service, "name">> = JSON.parse(readFileSync(FILE, "utf8"));
  return Object.entries(entries).map(([name, service]) => ({ ...service, name }));
}

/** A service that can be used, with its address. */
export function service(name: string): Service & { base_url: string } {
  const all = allServices();
  const found = all.find((s) => s.name === name);
  if (!found) {
    throw new Error(`There is no service named ${name}. There are: ${all.map((s) => s.name).join(", ")}`);
  }
  if (found.problem || !found.base_url) throw new Error(found.problem || `${name} has no address`);
  return { ...found, base_url: found.base_url };
}

/** For steps that do not name a service. */
export function onlyService(kind: Service["kind"]): Service & { base_url: string } {
  const names = allServices()
    .filter((s) => s.kind === kind)
    .map((s) => s.name);
  if (names.length === 1) return service(names[0]);
  const reason = names.length ? `the product has several: ${names.join(", ")}` : "the product has none";
  throw new Error(`Name the ${kind} service in the step, because ${reason}`);
}

/** Addresses are joined as text, so "/orders" stays below a base address such as https://host/api. */
export function join(service: { base_url: string }, path: string): string {
  if (!path.startsWith("/")) throw new Error(`The path "${path}" must start with "/"`);
  return service.base_url + path;
}
