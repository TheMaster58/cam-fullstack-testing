import {
  ActionIcon,
  Badge,
  Button,
  Checkbox,
  Group,
  Loader,
  NativeSelect,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconPencil } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Environment } from "../api/client";
import { includesRole, useMe } from "../auth";
import { DeleteButton } from "../components/DeleteButton";
import { ErrorMessage } from "../components/ErrorMessage";
import { FormDialog, text } from "../components/FormDialog";
import { SlugInput } from "../components/SlugInput";
import { environmentsQuery } from "../queries";

const COLORS: Environment["color"][] = ["gray", "blue", "teal", "green", "yellow", "orange", "red", "grape"];

export function Environments() {
  const { data: me } = useMe();
  const canEdit = !!me && includesRole(me, "admin");
  const client = useQueryClient();
  const environments = useQuery(environmentsQuery);
  const [editing, setEditing] = useState<Environment | "new" | null>(null);
  const reorder = useMutation({
    mutationFn: (ids: string[]) => api.PUT("/api/environments/order", { body: { ids } }),
    onSettled: () => client.invalidateQueries({ queryKey: environmentsQuery.queryKey }),
  });

  if (environments.error)
    return <ErrorMessage error={environments.error} onRetry={() => void environments.refetch()} />;
  if (!environments.data) return <Loader aria-label="Loading" />;
  const list = environments.data;
  const swap = (from: number, to: number) => {
    const ids = list.map((e) => e.id);
    ids.splice(to, 0, ...ids.splice(from, 1));
    reorder.mutate(ids);
  };
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Environments</Title>
        {canEdit && <Button onClick={() => setEditing("new")}>New environment</Button>}
      </Group>
      <Text c="dimmed">Where tests run. They are listed in this order everywhere.</Text>
      {reorder.error && <ErrorMessage error={reorder.error} />}
      {list.length === 0 ? (
        <Text>There are no environments yet.</Text>
      ) : (
        <Table.ScrollContainer minWidth={480}>
          <Table>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Name</Table.Th>
                <Table.Th>Short name</Table.Th>
                {canEdit && <Table.Th aria-label="Actions" />}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {list.map((environment, index) => (
                <Table.Tr key={environment.id}>
                  <Table.Td>
                    <Group gap="xs">
                      <Badge color={environment.color} variant="light" tt="none">
                        {environment.name}
                      </Badge>
                      {environment.is_production && (
                        <Text size="sm" c="red">
                          production
                        </Text>
                      )}
                    </Group>
                  </Table.Td>
                  <Table.Td>{environment.slug}</Table.Td>
                  {canEdit && (
                    <Table.Td>
                      <Group gap={4} justify="flex-end" wrap="nowrap">
                        <ActionIcon
                          variant="subtle"
                          aria-label={`Move ${environment.slug} up`}
                          disabled={index === 0 || reorder.isPending}
                          onClick={() => swap(index, index - 1)}
                        >
                          <IconArrowUp size={18} aria-hidden />
                        </ActionIcon>
                        <ActionIcon
                          variant="subtle"
                          aria-label={`Move ${environment.slug} down`}
                          disabled={index === list.length - 1 || reorder.isPending}
                          onClick={() => swap(index, index + 1)}
                        >
                          <IconArrowDown size={18} aria-hidden />
                        </ActionIcon>
                        <ActionIcon
                          variant="subtle"
                          aria-label={`Edit ${environment.slug}`}
                          onClick={() => setEditing(environment)}
                        >
                          <IconPencil size={18} aria-hidden />
                        </ActionIcon>
                        <DeleteButton
                          name={environment.slug}
                          changes={environmentsQuery.queryKey}
                          request={() =>
                            api.DELETE("/api/environments/{environment_id}", {
                              params: { path: { environment_id: environment.id } },
                            })
                          }
                        />
                      </Group>
                    </Table.Td>
                  )}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {editing && (
        <EnvironmentDialog
          environment={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
    </Stack>
  );
}

function EnvironmentDialog({ environment, onClose }: { environment?: Environment; onClose: () => void }) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: async (fields: FormData) => {
      const body = {
        name: text(fields, "name") ?? "",
        color: fields.get("color") as Environment["color"],
        is_production: fields.has("is_production"),
      };
      if (environment) {
        const path = { environment_id: environment.id };
        await api.PUT("/api/environments/{environment_id}", { params: { path }, body });
      } else {
        await api.POST("/api/environments", { body: { ...body, slug: text(fields, "slug") ?? "" } });
      }
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: environmentsQuery.queryKey });
      onClose();
    },
  });
  return (
    <FormDialog
      title={environment ? `Environment ${environment.slug}` : "New environment"}
      onSubmit={save.mutate}
      onClose={onClose}
      pending={save.isPending}
      error={save.error}
    >
      {!environment && <SlugInput example="qa" />}
      <TextInput name="name" label="Name" defaultValue={environment?.name} required maxLength={200} />
      <NativeSelect name="color" label="Color" data={COLORS} defaultValue={environment?.color} />
      <Checkbox
        name="is_production"
        label="Production"
        description="Real users work here."
        defaultChecked={environment?.is_production}
      />
    </FormDialog>
  );
}
