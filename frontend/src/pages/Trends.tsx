import { Anchor, Group, Loader, NativeSelect, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import type { TrendScenario } from "../api/client";
import { ErrorMessage } from "../components/ErrorMessage";
import { PassRateChart } from "../components/PassRateChart";
import { environmentsQuery, productsQuery, trendsQuery } from "../queries";
import { duration } from "../runs";

const PERIODS = [7, 30, 90];

/** How the tests have been doing: is it getting better, and which scenarios need care? */
export function Trends() {
  const [search, setSearch] = useSearchParams();
  const products = useQuery(productsQuery);
  const environments = useQuery(environmentsQuery);
  const days = PERIODS.find((n) => String(n) === search.get("days")) ?? 30;
  const product = search.get("product") ?? "";
  const environment = search.get("environment") ?? "";
  const trends = useQuery(
    trendsQuery({ product_id: product || undefined, environment_id: environment || undefined, days }),
  );
  const choose = (name: string, value: string) =>
    setSearch(
      (before) => {
        const next = new URLSearchParams(before);
        if (value) next.set(name, value);
        else next.delete(name);
        return next;
      },
      { replace: true },
    );
  const options = (what: string, rows?: { id: string; name: string }[]) => [
    { value: "", label: `All ${what}` },
    ...(rows ?? []).map(({ id, name }) => ({ value: id, label: name })),
  ];
  const problem = trends.error ?? products.error ?? environments.error;
  return (
    <Stack>
      <Title order={2}>Trends</Title>
      <Group>
        <NativeSelect
          label="Period"
          data={PERIODS.map((n) => ({ value: String(n), label: `Last ${n} days` }))}
          value={String(days)}
          onChange={(event) => choose("days", event.currentTarget.value)}
        />
        <NativeSelect
          label="Product"
          data={options("products", products.data)}
          value={product}
          onChange={(event) => choose("product", event.currentTarget.value)}
        />
        <NativeSelect
          label="Environment"
          data={options("environments", environments.data)}
          value={environment}
          onChange={(event) => choose("environment", event.currentTarget.value)}
        />
      </Group>
      {problem && (
        <ErrorMessage
          error={problem}
          onRetry={() => void Promise.all([trends, products, environments].map((q) => q.refetch()))}
        />
      )}
      {trends.isPending && <Loader aria-label="Loading trends" />}
      {trends.data?.days.length === 0 && <Text>No tests have run in this time.</Text>}
      {!!trends.data?.days.length && (
        <Stack gap="xl" style={{ opacity: trends.isPlaceholderData ? 0.5 : 1 }}>
          <section>
            <Title order={3}>Pass rate</Title>
            <Text size="sm" c="dimmed" mb="sm">
              Scenarios that passed, of all that were carried out on a day (UTC).
            </Text>
            <PassRateChart days={trends.data.days} length={days} />
          </section>
          <Scenarios
            title="Flaky scenarios"
            about="They passed only when they were repeated. That hides real problems."
            column="Flaky"
            rows={trends.data.flaky}
            value={(row) => `${row.flaky} of ${row.runs} runs`}
            none="No scenario was flaky."
          />
          <Scenarios
            title="Slowest scenarios"
            about="On average, over all runs."
            column="Time"
            rows={trends.data.slowest}
            value={(row) => duration(row.average_ms)}
            none=""
          />
        </Stack>
      )}
    </Stack>
  );
}

type Props = {
  title: string;
  about: string;
  column: string;
  rows: TrendScenario[];
  value: (row: TrendScenario) => ReactNode;
  none: string;
};

function Scenarios({ title, about, column, rows, value, none }: Props) {
  return (
    <section>
      <Title order={3}>{title}</Title>
      <Text size="sm" c="dimmed">
        {rows.length ? about : none}
      </Text>
      {rows.length > 0 && (
        <Table.ScrollContainer minWidth={600}>
          <Table aria-label={title}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Scenario</Table.Th>
                <Table.Th>Product</Table.Th>
                <Table.Th>{column}</Table.Th>
                <Table.Th>Last run</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((row) => (
                <Table.Tr key={`${row.project} ${row.feature_path} ${row.scenario_name}`}>
                  <Table.Td>
                    {row.scenario_name}
                    <Text size="xs" c="dimmed">
                      {row.project} · {row.feature_path.replace(`products/${row.product.slug}/`, "")}
                    </Text>
                  </Table.Td>
                  <Table.Td>{row.product.name}</Table.Td>
                  <Table.Td>{value(row)}</Table.Td>
                  <Table.Td>
                    <Anchor component={Link} to={`/runs/${row.last_run_id}`}>
                      #{row.last_run_id}
                    </Anchor>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </section>
  );
}
