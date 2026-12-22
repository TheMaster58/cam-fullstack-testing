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
} from "@mantine/core";
import { IconPencil } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { api, call, type Environment, type Suite } from "../api/client";
import { includesRole, useMe } from "../auth";
import { DeleteButton } from "../components/DeleteButton";
import { ErrorMessage } from "../components/ErrorMessage";
import { FormDialog, text } from "../components/FormDialog";
import { environmentsQuery, suitesQuery } from "../queries";

const KINDS: Record<Suite["kind"], string> = { api: "API", ui: "Website", mixed: "API and website" };

/** Which of the product's scenarios are run together. */
export function ProductSuites({ productId }: { productId: string }) {
  const { data: me } = useMe();
  const canEdit = !!me && includesRole(me, "qa");
  const suites = useQuery(suitesQuery(productId));
  const environments = useQuery(environmentsQuery);
  const [editing, setEditing] = useState<Suite | "new" | null>(null);
  const [starting, setStarting] = useState<Suite | null>(null);

  const error = suites.error ?? environments.error;
  if (error) {
    const retry = () => void Promise.all([suites.refetch(), environments.refetch()]);
    return <ErrorMessage error={error} onRetry={retry} />;
  }
  if (!suites.data || !environments.data) return <Loader aria-label="Loading suites" />;
  return (
    <Stack>
      <Group justify="space-between">
        <Text c="dimmed">A suite says which scenarios are run together.</Text>
        {canEdit && <Button onClick={() => setEditing("new")}>New suite</Button>}
      </Group>
      {suites.data.length === 0 ? (
        <Text>There are no suites yet.</Text>
      ) : (
        <Table.ScrollContainer minWidth={640}>
          <Table>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Name</Table.Th>
                <Table.Th>Tests</Table.Th>
                <Table.Th>Tags</Table.Th>
                <Table.Th>Default environment</Table.Th>
                {canEdit && <Table.Th aria-label="Actions" />}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {suites.data.map((suite) => (
                <Table.Tr key={suite.id}>
                  <Table.Td>
                    <Group gap="xs">
                      {suite.name}
                      {suite.destructive && (
                        <Badge color="red" variant="light" tt="none">
                          Changes data
                        </Badge>
                      )}
                    </Group>
                  </Table.Td>
                  <Table.Td>{KINDS[suite.kind]}</Table.Td>
                  <Table.Td>{suite.tag_expression || "All"}</Table.Td>
                  <Table.Td>
                    {environments.data.find((e) => e.id === suite.default_environment_id)?.name}
                  </Table.Td>
                  {canEdit && (
                    <Table.Td>
                      <Group gap={4} justify="flex-end" wrap="nowrap">
                        <Button
                          size="compact-sm"
                          aria-label={`Run ${suite.name}`}
                          onClick={() => setStarting(suite)}
                        >
                          Run
                        </Button>
                        <ActionIcon
                          variant="subtle"
                          aria-label={`Edit ${suite.name}`}
                          onClick={() => setEditing(suite)}
                        >
                          <IconPencil size={18} aria-hidden />
                        </ActionIcon>
                        <DeleteButton
                          name={suite.name}
                          note="This cannot be undone. A suite that has runs cannot be deleted."
                          changes={suitesQuery(productId).queryKey}
                          request={() =>
                            api.DELETE("/api/suites/{suite_id}", {
                              params: { path: { suite_id: suite.id } },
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
        <SuiteDialog
          productId={productId}
          suite={editing === "new" ? undefined : editing}
          environments={environments.data}
          onClose={() => setEditing(null)}
        />
      )}
      {starting && (
        <RunDialog suite={starting} environments={environments.data} onClose={() => setStarting(null)} />
      )}
    </Stack>
  );
}

const options = (environments: Environment[]) => environments.map((e) => ({ value: e.id, label: e.name }));

type SuiteProps = { productId: string; suite?: Suite; environments: Environment[]; onClose: () => void };

function SuiteDialog({ productId, suite, environments, onClose }: SuiteProps) {
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: async (fields: FormData) => {
      const body = {
        name: text(fields, "name") ?? "",
        kind: fields.get("kind") as Suite["kind"],
        tag_expression: text(fields, "tag_expression") ?? "",
        default_environment_id: text(fields, "default_environment_id"),
        destructive: fields.has("destructive"),
        // Not in this form yet, but saving replaces the whole suite
        pipeline_id: suite?.pipeline_id ?? null,
        spec: suite?.spec ?? "",
      };
      if (suite) await api.PUT("/api/suites/{suite_id}", { params: { path: { suite_id: suite.id } }, body });
      else await api.POST("/api/suites", { body: { ...body, product_id: productId } });
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: suitesQuery(productId).queryKey });
      onClose();
    },
  });
  return (
    <FormDialog
      title={suite ? `Suite ${suite.name}` : "New suite"}
      onSubmit={save.mutate}
      onClose={onClose}
      pending={save.isPending}
      error={save.error}
    >
      <TextInput name="name" label="Name" defaultValue={suite?.name} required maxLength={200} />
      <NativeSelect
        name="kind"
        label="Tests"
        description="Scenarios with the tag @ui are website tests, all others API tests."
        data={Object.entries(KINDS).map(([value, label]) => ({ value, label }))}
        defaultValue={suite?.kind ?? "mixed"}
      />
      <TextInput
        name="tag_expression"
        label="Tags"
        description="For example: @smoke and not (@slow or @manual). Leave it empty for all scenarios."
        defaultValue={suite?.tag_expression}
        maxLength={500}
      />
      <NativeSelect
        name="default_environment_id"
        label="Default environment"
        data={[{ value: "", label: "None" }, ...options(environments)]}
        defaultValue={suite?.default_environment_id ?? ""}
      />
      <Checkbox
        name="destructive"
        label="Changes data"
        description="The suite then never runs in a production environment."
        defaultChecked={suite?.destructive}
      />
    </FormDialog>
  );
}

type RunProps = { suite: Suite; environments: Environment[]; onClose: () => void };

function RunDialog({ suite, environments, onClose }: RunProps) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const start = useMutation({
    mutationFn: (fields: FormData) =>
      call(
        api.POST("/api/suites/{suite_id}/runs", {
          params: { path: { suite_id: suite.id } },
          body: { environment_id: text(fields, "environment_id"), ref: text(fields, "ref") },
        }),
      ),
    onSuccess: async (run) => {
      void client.invalidateQueries({ queryKey: ["runs"] });
      await navigate(`/runs/${run.id}`);
    },
  });
  const possible = environments.filter((e) => !(suite.destructive && e.is_production));
  return (
    <FormDialog
      title={`Run ${suite.name}`}
      submit="Run"
      onSubmit={start.mutate}
      onClose={onClose}
      pending={start.isPending}
      error={start.error}
    >
      <NativeSelect
        name="environment_id"
        label="Environment"
        data={options(possible)}
        defaultValue={suite.default_environment_id ?? undefined}
        required
      />
      <TextInput
        name="ref"
        label="Version"
        description="A branch or commit in GitLab. Leave it empty for the main branch."
        maxLength={255}
      />
    </FormDialog>
  );
}
