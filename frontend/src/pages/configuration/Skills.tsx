import { ActionIcon, Button, Group, Stack, Text, TextInput } from "@mantine/core";
import { IconTrash } from "@tabler/icons-react";
import { CodeEditor } from "../../components/CodeEditor";
import { ConfigList } from "../../components/ConfigList";
import { DescriptionField, EditorPage, ItemPage, NameField } from "../../components/EditorPage";
import { type Skill, skills, skillsQuery } from "../../configuration";
import { useEditor } from "../../useEditor";

const LIST = { path: "/skills", label: "Skills" };

export function Skills() {
  return (
    <ConfigList
      title="Skills"
      one="skill"
      many="skills"
      about="Knowledge that an agent reads when it needs it, such as a style guide."
      path={LIST.path}
      query={skillsQuery}
      columns={[{ label: "Files", show: (skill) => Object.keys(skill.files).length + 1 }]}
      remove={skills.remove}
    />
  );
}

export function SkillPage() {
  return (
    <ItemPage query={skills.one}>{(skill, reload) => <SkillEditor skill={skill} reload={reload} />}</ItemPage>
  );
}

const toDraft = (skill?: Skill) => ({
  name: skill?.name ?? "",
  description: skill?.description ?? "",
  content: skill?.content ?? "",
  files: Object.entries(skill?.files ?? {}).map(([path, text]) => ({ path, text })),
});
type Files = ReturnType<typeof toDraft>["files"];

function SkillEditor({ skill, reload }: { skill?: Skill; reload: () => void }) {
  const editor = useEditor({
    row: skill,
    path: LIST.path,
    toDraft,
    save: async (draft, row) => skills.save({ ...draft, files: toFiles(draft.files) }, row),
  });
  const { draft, change } = editor;
  const changeFile = (index: number, values: Partial<Files[number]>) =>
    change({ files: draft.files.map((file, i) => (i === index ? { ...file, ...values } : file)) });
  return (
    <EditorPage
      title={editor.row ? `Skill ${editor.row.name}` : "New skill"}
      list={LIST}
      editor={editor}
      reload={reload}
    >
      <NameField value={draft.name} onChange={(name) => change({ name })} example="bdd-style-guide" />
      <DescriptionField
        value={draft.description}
        onChange={(description) => change({ description })}
        hint="Tells the agent when to use the skill."
        required
      />
      <CodeEditor label="Text" value={draft.content} onChange={(content) => change({ content })} />
      {draft.files.map((file, index) => (
        <Stack key={index} gap="xs">
          <Group align="end">
            <TextInput
              label={`Path of file ${index + 1}`}
              placeholder="examples/api.feature"
              value={file.path}
              onChange={(event) => changeFile(index, { path: event.currentTarget.value })}
              required
              flex={1}
            />
            <ActionIcon
              variant="subtle"
              color="red"
              size="lg"
              aria-label={`Remove file ${index + 1}`}
              onClick={() => change({ files: draft.files.filter((_, i) => i !== index) })}
            >
              <IconTrash size={18} aria-hidden />
            </ActionIcon>
          </Group>
          <CodeEditor
            label={`Text of file ${index + 1}`}
            value={file.text}
            onChange={(text) => changeFile(index, { text })}
          />
        </Stack>
      ))}
      <Group>
        <Button variant="light" onClick={() => change({ files: [...draft.files, { path: "", text: "" }] })}>
          Add a file
        </Button>
        <Text size="sm" c="dimmed">
          The text can refer to more files, for example for long examples.
        </Text>
      </Group>
    </EditorPage>
  );
}

function toFiles(files: Files): Record<string, string> {
  const paths = files.map((file) => file.path.trim());
  const twice = paths.find((path, index) => paths.indexOf(path) !== index);
  if (twice) throw new Error(`The file ${twice} is there twice`);
  return Object.fromEntries(files.map((file) => [file.path.trim(), file.text] as const));
}
