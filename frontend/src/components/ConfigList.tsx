import { Anchor, Button, Group, Loader, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, type UseQueryOptions } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { DeleteButton } from "./DeleteButton";
import { useCanEdit } from "./EditorPage";
import { ErrorMessage } from "./ErrorMessage";

type Row = { id: string; name: string; description: string | null };
type Props<T extends Row, K extends readonly unknown[]> = {
  title: string;
  /** For "New prompt" and "There are no prompts yet". */
  one: string;
  many: string;
  about: string;
  path: string;
  query: UseQueryOptions<T[], Error, T[], K>;
  columns: { label: string; show: (row: T) => ReactNode }[];
  remove: (id: string) => Promise<unknown>;
};

/** The start page of something that admins configure. */
export function ConfigList<T extends Row, K extends readonly unknown[]>(props: Props<T, K>) {
  const { title, one, many, about, path, query, columns, remove } = props;
  const canEdit = useCanEdit();
  const rows = useQuery(query);
  if (rows.error) return <ErrorMessage error={rows.error} onRetry={() => void rows.refetch()} />;
  if (!rows.data) return <Loader aria-label="Loading" />;
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>{title}</Title>
        {canEdit && (
          <Button component={Link} to={`${path}/new`}>
            New {one}
          </Button>
        )}
      </Group>
      <Text c="dimmed">{about}</Text>
      {rows.data.length === 0 ? (
        <Text>There are no {many} yet.</Text>
      ) : (
        <Table.ScrollContainer minWidth={560}>
          <Table>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Name</Table.Th>
                {columns.map(({ label }) => (
                  <Table.Th key={label}>{label}</Table.Th>
                ))}
                {canEdit && <Table.Th aria-label="Actions" />}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.data.map((row) => (
                <Table.Tr key={row.id}>
                  <Table.Td>
                    <Anchor component={Link} to={`${path}/${row.id}`}>
                      {row.name}
                    </Anchor>
                    {row.description && (
                      <Text size="sm" c="dimmed" lineClamp={2}>
                        {row.description}
                      </Text>
                    )}
                  </Table.Td>
                  {columns.map(({ label, show }) => (
                    <Table.Td key={label}>{show(row)}</Table.Td>
                  ))}
                  {canEdit && (
                    <Table.Td>
                      <Group justify="flex-end">
                        <DeleteButton name={row.name} changes={["config"]} request={() => remove(row.id)} />
                      </Group>
                    </Table.Td>
                  )}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </Stack>
  );
}
