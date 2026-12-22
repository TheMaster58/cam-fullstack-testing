import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";
import { api, call, type RunStatus } from "./api/client";
import { isActive } from "./runs";

export const environmentsQuery = queryOptions({
  queryKey: ["environments"],
  queryFn: () => call(api.GET("/api/environments")),
});

export const productsQuery = queryOptions({
  queryKey: ["products"],
  queryFn: () => call(api.GET("/api/products")),
});

export const productQuery = (id: string) =>
  queryOptions({
    queryKey: ["products", id],
    queryFn: () => call(api.GET("/api/products/{product_id}", { params: { path: { product_id: id } } })),
  });

export const servicesQuery = (productId: string) =>
  queryOptions({
    queryKey: ["products", productId, "services"],
    queryFn: () =>
      call(api.GET("/api/products/{product_id}/services", { params: { path: { product_id: productId } } })),
  });

/** Admins only. */
export const secretsQuery = queryOptions({
  queryKey: ["secrets"],
  queryFn: () => call(api.GET("/api/secrets")),
});

export const suitesQuery = (productId: string) =>
  queryOptions({
    queryKey: ["suites", productId],
    queryFn: () => call(api.GET("/api/suites", { params: { query: { product_id: productId } } })),
  });

export const dashboardQuery = queryOptions({
  queryKey: ["runs", "dashboard"],
  queryFn: () => call(api.GET("/api/dashboard")),
});

export type RunFilter = { product_id?: string; status?: RunStatus[] };
const PAGE = 50;

export const runsQuery = (filter: RunFilter) =>
  infiniteQueryOptions({
    queryKey: ["runs", "list", filter],
    queryFn: ({ pageParam }) =>
      call(api.GET("/api/runs", { params: { query: { ...filter, before: pageParam, limit: PAGE } } })),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (page) => (page.length === PAGE ? page.at(-1)?.id : undefined),
    refetchInterval: ({ state }) => (state.data?.pages.flat().some(isActive) ? 5000 : false),
  });

/** Asked regularly while it is active, in case the live events do not arrive. */
export const runQuery = (id: number) =>
  queryOptions({
    queryKey: ["runs", id],
    queryFn: () => call(api.GET("/api/runs/{run_id}", { params: { path: { run_id: id } } })),
    refetchInterval: ({ state }) => (state.data && isActive(state.data) ? 5000 : false),
  });

export const resultsQuery = (runId: number) =>
  queryOptions({
    queryKey: ["runs", runId, "results"],
    queryFn: () => call(api.GET("/api/runs/{run_id}/results", { params: { path: { run_id: runId } } })),
  });

export const historyQuery = (runId: number, resultId: string) =>
  queryOptions({
    queryKey: ["runs", runId, "results", resultId, "history"],
    queryFn: () =>
      call(
        api.GET("/api/runs/{run_id}/results/{result_id}/history", {
          params: { path: { run_id: runId, result_id: resultId } },
        }),
      ),
  });

export const treeQuery = (productId: string) =>
  queryOptions({
    queryKey: ["products", productId, "tree"],
    queryFn: () =>
      call(api.GET("/api/products/{product_id}/tree", { params: { path: { product_id: productId } } })),
  });

export const fileQuery = (productId: string, path: string) =>
  queryOptions({
    queryKey: ["products", productId, "file", path],
    queryFn: () =>
      call(
        api.GET("/api/products/{product_id}/file", {
          params: { path: { product_id: productId }, query: { path } },
        }),
      ),
  });
