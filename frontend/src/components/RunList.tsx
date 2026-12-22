import { Anchor, Button, Loader, Stack, Table, Text } from "@mantine/core";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import type { Run } from "../api/client";
import { type RunFilter, runsQuery } from "../queries";
import { summary, time } from "../runs";
import { ErrorMessage } from "./ErrorMessage";
import { StatusBadge } from "./StatusBadge";

/** Runs, the newest first. */
export function RunList({ filter = {} }: { filter?: RunFilter }) {
  const runs = useInfiniteQuery(runsQuery(filter));
  if (runs.error) return <ErrorMessage error={runs.error} onRetry={() => void runs.refetch()} />;
  if (!runs.data) return <Loader aria-label="Loading runs" />;
  const list = runs.data.pages.flat();
  if (list.length === 0) return <Text>There are no runs yet. Start one from a product&apos;s suites.</Text>;
  return (
    <Stack align="flex-start">
      <RunTable runs={list} />
      {runs.hasNextPage && (
        <Button variant="default" loading={runs.isFetchingNextPage} onClick={() => void runs.fetchNextPage()}>
          Show older runs
        </Button>
      )}
    </Stack>
  );
}

export function RunTable({ runs }: { runs: Run[] }) {
  return (
    <Table.ScrollContainer minWidth={760} w="100%">
      <Table>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Run</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th>Product</Table.Th>
            <Table.Th>Suite</Table.Th>
            <Table.Th>Environment</Table.Th>
            <Table.Th>Scenarios</Table.Th>
            <Table.Th>Started</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {runs.map((run) => (
            <Table.Tr key={run.id}>
              <Table.Td>
                <Anchor component={Link} to={`/runs/${run.id}`}>
                  #{run.id}
                </Anchor>
              </Table.Td>
              <Table.Td>
                <StatusBadge status={run.status} />
              </Table.Td>
              <Table.Td>{run.product?.name}</Table.Td>
              <Table.Td>{run.suite?.name}</Table.Td>
              <Table.Td>{run.environment?.name}</Table.Td>
              <Table.Td>{run.kind === "generate" ? "Agents write tests" : summary(run.totals)}</Table.Td>
              <Table.Td>
                {time(run.created_at)}
                {run.triggered_by && ` by ${run.triggered_by}`}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}
