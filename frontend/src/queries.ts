import { queryOptions } from "@tanstack/react-query";
import { api, call } from "./api/client";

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
