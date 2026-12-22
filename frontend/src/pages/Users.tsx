import { Avatar, Group, Loader, NativeSelect, Stack, Table, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, call, type Role, type User } from "../api/client";
import { ErrorMessage } from "../components/ErrorMessage";

export function Users() {
  const client = useQueryClient();
  const users = useQuery({ queryKey: ["users"], queryFn: () => call(api.GET("/api/users")) });
  const setRole = useMutation({
    mutationFn: ({ user, role }: { user: User; role: Role }) =>
      api.PUT("/api/users/{user_id}/role", { params: { path: { user_id: user.id } }, body: { role } }),
    onSuccess: () =>
      Promise.all([["users"], ["me"]].map((queryKey) => client.invalidateQueries({ queryKey }))),
  });

  if (users.error) return <ErrorMessage error={users.error} onRetry={() => void users.refetch()} />;
  if (!users.data) return <Loader aria-label="Loading" />;
  return (
    <Stack>
      <Title order={2}>Users</Title>
      <Text c="dimmed">Everyone who has signed in. New users start as viewer.</Text>
      {setRole.error && <ErrorMessage error={setRole.error} />}
      <Table>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>User</Table.Th>
            <Table.Th>Role</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {users.data.map((user) => (
            <Table.Tr key={user.id}>
              <Table.Td>
                <Group gap="sm">
                  <Avatar src={user.avatar_url} size={28} alt="" />
                  {user.name ? `${user.name} (${user.login})` : user.login}
                </Group>
              </Table.Td>
              <Table.Td>
                <NativeSelect
                  aria-label={`Role of ${user.login}`}
                  data={["viewer", "qa", "admin"]}
                  value={user.role}
                  disabled={setRole.isPending}
                  onChange={(event) => setRole.mutate({ user, role: event.currentTarget.value as Role })}
                />
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Stack>
  );
}
