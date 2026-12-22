import { Stack, Title } from "@mantine/core";
import { RunList } from "../components/RunList";

export function Runs() {
  return (
    <Stack>
      <Title order={2}>Runs</Title>
      <RunList />
    </Stack>
  );
}
