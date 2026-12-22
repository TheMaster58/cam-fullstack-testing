import { Alert, Anchor, Badge, Group, Loader, Stack, Table, Text, Title } from "@mantine/core";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import type { DashboardCell, Role } from "../api/client";
import { includesRole, useMe } from "../auth";
import { ErrorMessage } from "../components/ErrorMessage";
import { RunTable } from "../components/RunList";
import {
  dashboardQuery,
  environmentsQuery,
  productsQuery,
  healthQuery,
  reviewsQuery,
  runsQuery,
} from "../queries";

const CAN: Record<Role, string> = {
  viewer: "You can look at everything. Ask an admin if you want to write or run tests.",
  qa: "You can write, review and run tests.",
  admin: "You can write, review and run tests, and configure everything.",
};

/** How every product is doing in every environment. */
export function Home() {
  const { data: me } = useMe();
  const cells = useQuery(dashboardQuery);
  const products = useQuery(productsQuery);
  const environments = useQuery(environmentsQuery);
  const queries = [cells, products, environments];
  const error = queries.find((q) => q.error)?.error;
  if (error)
    return <ErrorMessage error={error} onRetry={() => void Promise.all(queries.map((q) => q.refetch()))} />;
  if (!me || !cells.data || !products.data || !environments.data) return <Loader aria-label="Loading" />;
  if (cells.data.length === 0)
    return (
      <Stack>
        <Title order={2}>Welcome</Title>
        <Text>{CAN[me.role]}</Text>
        <GitLabProblem />
        <Reviews />
        <Text>
          No tests have run yet. Open one of the{" "}
          <Anchor component={Link} to="/products">
            products
          </Anchor>{" "}
          and run one of its suites.
        </Text>
      </Stack>
    );
  return (
    <Stack>
      <Title order={2}>Dashboard</Title>
      <GitLabProblem />
      <Reviews />
      <Text c="dimmed">Scenarios that passed in the newest run of each suite.</Text>
      <Table.ScrollContainer minWidth={200 + environments.data.length * 180}>
        <Table withColumnBorders>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Product</Table.Th>
              {environments.data.map((environment) => (
                <Table.Th key={environment.id}>
                  <Badge color={environment.color} variant="light" tt="none">
                    {environment.name}
                  </Badge>
                </Table.Th>
              ))}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {products.data.map((product) => (
              <Table.Tr key={product.id}>
                <Table.Td>
                  <Anchor component={Link} to={`/products/${product.id}/runs`}>
                    {product.name}
                  </Anchor>
                </Table.Td>
                {environments.data.map((environment) => (
                  <Table.Td key={environment.id}>
                    <PassRate
                      cell={cells.data.find(
                        (c) => c.product_id === product.id && c.environment_id === environment.id,
                      )}
                    />
                  </Table.Td>
                ))}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <LatestProblems />
    </Stack>
  );
}

function PassRate({ cell }: { cell?: DashboardCell }) {
  if (!cell)
    return (
      <Text size="sm" c="dimmed">
        No runs
      </Text>
    );
  const total = cell.passed + cell.failed;
  const good = cell.failed === 0 && cell.errors === 0;
  return (
    <Stack gap={0}>
      {total > 0 && (
        <Group gap="xs">
          <Text fw={600} c={good ? "green" : "red"}>
            {Math.floor((100 * cell.passed) / total)} %
          </Text>
          <Text size="sm">
            {cell.passed} of {total} passed
          </Text>
        </Group>
      )}
      {cell.errors > 0 && (
        <Text size="sm" c="orange">
          {cell.errors === 1 ? "1 suite" : `${cell.errors} suites`} could not run
        </Text>
      )}
    </Stack>
  );
}

function LatestProblems() {
  const runs = useInfiniteQuery(runsQuery({ status: ["failed", "error"] }));
  if (runs.error) return <ErrorMessage error={runs.error} onRetry={() => void runs.refetch()} />;
  const latest = runs.data?.pages[0]?.slice(0, 5) ?? [];
  if (latest.length === 0) return null;
  return (
    <Stack gap="xs">
      <Title order={3}>Latest failures</Title>
      <RunTable runs={latest} />
    </Stack>
  );
}

/** What waits for a decision: first what you have started yourself. */
function Reviews() {
  const reviews = useQuery(reviewsQuery);
  if (reviews.error) return <ErrorMessage error={reviews.error} onRetry={() => void reviews.refetch()} />;
  if (!reviews.data?.length) return null;
  return (
    <Stack gap="xs">
      <Title order={3}>My reviews</Title>
      <Table.ScrollContainer minWidth={640}>
        <Table>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Run</Table.Th>
              <Table.Th>Step</Table.Th>
              <Table.Th>Product</Table.Th>
              <Table.Th>Suite</Table.Th>
              <Table.Th>Started by</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {reviews.data.map(({ run, step, mine }) => (
              <Table.Tr key={run.id}>
                <Table.Td>
                  <Anchor component={Link} to={`/runs/${run.id}?step=${step.position}`}>
                    Run #{run.id}
                  </Anchor>
                </Table.Td>
                <Table.Td>{step.agent_name}</Table.Td>
                <Table.Td>{run.product?.name}</Table.Td>
                <Table.Td>{run.suite?.name}</Table.Td>
                <Table.Td>
                  {mine ? (
                    <Badge variant="light" tt="none">
                      Yours
                    </Badge>
                  ) : (
                    run.triggered_by
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Stack>
  );
}

/** For admins, who can do something about it. */
function GitLabProblem() {
  const { data: me } = useMe();
  const isAdmin = !!me && includesRole(me, "admin");
  const { data: health } = useQuery({ ...healthQuery, enabled: isAdmin });
  if (!health?.gitlab_problem) return null;
  return (
    <Alert color={health.gitlab === "error" ? "red" : "orange"} title="GitLab needs your attention">
      {health.gitlab_problem}
    </Alert>
  );
}
