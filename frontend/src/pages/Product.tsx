import { Anchor, Button, Group, Loader, Stack, Tabs, Text, Textarea, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api } from "../api/client";
import { includesRole, useMe } from "../auth";
import { ErrorMessage } from "../components/ErrorMessage";
import { FormDialog, text } from "../components/FormDialog";
import { RunList } from "../components/RunList";
import { productQuery, productsQuery } from "../queries";
import { ProductServices } from "./ProductServices";
import { ProductSuites } from "./ProductSuites";
import { ProductTests } from "./ProductTests";

export function Product() {
  const { id = "", tab = "services" } = useParams();
  const navigate = useNavigate();
  const { data: me } = useMe();
  const canEdit = !!me && includesRole(me, "admin");
  const product = useQuery(productQuery(id));
  const [dialog, setDialog] = useState<"edit" | "delete" | null>(null);

  if (product.error) return <ErrorMessage error={product.error} onRetry={() => void product.refetch()} />;
  if (!product.data) return <Loader aria-label="Loading" />;
  const close = () => setDialog(null);
  return (
    <Stack>
      <Anchor component={Link} to="/products" size="sm">
        All products
      </Anchor>
      <Group justify="space-between">
        <Title order={2}>{product.data.name}</Title>
        {canEdit && (
          <Group gap="xs">
            <Button variant="default" onClick={() => setDialog("edit")}>
              Edit product
            </Button>
            <Button variant="light" color="red" onClick={() => setDialog("delete")}>
              Delete product
            </Button>
          </Group>
        )}
      </Group>
      {product.data.description && <Text c="dimmed">{product.data.description}</Text>}
      <Tabs
        value={tab}
        onChange={(value) => void navigate(`/products/${id}/${value}`)}
        keepMounted={false}
        activateTabWithKeyboard={false}
      >
        <Tabs.List mb="md">
          <Tabs.Tab value="services">Services</Tabs.Tab>
          <Tabs.Tab value="tests">Tests</Tabs.Tab>
          <Tabs.Tab value="suites">Suites</Tabs.Tab>
          <Tabs.Tab value="runs">Runs</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="services">
          <ProductServices productId={id} canEdit={canEdit} />
        </Tabs.Panel>
        <Tabs.Panel value="tests">
          <ProductTests product={product.data} />
        </Tabs.Panel>
        <Tabs.Panel value="suites">
          <ProductSuites productId={id} />
        </Tabs.Panel>
        <Tabs.Panel value="runs">
          <RunList filter={{ product_id: id }} />
        </Tabs.Panel>
      </Tabs>
      {dialog === "edit" && <EditProduct product={product.data} onClose={close} />}
      {dialog === "delete" && <DeleteProduct product={product.data} onClose={close} />}
    </Stack>
  );
}

type ProductProps = { product: { id: string; name: string; description: string }; onClose: () => void };

function EditProduct({ product, onClose }: ProductProps) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (fields: FormData) =>
      api.PUT("/api/products/{product_id}", {
        params: { path: { product_id: product.id } },
        body: { name: text(fields, "name") ?? "", description: text(fields, "description") ?? "" },
      }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: productsQuery.queryKey });
      onClose();
    },
  });
  return (
    <FormDialog
      title="Edit product"
      onSubmit={save.mutate}
      onClose={onClose}
      pending={save.isPending}
      error={save.error}
    >
      <TextInput name="name" label="Name" defaultValue={product.name} required maxLength={200} />
      <Textarea
        name="description"
        label="Description"
        defaultValue={product.description}
        autosize
        minRows={2}
      />
    </FormDialog>
  );
}

function DeleteProduct({ product, onClose }: ProductProps) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const remove = useMutation({
    mutationFn: () =>
      api.DELETE("/api/products/{product_id}", { params: { path: { product_id: product.id } } }),
    onSuccess: async () => {
      void client.invalidateQueries({ queryKey: productsQuery.queryKey, exact: true });
      await navigate("/products");
    },
  });
  return (
    <FormDialog
      title={`Delete ${product.name}?`}
      submit="Delete"
      color="red"
      onSubmit={() => remove.mutate()}
      onClose={onClose}
      pending={remove.isPending}
      error={remove.error}
    >
      <Text>This cannot be undone. A product that still has services or suites cannot be deleted.</Text>
    </FormDialog>
  );
}
