import {
  ActionIcon,
  Button,
  Fieldset,
  Group,
  Loader,
  NativeSelect,
  Stack,
  Switch,
  Textarea,
  TextInput,
} from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconTrash } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { ConfigList } from "../../components/ConfigList";
import { DescriptionField, EditorPage, ItemPage, NameField, orNull } from "../../components/EditorPage";
import { ErrorMessage } from "../../components/ErrorMessage";
import { agentsQuery, type Pipeline, pipelines, pipelinesQuery } from "../../configuration";
import { useEditor } from "../../useEditor";

const LIST = { path: "/pipelines", label: "Pipelines" };

export function Pipelines() {
  return (
    <ConfigList
      title="Pipelines"
      one="pipeline"
      many="pipelines"
      about="Agents that work one after another. After a step that requires approval, a person decides."
      path={LIST.path}
      query={pipelinesQuery}
      columns={[{ label: "Steps", show: (p) => p.steps.map((step) => step.name).join(" → ") }]}
      remove={pipelines.remove}
    />
  );
}

export function PipelinePage() {
  return (
    <ItemPage query={pipelines.one}>
      {(pipeline, reload) => <PipelineEditor pipeline={pipeline} reload={reload} />}
    </ItemPage>
  );
}

type Step = { name: string; agent_id: string; input_template: string; requires_approval: boolean };
const NEW_STEP: Step = {
  name: "",
  agent_id: "",
  input_template: "{input}\n\n{previous}",
  requires_approval: true,
};

const toDraft = (pipeline?: Pipeline) => ({
  name: pipeline?.name ?? "",
  description: pipeline?.description ?? "",
  steps: pipeline?.steps.map(({ name, agent_id, input_template, requires_approval }): Step => ({
    name,
    agent_id,
    input_template,
    requires_approval,
  })) ?? [NEW_STEP],
});

function PipelineEditor({ pipeline, reload }: { pipeline?: Pipeline; reload: () => void }) {
  const agents = useQuery(agentsQuery);
  const editor = useEditor({
    row: pipeline,
    path: LIST.path,
    toDraft,
    save: (draft, row) => pipelines.save({ ...draft, description: orNull(draft.description) }, row),
  });
  if (!agents.data) {
    if (agents.error) return <ErrorMessage error={agents.error} onRetry={() => void agents.refetch()} />;
    return <Loader aria-label="Loading" />;
  }

  const { row, draft, change } = editor;
  const { steps } = draft;
  const changeStep = (index: number, values: Partial<Step>) =>
    change({ steps: steps.map((step, i) => (i === index ? { ...step, ...values } : step)) });
  const move = (from: number, to: number) => {
    const next = [...steps];
    next.splice(to, 0, ...next.splice(from, 1));
    change({ steps: next });
  };
  const choices = [
    { value: "", label: "Choose an agent" },
    ...agents.data.map((agent) => ({ value: agent.id, label: agent.name })),
  ];
  return (
    <EditorPage
      title={row ? `Pipeline ${row.name}` : "New pipeline"}
      list={LIST}
      editor={editor}
      reload={reload}
    >
      <NameField value={draft.name} onChange={(name) => change({ name })} example="bdd-test-writer" />
      <DescriptionField value={draft.description} onChange={(description) => change({ description })} />
      {steps.map((step, index) => {
        const number = index + 1;
        return (
          <Fieldset key={index} legend={`Step ${number}`}>
            <Stack>
              <Group align="end">
                <TextInput
                  label="Name"
                  value={step.name}
                  onChange={(event) => changeStep(index, { name: event.currentTarget.value })}
                  maxLength={200}
                  required
                  flex={1}
                />
                <NativeSelect
                  label="Agent"
                  data={choices}
                  value={step.agent_id}
                  onChange={(event) => changeStep(index, { agent_id: event.currentTarget.value })}
                  required
                  flex={1}
                />
                <Group gap={4}>
                  <ActionIcon
                    variant="subtle"
                    size="lg"
                    aria-label={`Move step ${number} up`}
                    onClick={() => move(index, index - 1)}
                    disabled={index === 0}
                  >
                    <IconArrowUp size={18} aria-hidden />
                  </ActionIcon>
                  <ActionIcon
                    variant="subtle"
                    size="lg"
                    aria-label={`Move step ${number} down`}
                    onClick={() => move(index, index + 1)}
                    disabled={number === steps.length}
                  >
                    <IconArrowDown size={18} aria-hidden />
                  </ActionIcon>
                  <ActionIcon
                    variant="subtle"
                    color="red"
                    size="lg"
                    aria-label={`Remove step ${number}`}
                    onClick={() => change({ steps: steps.filter((_, i) => i !== index) })}
                    disabled={steps.length === 1}
                  >
                    <IconTrash size={18} aria-hidden />
                  </ActionIcon>
                </Group>
              </Group>
              <Textarea
                label="Message to the agent"
                description="{input} is the task, and {previous} the answer of the step before."
                value={step.input_template}
                onChange={(event) => changeStep(index, { input_template: event.currentTarget.value })}
                autosize
                minRows={2}
                required
              />
              <Switch
                label="Requires approval"
                description="The next step starts after a person has accepted the result."
                checked={step.requires_approval}
                onChange={(event) => changeStep(index, { requires_approval: event.currentTarget.checked })}
              />
            </Stack>
          </Fieldset>
        );
      })}
      <Group>
        <Button variant="light" onClick={() => change({ steps: [...steps, NEW_STEP] })}>
          Add a step
        </Button>
      </Group>
    </EditorPage>
  );
}
