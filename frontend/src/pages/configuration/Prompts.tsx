import {
  Badge,
  Button,
  Card,
  Group,
  NativeSelect,
  Stack,
  Switch,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { CodeDiff, CodeEditor } from "../../components/CodeEditor";
import { ConfigList } from "../../components/ConfigList";
import {
  DescriptionField,
  EditorPage,
  ItemPage,
  NameField,
  orNull,
  useCanEdit,
} from "../../components/EditorPage";
import { ErrorMessage } from "../../components/ErrorMessage";
import { type Prompt, prompts, promptsQuery, refreshLists } from "../../configuration";
import { useEditor } from "../../useEditor";

const LIST = { path: "/prompts", label: "Prompts" };

export function Prompts() {
  return (
    <ConfigList
      title="Prompts"
      one="prompt"
      many="prompts"
      about="What an agent is told to do. Every change is a new version, and old ones can be used again."
      path={LIST.path}
      query={promptsQuery}
      columns={[
        { label: "Active version", show: (prompt) => prompt.active_version ?? "–" },
        { label: "Last changed", show: (prompt) => new Date(prompt.updated_at).toLocaleString() },
      ]}
      remove={prompts.remove}
    />
  );
}

export function PromptPage() {
  return (
    <ItemPage query={prompts.one}>
      {(prompt, reload) => <PromptEditor prompt={prompt} reload={reload} />}
    </ItemPage>
  );
}

const activeText = (prompt?: Prompt) =>
  prompt?.versions.find((version) => version.id === prompt.active_version_id)?.content ?? "";

const toDraft = (prompt?: Prompt) => ({
  name: prompt?.name ?? "",
  description: prompt?.description ?? "",
  content: activeText(prompt),
  note: "",
  activate: true,
});
type Draft = ReturnType<typeof toDraft>;

async function save(draft: Draft, row: Prompt | undefined, progress: (row: Prompt) => void) {
  const about = { name: draft.name, description: orNull(draft.description) };
  const text = { content: draft.content, note: orNull(draft.note) };
  if (!row) return prompts.create({ ...about, ...text });
  if (about.name !== row.name || about.description !== row.description) {
    row = await prompts.update(row, about);
    progress(row);
  }
  if (draft.content !== activeText(row)) {
    row = await prompts.addVersion(row, { ...text, activate: draft.activate });
  }
  return row;
}

function PromptEditor({ prompt, reload }: { prompt?: Prompt; reload: () => void }) {
  const canEdit = useCanEdit();
  const [comparing, setComparing] = useState<string | null>(null);
  const editor = useEditor({ row: prompt, path: LIST.path, toDraft, save });
  const { row, draft, change } = editor;
  const newText = draft.content !== activeText(row);
  return (
    <EditorPage
      title={row ? `Prompt ${row.name}` : "New prompt"}
      list={LIST}
      editor={editor}
      reload={reload}
      aside={
        row && (
          <Versions
            prompt={row}
            dirty={editor.dirty}
            onActivated={editor.reset}
            onCompare={setComparing}
            onEdit={(content) => change({ content })}
          />
        )
      }
    >
      <NameField value={draft.name} onChange={(name) => change({ name })} example="bdd-writer" />
      <DescriptionField value={draft.description} onChange={(description) => change({ description })} />
      <CodeEditor label="Text" value={draft.content} onChange={(content) => change({ content })} />
      {canEdit && (
        <TextInput
          label="What changed"
          description="Shown in the list of versions."
          value={draft.note}
          onChange={(event) => change({ note: event.currentTarget.value })}
          disabled={!newText}
        />
      )}
      {canEdit && row && (
        <Switch
          label="Use the new version right away"
          checked={draft.activate}
          onChange={(event) => change({ activate: event.currentTarget.checked })}
          disabled={!newText}
        />
      )}
      {row && comparing && (
        <Compare key={comparing} prompt={row} first={comparing} onClose={() => setComparing(null)} />
      )}
    </EditorPage>
  );
}

type VersionsProps = {
  prompt: Prompt;
  dirty: boolean;
  onActivated: (prompt: Prompt) => void;
  onCompare: (versionId: string) => void;
  onEdit: (content: string) => void;
};

function Versions({ prompt, dirty, onActivated, onCompare, onEdit }: VersionsProps) {
  const client = useQueryClient();
  const canEdit = useCanEdit();
  const activate = useMutation({
    mutationFn: (versionId: string) => prompts.activate(prompt, versionId),
    onSuccess: (saved) => {
      onActivated(saved);
      void refreshLists(client);
    },
  });
  return (
    <Stack component="section" aria-label="Versions" gap="sm">
      <Title order={3} size="h4">
        Versions
      </Title>
      {canEdit && dirty && (
        <Text size="sm" c="dimmed">
          Save or discard your changes to activate or edit another version.
        </Text>
      )}
      {activate.error && <ErrorMessage error={activate.error} />}
      {prompt.versions.map((version) => {
        const active = version.id === prompt.active_version_id;
        const name = `version ${version.version}`;
        return (
          <Card key={version.id} withBorder padding="sm">
            <Group justify="space-between">
              <Text fw={600}>Version {version.version}</Text>
              {active && (
                <Badge color="green" variant="light" tt="none">
                  Active
                </Badge>
              )}
            </Group>
            {version.note && <Text size="sm">{version.note}</Text>}
            <Text size="sm" c="dimmed">
              {[version.created_by, new Date(version.created_at).toLocaleString()].filter(Boolean).join(", ")}
            </Text>
            <Group gap="xs" mt="xs">
              {prompt.versions.length > 1 && (
                <Button
                  size="compact-xs"
                  variant="default"
                  aria-label={`Compare ${name}`}
                  onClick={() => onCompare(version.id)}
                >
                  Compare
                </Button>
              )}
              {canEdit && !active && (
                <>
                  <Button
                    size="compact-xs"
                    variant="light"
                    aria-label={`Activate ${name}`}
                    onClick={() => activate.mutate(version.id)}
                    disabled={dirty}
                    loading={activate.isPending && activate.variables === version.id}
                  >
                    Activate
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    aria-label={`Edit ${name}`}
                    onClick={() => onEdit(version.content)}
                    disabled={dirty}
                  >
                    Edit
                  </Button>
                </>
              )}
            </Group>
          </Card>
        );
      })}
    </Stack>
  );
}

function Compare({ prompt, first, onClose }: { prompt: Prompt; first: string; onClose: () => void }) {
  const { versions, active_version_id: active } = prompt;
  const [before, setBefore] = useState(first);
  const [after, setAfter] = useState(
    active && active !== first ? active : versions.find((version) => version.id !== first)!.id,
  );
  const options = versions.map(({ id, version }) => ({
    value: id,
    label: `Version ${version}${id === active ? " (active)" : ""}`,
  }));
  const text = (id: string) => versions.find((version) => version.id === id)?.content ?? "";
  return (
    <Stack component="section" aria-label="Comparison" gap="xs">
      <Group align="end">
        <NativeSelect
          label="Before"
          data={options}
          value={before}
          onChange={(event) => setBefore(event.currentTarget.value)}
        />
        <NativeSelect
          label="After"
          data={options}
          value={after}
          onChange={(event) => setAfter(event.currentTarget.value)}
        />
        <Button variant="default" onClick={onClose}>
          Close comparison
        </Button>
      </Group>
      <CodeDiff label="Differences between the two versions" before={text(before)} after={text(after)} />
    </Stack>
  );
}
