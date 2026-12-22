import {
  ActionIcon,
  Button,
  Group,
  Loader,
  PasswordInput,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { IconRefresh } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Secret } from "../api/client";
import { DeleteButton } from "../components/DeleteButton";
import { ErrorMessage } from "../components/ErrorMessage";
import { FormDialog, text } from "../components/FormDialog";
import { secretsQuery } from "../queries";

export function Secrets() {
  const secrets = useQuery(secretsQuery);
  const [editing, setEditing] = useState<Secret | "new" | null>(null);

  if (secrets.error) return <ErrorMessage error={secrets.error} onRetry={() => void secrets.refetch()} />;
  if (!secrets.data) return <Loader aria-label="Loading" />;
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Secrets</Title>
        <Button onClick={() => setEditing("new")}>New secret</Button>
      </Group>
      <Text c="dimmed">
        Passwords and tokens, saved encrypted. A value can be replaced, but nobody can read it here again.
      </Text>
      {secrets.data.length === 0 ? (
        <Text>There are no secrets yet.</Text>
      ) : (
        <Table.ScrollContainer minWidth={560}>
          <Table>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Name</Table.Th>
                <Table.Th>Used by</Table.Th>
                <Table.Th>Last changed</Table.Th>
                <Table.Th aria-label="Actions" />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {secrets.data.map((secret) => (
                <Table.Tr key={secret.name}>
                  <Table.Td>
                    {secret.name}
                    {secret.description && (
                      <Text size="sm" c="dimmed">
                        {secret.description}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>{secret.used_by.join(", ") || "–"}</Table.Td>
                  <Table.Td>{new Date(secret.updated_at).toLocaleString()}</Table.Td>
                  <Table.Td>
                    <Group gap={4} justify="flex-end" wrap="nowrap">
                      <ActionIcon
                        variant="subtle"
                        aria-label={`Replace ${secret.name}`}
                        onClick={() => setEditing(secret)}
                      >
                        <IconRefresh size={18} aria-hidden />
                      </ActionIcon>
                      <DeleteButton
                        name={secret.name}
                        changes={secretsQuery.queryKey}
                        request={() =>
                          api.DELETE("/api/secrets/{name}", { params: { path: { name: secret.name } } })
                        }
                      />
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {editing && (
        <SecretDialog
          secret={editing === "new" ? undefined : editing}
          names={secrets.data.map((s) => s.name)}
          onClose={() => setEditing(null)}
        />
      )}
    </Stack>
  );
}

type Props = { secret?: Secret; names: string[]; onClose: () => void };

function SecretDialog({ secret, names, onClose }: Props) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: async (fields: FormData) => {
      const name = secret?.name ?? text(fields, "name") ?? "";
      if (!secret && names.includes(name))
        throw new Error(`${name} already exists. Use the button next to it to replace its value.`);
      // The value is sent exactly as typed: spaces can be part of a password.
      const body = {
        value: fields.get("value") as string,
        description: text(fields, "description") ?? (secret ? "" : null),
      };
      await api.PUT("/api/secrets/{name}", { params: { path: { name } }, body });
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: secretsQuery.queryKey });
      onClose();
    },
  });
  return (
    <FormDialog
      title={secret ? `Replace ${secret.name}` : "New secret"}
      onSubmit={save.mutate}
      onClose={onClose}
      pending={save.isPending}
      error={save.error}
    >
      {!secret && (
        <TextInput
          name="name"
          label="Name"
          description="Such as ORDERS_QA_SECRET. It cannot be changed later."
          pattern="[A-Za-z0-9_.\-]+"
          title='Only letters, digits, "_", "." and "-"'
          required
          data-autofocus
        />
      )}
      <PasswordInput name="value" label="Value" autoComplete="new-password" required />
      <TextInput name="description" label="Description" defaultValue={secret?.description ?? ""} />
    </FormDialog>
  );
}
