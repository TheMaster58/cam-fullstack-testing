import { Anchor, Button, Card, Group, Loader, Stack, Text, Textarea, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, call } from "../api/client";
import { includesRole, useMe } from "../auth";
import { ErrorMessage } from "../components/ErrorMessage";
import { FormDialog, text } from "../components/FormDialog";
import { SlugInput } from "../components/SlugInput";
import { productsQuery } from "../queries";

export function Products() {
  const { data: me } = useMe();
  const canEdit = !!me && includesRole(me, "admin");
  const products = useQuery(productsQuery);
  const [creating, setCreating] = useState(false);

  if (products.error) return <ErrorMessage error={products.error} onRetry={() => void products.refetch()} />;
  if (!products.data) return <Loader aria-label="Loading" />;
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Products</Title>
        {canEdit && <Button onClick={() => setCreating(true)}>New product</Button>}
      </Group>
      {products.data.length === 0 && <Text>There are no products yet.</Text>}
      {products.data.map((product) => (
        <Card key={product.id} withBorder>
          <Anchor component={Link} to={`/products/${product.id}`} fw={600}>
            {product.name}
          </Anchor>
          {product.description && <Text c="dimmed">{product.description}</Text>}
        </Card>
      ))}
      {creating && <NewProduct onClose={() => setCreating(false)} />}
    </Stack>
  );
}

function NewProduct({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const create = useMutation({
    mutationFn: (fields: FormData) =>
      call(
        api.POST("/api/products", {
          body: {
            slug: text(fields, "slug") ?? "",
            name: text(fields, "name") ?? "",
            description: text(fields, "description") ?? "",
          },
        }),
      ),
    onSuccess: async (product) => {
      void client.invalidateQueries({ queryKey: productsQuery.queryKey });
      await navigate(`/products/${product.id}`);
    },
  });
  return (
    <FormDialog
      title="New product"
      onSubmit={create.mutate}
      onClose={onClose}
      pending={create.isPending}
      error={create.error}
    >
      <SlugInput example="orders" />
      <TextInput name="name" label="Name" required maxLength={200} />
      <Textarea name="description" label="Description" autosize minRows={2} />
    </FormDialog>
  );
}
