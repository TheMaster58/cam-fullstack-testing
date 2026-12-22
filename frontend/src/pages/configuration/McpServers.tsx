import {
  Alert,
  Button,
  NativeSelect,
  NumberInput,
  Stack,
  Switch,
  Text,
  Textarea,
  TextInput,
  Title,
} from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ConfigList } from "../../components/ConfigList";
import { DescriptionField, EditorPage, ItemPage, NameField, orNull } from "../../components/EditorPage";
import { ErrorMessage } from "../../components/ErrorMessage";
import {
  type McpServer,
  type McpServerIn,
  mcpServers,
  mcpServersQuery,
  refreshLists,
} from "../../configuration";
import { useEditor } from "../../useEditor";
import { parseVariables, showVariables } from "../../variables";

const LIST = { path: "/mcp-servers", label: "MCP servers" };
const TYPES = { local: "Program on the worker", http: "Web address (HTTP)", sse: "Web address (SSE, older)" };
type Type = McpServerIn["type"];

export function McpServers() {
  return (
    <ConfigList
      title="MCP servers"
      one="MCP server"
      many="MCP servers"
      about="They give agents more tools, such as a browser."
      path={LIST.path}
      query={mcpServersQuery}
      columns={[
        { label: "Type", show: (server) => TYPES[server.type as Type] },
        { label: "Known tools", show: (server) => server.tools.length },
        { label: "State", show: (server) => (server.enabled ? "On" : "Switched off") },
      ]}
      remove={mcpServers.remove}
    />
  );
}

export function McpServerPage() {
  return (
    <ItemPage query={mcpServers.one}>
      {(server, reload) => <McpServerEditor server={server} reload={reload} />}
    </ItemPage>
  );
}

const toDraft = (server?: McpServer) => ({
  name: server?.name ?? "",
  description: server?.description ?? "",
  type: (server?.type ?? "local") as Type,
  command: server?.command ?? "",
  args: (server?.args ?? []).join("\n"),
  env: showVariables(server?.env),
  url: server?.url ?? "",
  headers: showVariables(server?.headers, ": "),
  timeout_ms: (server?.timeout_ms ?? "") as number | string,
  enabled: server?.enabled ?? true,
});
type Draft = ReturnType<typeof toDraft>;

function toBody(draft: Draft): McpServerIn {
  const local = draft.type === "local";
  return {
    name: draft.name,
    description: orNull(draft.description),
    type: draft.type,
    command: local ? draft.command.trim() : null,
    args: local ? draft.args.split("\n").filter((line) => line.trim()) : [],
    env: local ? parseVariables(draft.env) : {},
    url: local ? null : draft.url.trim(),
    headers: local ? {} : parseVariables(draft.headers, ":"),
    timeout_ms: draft.timeout_ms === "" ? null : Number(draft.timeout_ms),
    enabled: draft.enabled,
  };
}

function McpServerEditor({ server, reload }: { server?: McpServer; reload: () => void }) {
  const client = useQueryClient();
  const editor = useEditor({
    row: server,
    path: LIST.path,
    toDraft,
    save: async (draft, row) => mcpServers.save(toBody(draft), row),
  });
  const { row, setRow, draft, change } = editor;
  const discover = useMutation({
    mutationFn: (saved: McpServer) => mcpServers.discover(saved.id),
    onSuccess: ({ tools }, saved) => {
      setRow({ ...saved, tools });
      void refreshLists(client);
    },
  });
  const text = (field: "command" | "args" | "env" | "url" | "headers") => ({
    value: draft[field],
    onChange: (event: { currentTarget: { value: string } }) => change({ [field]: event.currentTarget.value }),
  });
  const hidden = server && server.env === null; // for everybody but admins
  return (
    <EditorPage
      title={row ? `MCP server ${row.name}` : "New MCP server"}
      list={LIST}
      editor={editor}
      reload={reload}
      actions={
        row && (
          <Button
            variant="light"
            onClick={() => discover.mutate(row)}
            loading={discover.isPending}
            disabled={editor.dirty || editor.save.isPending}
          >
            Discover tools
          </Button>
        )
      }
      aside={
        row && (
          <Stack component="section" aria-label="Known tools" gap="sm">
            <Title order={3} size="h4">
              Known tools
            </Title>
            {discover.error && <ErrorMessage error={discover.error} />}
            {!!discover.data?.missing.length && (
              <Alert color="yellow" title="Agents use tools that the server no longer has">
                {discover.data.missing.map(({ agent, tool }) => (
                  <Text key={`${agent} ${tool}`} size="sm">
                    {agent} uses {tool}
                  </Text>
                ))}
              </Alert>
            )}
            {row.tools.length === 0 && <Text c="dimmed">None yet. Save the server, then discover them.</Text>}
            {row.tools.map((tool) => (
              <div key={tool.name}>
                <Text fw={600} size="sm">
                  {tool.name}
                </Text>
                <Text size="sm" c="dimmed" lineClamp={3}>
                  {tool.description}
                </Text>
              </div>
            ))}
          </Stack>
        )
      }
    >
      <NameField value={draft.name} onChange={(name) => change({ name })} example="playwright" />
      <DescriptionField value={draft.description} onChange={(description) => change({ description })} />
      <NativeSelect
        label="Type"
        data={Object.entries(TYPES).map(([value, label]) => ({ value, label }))}
        value={draft.type}
        onChange={(event) => change({ type: event.currentTarget.value as Type })}
      />
      {hidden && <Text c="dimmed">Only admins can see how the server is reached.</Text>}
      {!hidden && draft.type === "local" && (
        <>
          <TextInput
            label="Command"
            description="It must be installed on the worker. There it runs without access to this app's secrets."
            placeholder="playwright-mcp"
            required
            {...text("command")}
          />
          <Textarea
            label="Arguments"
            description="One per line. Empty lines are left out."
            autosize
            minRows={2}
            {...text("args")}
          />
          <Textarea
            label="Variables"
            description="One NAME=value per line. For a secret: API_KEY=${secret:NAME}"
            autosize
            minRows={2}
            {...text("env")}
          />
        </>
      )}
      {!hidden && draft.type !== "local" && (
        <>
          <TextInput label="Address" placeholder="https://example.com/mcp" required {...text("url")} />
          <Textarea
            label="Headers"
            description="One Name: value per line. For a secret: Authorization: Bearer ${secret:NAME}"
            autosize
            minRows={2}
            {...text("headers")}
          />
        </>
      )}
      {!hidden && (
        <NumberInput
          label="Time limit for a tool in milliseconds"
          description="Leave it empty for Copilot's default."
          value={draft.timeout_ms}
          onChange={(timeout_ms) => change({ timeout_ms })}
          min={1}
          max={3_600_000}
          allowDecimal={false}
        />
      )}
      <Switch
        label="Switched on"
        checked={draft.enabled}
        onChange={(event) => change({ enabled: event.currentTarget.checked })}
      />
    </EditorPage>
  );
}
