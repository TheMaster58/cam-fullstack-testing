import {
  Anchor,
  Badge,
  Button,
  Group,
  Loader,
  NativeSelect,
  Stack,
  Table,
  Text,
  Textarea,
  TextInput,
  Title,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, type Environment, type Service } from "../api/client";
import { includesRole, useMe } from "../auth";
import { DeleteButton } from "../components/DeleteButton";
import { ErrorMessage } from "../components/ErrorMessage";
import { FormDialog, text } from "../components/FormDialog";
import { ServiceSettingsDialog } from "../components/ServiceSettingsDialog";
import { SlugInput } from "../components/SlugInput";
import { environmentsQuery, productQuery, productsQuery, servicesQuery } from "../queries";

export function Product() {
  const { id = "" } = useParams();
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
      <Services productId={id} canEdit={canEdit} />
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
      <Text>This cannot be undone. A product that still has services cannot be deleted.</Text>
    </FormDialog>
  );
}

/** Services × environments: what is set up where. */
function Services({ productId, canEdit }: { productId: string; canEdit: boolean }) {
  const environments = useQuery(environmentsQuery);
  const services = useQuery(servicesQuery(productId));
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<{ service: Service; environment: Environment } | null>(null);

  const error = environments.error ?? services.error;
  if (error) {
    const retry = () => void Promise.all([environments.refetch(), services.refetch()]);
    return <ErrorMessage error={error} onRetry={retry} />;
  }
  if (!environments.data || !services.data) return <Loader aria-label="Loading services" />;
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={3}>Services</Title>
        {canEdit && <Button onClick={() => setCreating(true)}>New service</Button>}
      </Group>
      <Text c="dimmed">What the tests talk to, and how to reach it in each environment.</Text>
      {services.data.length === 0 && <Text>There are no services yet.</Text>}
      {environments.data.length === 0 && (
        <Text>
          There are no environments yet.{" "}
          <Anchor component={Link} to="/environments">
            Open environments
          </Anchor>
        </Text>
      )}
      {services.data.length > 0 && (
        <Table.ScrollContainer minWidth={240 + environments.data.length * 200}>
          <Table withColumnBorders>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Service</Table.Th>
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
              {services.data.map((service) => (
                <Table.Tr key={service.id}>
                  <Table.Td>
                    <Group gap="xs" wrap="nowrap" justify="space-between">
                      <span>
                        {service.name}{" "}
                        <Text span size="sm" c="dimmed">
                          {service.kind}
                        </Text>
                      </span>
                      {canEdit && (
                        <DeleteButton
                          name={service.name}
                          note="Its settings for all environments are deleted too. This cannot be undone."
                          changes={servicesQuery(productId).queryKey}
                          request={() =>
                            api.DELETE("/api/services/{service_id}", {
                              params: { path: { service_id: service.id } },
                            })
                          }
                        />
                      )}
                    </Group>
                  </Table.Td>
                  {environments.data.map((environment) => (
                    <Table.Td key={environment.id}>
                      <Cell
                        service={service}
                        environment={environment}
                        onOpen={canEdit ? () => setOpen({ service, environment }) : undefined}
                      />
                    </Table.Td>
                  ))}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {creating && <NewService productId={productId} onClose={() => setCreating(false)} />}
      {open && <ServiceSettingsDialog productId={productId} {...open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}

type CellProps = { service: Service; environment: Environment; onOpen?: () => void };

function Cell({ service, environment, onOpen }: CellProps) {
  const settings = service.environments.find((s) => s.environment_id === environment.id);
  const content = (
    <Text span size="sm" c={settings?.enabled ? undefined : "dimmed"} truncate maw={260}>
      {settings ? settings.base_url : "Not set up"}
      {settings && !settings.enabled && " (switched off)"}
    </Text>
  );
  if (!onOpen) return content;
  return (
    <Button
      variant="subtle"
      size="compact-sm"
      onClick={onOpen}
      aria-label={`${service.name} in ${environment.slug}`}
    >
      {content}
    </Button>
  );
}

function NewService({ productId, onClose }: { productId: string; onClose: () => void }) {
  const client = useQueryClient();
  const create = useMutation({
    mutationFn: (fields: FormData) =>
      api.POST("/api/products/{product_id}/services", {
        params: { path: { product_id: productId } },
        body: { name: text(fields, "slug") ?? "", kind: fields.get("kind") as Service["kind"] },
      }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: servicesQuery(productId).queryKey });
      onClose();
    },
  });
  return (
    <FormDialog
      title="New service"
      onSubmit={create.mutate}
      onClose={onClose}
      pending={create.isPending}
      error={create.error}
    >
      <SlugInput label="Name" example="orders-api" />
      <NativeSelect
        name="kind"
        label="Kind"
        data={[
          { value: "api", label: "API" },
          { value: "web", label: "Website" },
        ]}
      />
    </FormDialog>
  );
}
