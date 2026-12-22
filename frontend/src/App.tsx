import "@mantine/core/styles.css";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { type createBrowserRouter, type RouteObject, RouterProvider } from "react-router";
import { createQueryClient } from "./auth";
import { Layout } from "./components/Layout";
import { RequireRole } from "./components/RequireRole";
import { Environments } from "./pages/Environments";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { NotFound } from "./pages/NotFound";
import { Product } from "./pages/Product";
import { Products } from "./pages/Products";
import { Run } from "./pages/Run";
import { Runs } from "./pages/Runs";
import { Secrets } from "./pages/Secrets";
import { Users } from "./pages/Users";

export const routes: RouteObject[] = [
  { path: "/login", element: <Login /> },
  {
    element: <Layout />,
    children: [
      { path: "/", element: <Home /> },
      { path: "/products", element: <Products /> },
      { path: "/products/:id/:tab?", element: <Product /> },
      { path: "/runs", element: <Runs /> },
      { path: "/runs/:id", element: <Run /> },
      { path: "/environments", element: <Environments /> },
      {
        path: "/secrets",
        element: (
          <RequireRole role="admin">
            <Secrets />
          </RequireRole>
        ),
      },
      {
        path: "/users",
        element: (
          <RequireRole role="admin">
            <Users />
          </RequireRole>
        ),
      },
      { path: "*", element: <NotFound /> },
    ],
  },
];

export function App({ router }: { router: ReturnType<typeof createBrowserRouter> }) {
  const [client] = useState(createQueryClient);
  return (
    <MantineProvider defaultColorScheme="auto">
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </MantineProvider>
  );
}
