import { Stack, Text, Title } from "@mantine/core";
import type { Role } from "../api/client";
import { useMe } from "../auth";

const CAN: Record<Role, string> = {
  viewer: "You can look at everything. Ask an admin if you want to write or run tests.",
  qa: "You can write, review and run tests.",
  admin: "You can write, review and run tests, and configure everything.",
};

export function Home() {
  const { data: me } = useMe();
  if (!me) return null;
  return (
    <Stack>
      <Title order={2}>Welcome</Title>
      <Text>{CAN[me.role]}</Text>
    </Stack>
  );
}
