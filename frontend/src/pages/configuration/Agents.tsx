import {
  Alert,
  Badge,
  Checkbox,
  Fieldset,
  Group,
  Loader,
  NativeSelect,
  Stack,
  Switch,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useQueries, useQuery } from "@tanstack/react-query";
import { ConfigList } from "../../components/ConfigList";
import { DescriptionField, EditorPage, ItemPage, NameField, orNull } from "../../components/EditorPage";
import { ErrorMessage } from "../../components/ErrorMessage";
import {
  type Agent,
  agents,
  agentsQuery,
  type AgentTool,
  type McpServer,
  mcpServersQuery,
  prompts,
  promptsQuery,
  scriptsQuery,
  skillsQuery,
  toolsQuery,
} from "../../configuration";
import { useEditor } from "../../useEditor";

const LIST = { path: "/agents", label: "Agents" };
const EFFORTS = ["low", "medium", "high", "xhigh"];

export function Agents() {
  return (
    <ConfigList
      title="Agents"
      one="agent"
      many="agents"
      about="Who does the work: a prompt, a model, and the tools that the agent may use."
      path={LIST.path}
      query={agentsQuery}
      columns={[
        { label: "Model", show: (agent) => agent.model ?? "Default" },
        { label: "State", show: (agent) => (agent.enabled ? "On" : "Switched off") },
      ]}
      remove={agents.remove}
    />
  );
}

export function AgentPage() {
  return (
    <ItemPage query={agents.one}>{(agent, reload) => <AgentEditor agent={agent} reload={reload} />}</ItemPage>
  );
}

const toDraft = (agent?: Agent) => ({
  name: agent?.name ?? "",
  display_name: agent?.display_name ?? "",
  description: agent?.description ?? "",
  model: agent?.model ?? "",
  reasoning_effort: agent?.reasoning_effort ?? "",
  prompt_id: agent?.prompt_id ?? "",
  pinned_prompt_version_id: agent?.pinned_prompt_version_id ?? "",
  infer: agent?.infer ?? true,
  enabled: agent?.enabled ?? true,
  tools: agent?.tools ?? [],
  skill_ids: agent?.skill_ids ?? [],
  script_ids: agent?.script_ids ?? [],
  subagent_ids: agent?.subagent_ids ?? [],
});

function AgentEditor({ agent, reload }: { agent?: Agent; reload: () => void }) {
  const editor = useEditor({
    row: agent,
    path: LIST.path,
    toDraft,
    save: (draft, row) =>
      agents.save(
        {
          ...draft,
          display_name: orNull(draft.display_name),
          description: orNull(draft.description),
          model: orNull(draft.model),
          reasoning_effort: orNull(draft.reasoning_effort),
          prompt_id: orNull(draft.prompt_id),
          pinned_prompt_version_id: orNull(draft.pinned_prompt_version_id),
        },
        row,
      ),
  });
  const { row, draft, change } = editor;
  const choices = useQueries({
    queries: [promptsQuery, skillsQuery, scriptsQuery, agentsQuery, mcpServersQuery, toolsQuery],
  });
  // Not when only a refresh failed: that would hide what somebody is typing.
  const failed = choices.find((query) => query.error && !query.data);
  if (failed?.error) return <ErrorMessage error={failed.error} onRetry={() => void failed.refetch()} />;
  const [{ data: allPrompts }, { data: skills }, { data: scripts }, { data: others }, ...rest] = choices;
  const [{ data: servers }, { data: tools }] = rest;
  if (!allPrompts || !skills || !scripts || !others || !servers || !tools)
    return <Loader aria-label="Loading" />;

  return (
    <EditorPage
      title={row ? `Agent ${row.name}` : "New agent"}
      list={LIST}
      editor={editor}
      reload={reload}
      aside={row && <Problems agent={row} dirty={editor.dirty} />}
    >
      <NameField value={draft.name} onChange={(name) => change({ name })} example="bdd-writer" />
      <TextInput
        label="Title"
        description="For people. Leave it empty to show the name."
        value={draft.display_name}
        onChange={(event) => change({ display_name: event.currentTarget.value })}
        maxLength={128}
      />
      <DescriptionField
        value={draft.description}
        onChange={(description) => change({ description })}
        hint="Tells other agents what this one is good at."
      />
      <NativeSelect
        label="Prompt"
        data={[
          { value: "", label: "Choose a prompt" },
          ...allPrompts.map((p) => ({ value: p.id, label: p.name })),
        ]}
        value={draft.prompt_id}
        onChange={(event) => change({ prompt_id: event.currentTarget.value, pinned_prompt_version_id: "" })}
      />
      {draft.prompt_id && (
        <PromptVersion
          promptId={draft.prompt_id}
          value={draft.pinned_prompt_version_id}
          onChange={(pinned_prompt_version_id) => change({ pinned_prompt_version_id })}
        />
      )}
      <Group grow align="start">
        <TextInput
          label="Model"
          description="Leave it empty for Copilot's default."
          value={draft.model}
          onChange={(event) => change({ model: event.currentTarget.value })}
          maxLength={128}
        />
        <NativeSelect
          label="Thinking effort"
          description="Not every model supports this."
          data={[
            { value: "", label: "Default" },
            ...new Set([...EFFORTS, ...(draft.reasoning_effort ? [draft.reasoning_effort] : [])]),
          ]}
          value={draft.reasoning_effort}
          onChange={(event) => change({ reasoning_effort: event.currentTarget.value })}
        />
      </Group>
      <Tools
        selected={draft.tools}
        servers={servers}
        available={tools}
        onChange={(next) => change({ tools: next })}
      />
      <Choices
        label="Skills"
        none="There are no skills yet."
        rows={skills}
        selected={draft.skill_ids}
        onChange={(skill_ids) => change({ skill_ids })}
      />
      <Choices
        label="Scripts"
        none="There are no scripts yet."
        rows={scripts}
        selected={draft.script_ids}
        onChange={(script_ids) => change({ script_ids })}
      />
      <Choices
        label="Sub-agents"
        none="There are no other agents yet."
        rows={others.filter((other) => other.id !== row?.id)}
        selected={draft.subagent_ids}
        onChange={(subagent_ids) => change({ subagent_ids })}
      />
      <Switch
        label="Works without being asked for by name"
        description="As a sub-agent: the main agent decides by itself when to use it."
        checked={draft.infer}
        onChange={(event) => change({ infer: event.currentTarget.checked })}
      />
      <Switch
        label="Switched on"
        checked={draft.enabled}
        onChange={(event) => change({ enabled: event.currentTarget.checked })}
      />
    </EditorPage>
  );
}

function Problems({ agent, dirty }: { agent: Agent; dirty: boolean }) {
  return (
    <Stack component="section" aria-label="Can it run?" gap="sm">
      <Title order={3} size="h4">
        Can it run?
      </Title>
      {dirty && (
        <Text size="sm" c="dimmed">
          As it was saved last. Save to check your changes.
        </Text>
      )}
      {agent.issues.length === 0 && <Alert color="green" role="note" title="No problems found" />}
      {agent.issues.map(({ severity, message }) => (
        <Alert
          key={message}
          role="note"
          color={severity === "error" ? "red" : "yellow"}
          title={severity === "error" ? "Must be fixed" : "Check this"}
        >
          {message}
        </Alert>
      ))}
    </Stack>
  );
}

type VersionProps = { promptId: string; value: string; onChange: (value: string) => void };

function PromptVersion({ promptId, value, onChange }: VersionProps) {
  const prompt = useQuery(prompts.one(promptId));
  if (prompt.error) return <ErrorMessage error={prompt.error} onRetry={() => void prompt.refetch()} />;
  return (
    <NativeSelect
      // The options must exist before a value can be shown.
      key={prompt.data ? "loaded" : "loading"}
      label="Version of the prompt"
      data={[
        { value: "", label: "Always the active one" },
        ...(prompt.data?.versions ?? []).map((version) => ({
          value: version.id,
          label: `Version ${version.version}${version.note ? `: ${version.note}` : ""}`,
        })),
      ]}
      value={prompt.data ? value : ""}
      onChange={(event) => onChange(event.currentTarget.value)}
    />
  );
}

type ChoicesProps = {
  label: string;
  none: string;
  rows: { id: string; name: string; description: string | null }[];
  selected: string[];
  onChange: (ids: string[]) => void;
};

function Choices({ label, none, rows, selected, onChange }: ChoicesProps) {
  return (
    <Fieldset legend={label}>
      <Stack gap="xs">
        {rows.length === 0 && (
          <Text size="sm" c="dimmed">
            {none}
          </Text>
        )}
        {rows.map(({ id, name, description }) => (
          <Checkbox
            key={id}
            label={name}
            description={description}
            checked={selected.includes(id)}
            onChange={(event) =>
              onChange(event.currentTarget.checked ? [...selected, id] : selected.filter((s) => s !== id))
            }
          />
        ))}
      </Stack>
    </Fieldset>
  );
}

type Offer = { name: string; label?: string; description: string | null; risky?: boolean; covered?: boolean };
type ToolsProps = {
  selected: AgentTool[];
  servers: McpServer[];
  available: {
    custom: { name: string; description: string }[];
    builtin: { name: string; description: string; risky: boolean }[];
  };
  onChange: (tools: AgentTool[]) => void;
};

/** Grouped by where the tools come from. */
function Tools({ selected, servers, available, onChange }: ToolsProps) {
  const group = (
    kind: AgentTool["kind"],
    legend: string,
    none: string,
    offers: Offer[],
    server?: McpServer,
  ) => {
    const mine = selected.filter((t) => t.kind === kind && (t.mcp_server_id ?? undefined) === server?.id);
    const names = mine.map((tool) => tool.name);
    const gone = names
      .filter((name) => !offers.some((offer) => offer.name === name))
      .map((name) => ({ name, description: `${server ? "The server" : "This app"} does not have it now.` }));
    const toggle = (name: string, on: boolean) => {
      // "All tools" includes the others.
      const kept = selected.filter((t) => !mine.includes(t) || (t.name !== name && !(on && name === "*")));
      onChange(on ? [...kept, { kind, name, mcp_server_id: server?.id ?? null }] : kept);
    };
    return (
      <Fieldset key={legend} legend={legend}>
        <Stack gap="xs">
          {offers.length + gone.length === 0 && (
            <Text size="sm" c="dimmed">
              {none}
            </Text>
          )}
          {[...offers, ...gone].map((offer: Offer) => (
            <Group key={offer.name} align="start" gap="xs" wrap="nowrap">
              <Checkbox
                label={offer.label ?? offer.name}
                description={offer.description}
                checked={offer.covered || names.includes(offer.name)}
                disabled={offer.covered}
                onChange={(event) => toggle(offer.name, event.currentTarget.checked)}
              />
              {offer.risky && (
                <Badge color="orange" variant="light" tt="none">
                  Risky
                </Badge>
              )}
            </Group>
          ))}
        </Stack>
      </Fieldset>
    );
  };
  return (
    <Stack component="section" aria-label="Tools" gap="sm">
      <Title order={3} size="h4">
        Tools
      </Title>
      {group("builtin", "Copilot", "There are none.", available.builtin)}
      {group("custom", "This app", "This app has no tools for agents yet.", available.custom)}
      {servers.map((server) => {
        const all = selected.some((tool) => tool.mcp_server_id === server.id && tool.name === "*");
        const description = server.tools.length
          ? "Also those that it gets later."
          : "None are known yet: open the server's page to discover them.";
        const offers = [
          { name: "*", label: "All tools", description },
          ...server.tools.map((tool) => ({ ...tool, covered: all })),
        ];
        const legend = `MCP server ${server.name}${server.enabled ? "" : " (switched off)"}`;
        return group("mcp", legend, "", offers, server);
      })}
    </Stack>
  );
}
