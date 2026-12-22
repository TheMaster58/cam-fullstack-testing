import { NativeSelect, NumberInput, Text } from "@mantine/core";
import { CodeEditor } from "../../components/CodeEditor";
import { ConfigList } from "../../components/ConfigList";
import { DescriptionField, EditorPage, ItemPage, NameField, orNull } from "../../components/EditorPage";
import { type Script, type ScriptIn, scripts, scriptsQuery } from "../../configuration";
import { useEditor } from "../../useEditor";

const LIST = { path: "/scripts", label: "Scripts" };
const LANGUAGES = { python: "Python", bash: "Bash", node: "JavaScript (Node)" };
type Interpreter = ScriptIn["interpreter"];

export function Scripts() {
  return (
    <ConfigList
      title="Scripts"
      one="script"
      many="scripts"
      about="Programs that an agent can start, but not change."
      path={LIST.path}
      query={scriptsQuery}
      columns={[{ label: "Language", show: (script) => LANGUAGES[script.interpreter as Interpreter] }]}
      remove={scripts.remove}
    />
  );
}

export function ScriptPage() {
  return (
    <ItemPage query={scripts.one}>
      {(script, reload) => <ScriptEditor script={script} reload={reload} />}
    </ItemPage>
  );
}

const toDraft = (script?: Script) => ({
  name: script?.name ?? "",
  description: script?.description ?? "",
  interpreter: (script?.interpreter ?? "python") as Interpreter,
  content: script?.content ?? "",
  timeout_s: (script?.timeout_s ?? 300) as number | string, // a text while somebody is typing
});

function ScriptEditor({ script, reload }: { script?: Script; reload: () => void }) {
  const editor = useEditor({
    row: script,
    path: LIST.path,
    toDraft,
    save: (draft, row) =>
      scripts.save(
        { ...draft, description: orNull(draft.description), timeout_s: Number(draft.timeout_s) },
        row,
      ),
  });
  const { draft, change } = editor;
  return (
    <EditorPage
      title={editor.row ? `Script ${editor.row.name}` : "New script"}
      list={LIST}
      editor={editor}
      reload={reload}
    >
      <NameField value={draft.name} onChange={(name) => change({ name })} example="count-scenarios" />
      <DescriptionField
        value={draft.description}
        onChange={(description) => change({ description })}
        hint="Tells the agent what the script does and which arguments it takes."
      />
      <NativeSelect
        label="Language"
        data={Object.entries(LANGUAGES).map(([value, label]) => ({ value, label }))}
        value={draft.interpreter}
        onChange={(event) => change({ interpreter: event.currentTarget.value as Interpreter })}
      />
      <NumberInput
        label="Time limit in seconds"
        value={draft.timeout_s}
        onChange={(timeout_s) => change({ timeout_s })}
        min={1}
        max={3600}
        allowDecimal={false}
        required
      />
      {script?.content === null ? (
        <Text c="dimmed">Only admins can see the text of a script.</Text>
      ) : (
        <CodeEditor
          label="Text"
          language={({ python: "python", bash: "shell", node: "javascript" } as const)[draft.interpreter]}
          value={draft.content}
          onChange={(content) => change({ content })}
        />
      )}
    </EditorPage>
  );
}
