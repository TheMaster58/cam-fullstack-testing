import { Button, Loader, Stack, Table, Text, Title } from "@mantine/core";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ErrorMessage } from "../components/ErrorMessage";
import { auditQuery } from "../queries";
import { time } from "../runs";

export function AuditLog() {
  const log = useInfiniteQuery(auditQuery);
  if (log.error) return <ErrorMessage error={log.error} onRetry={() => void log.refetch()} />;
  if (!log.data) return <Loader aria-label="Loading" />;
  const entries = log.data.pages.flat();
  return (
    <Stack align="flex-start">
      <Title order={2}>Audit log</Title>
      <Text c="dimmed">
        Who changed the configuration, secrets and roles. Values of secrets are never here.
      </Text>
      {entries.length === 0 && <Text>Nothing has been changed yet.</Text>}
      {entries.length > 0 && (
        <Table.ScrollContainer minWidth={700} w="100%">
          <Table>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>When</Table.Th>
                <Table.Th>Who</Table.Th>
                <Table.Th>Change</Table.Th>
                <Table.Th>What</Table.Th>
                <Table.Th>Details</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {entries.map((entry) => (
                <Table.Tr key={entry.id}>
                  <Table.Td>{time(entry.created_at)}</Table.Td>
                  <Table.Td>{entry.user}</Table.Td>
                  <Table.Td>{entry.action}</Table.Td>
                  <Table.Td>
                    {entry.kind} <strong>{entry.name}</strong>
                  </Table.Td>
                  <Table.Td>{entry.details}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {log.hasNextPage && (
        <Button variant="default" loading={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>
          Show older changes
        </Button>
      )}
    </Stack>
  );
}
