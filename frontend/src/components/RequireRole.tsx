import { Alert } from "@mantine/core";
import type { ReactNode } from "react";
import type { Role } from "../api/client";
import { includesRole, useMe } from "../auth";

/** Explains instead of showing a broken page. The backend is what actually protects the data. */
export function RequireRole({ role, children }: { role: Role; children: ReactNode }) {
  const { data: me } = useMe();
  if (me && includesRole(me, role)) return children;
  return (
    <Alert color="yellow" title={`This page is for ${role === "admin" ? "admins" : `the role ${role}`}`}>
      Ask an admin if you need access.
    </Alert>
  );
}
