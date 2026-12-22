import { QueryCache, MutationCache, QueryClient, useQuery } from "@tanstack/react-query";
import { api, ApiError, call, type Role, type User } from "./api/client";

const ME = ["me"];
const ROLES: Role[] = ["viewer", "qa", "admin"];

export const includesRole = (user: User, role: Role) => ROLES.indexOf(user.role) >= ROLES.indexOf(role);

/** The signed-in user, or null. */
export function useMe() {
  return useQuery({
    queryKey: ME,
    queryFn: async (): Promise<User | null> => {
      try {
        return await call(api.GET("/api/me"));
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
  });
}

/** Forgets everything that was loaded. The layout then shows the login page. */
export function forgetUser(client: QueryClient) {
  client.setQueryData(ME, null);
  client.removeQueries({ predicate: (query) => query.queryKey[0] !== ME[0] });
}

export function createQueryClient(): QueryClient {
  const onError = (error: Error) => {
    if (error instanceof ApiError && error.status === 401) forgetUser(client); // the session ended
  };
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: { queries: { retry: false, staleTime: 10_000 } },
  });
  return client;
}

/** The path to continue at after a login. Browsers read "//x" and "/\x" as another site. */
export function localPath(path: string | null): string {
  return path?.startsWith("/") && !path.startsWith("//") && !path.includes("\\") ? path : "/";
}
