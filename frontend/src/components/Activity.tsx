import { Alert, Code, Group, List, Stack, Text } from "@mantine/core";
import type { ReactNode } from "react";
import type { ResultStatus } from "../api/client";
import { STATUS, summary } from "../runs";
import type { StreamEvent } from "../useRunEvents";
import { Markdown } from "./Markdown";

export type StepEvents = { events: StreamEvent[]; writing: string };

/** What happened in a step, the oldest first. `writing` is the answer that the agent is giving now. */
export function Activity({ events, writing }: StepEvents) {
  // The end of a tool call is shown with its start
  const ends = new Map(
    events
      .filter((e) => (e.type === "tool.end" || e.type === "tool.error") && e.payload.id)
      .map((e) => [e.payload.id, e]),
  );
  const starts = new Set(events.filter((e) => e.type === "tool.start").map((e) => e.payload.id));
  const items = events.flatMap((event) => {
    if (event.type === "tool.end") return [];
    if (event.type === "tool.error" && starts.has(event.payload.id)) return [];
    const shown = describe(event, ends.get(event.payload.id));
    return shown ? [{ event, shown }] : [];
  });
  if (items.length === 0 && !writing) return <Text>Nothing has happened yet.</Text>;
  return (
    <Stack gap="sm" role="log" aria-label="Activity">
      {items.map(({ event, shown }) => (
        <Group key={event.id} align="flex-start" wrap="nowrap" gap="sm">
          <Text size="xs" c="dimmed" w={64} pt={3} style={{ flexShrink: 0 }}>
            {event.created_at && new Date(event.created_at).toLocaleTimeString()}
          </Text>
          <div style={{ minWidth: 0, flex: 1 }}>{shown}</div>
        </Group>
      ))}
      {writing && (
        <Text c="dimmed" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {writing}
        </Text>
      )}
    </Stack>
  );
}

function describe({ type, agent, payload }: StreamEvent, end?: StreamEvent): ReactNode {
  switch (type) {
    case "message":
      return payload.text ? <Markdown text={string(payload.text)} /> : null;
    case "tool.start": {
      const failed = end?.type === "tool.error";
      return (
        <details>
          <summary>
            <Text span size="sm">
              {agent} used <strong>{string(payload.tool)}</strong>
              {failed && ", which failed"}
              {!end && " …"}
            </Text>
          </summary>
          <Stack gap={4} mt={4}>
            <Block value={payload.arguments} />
            {end && <Block value={failed ? end.payload.error : end.payload.result} />}
          </Stack>
        </details>
      );
    }
    case "tool.error":
      return (
        <Text size="sm">
          {string(payload.tool)} failed: {string(payload.error)}
        </Text>
      );
    case "skill.invoked":
      return (
        <Text size="sm">
          {agent} read the skill {string(payload.name)}
        </Text>
      );
    case "subagent.start":
      return <Text size="sm">{agent} was asked for help</Text>;
    case "tests.end": {
      const totals = payload.totals as Partial<Record<ResultStatus, number>> | undefined;
      const counts = summary({ passed: 0, failed: 0, flaky: 0, skipped: 0, not_run: 0, ...totals });
      return (
        <Text size="sm">
          Tests ran: {counts || (STATUS[payload.status as ResultStatus]?.label ?? string(payload.status))}
        </Text>
      );
    }
    case "rules.broken":
      return (
        <Alert color="orange" title="The result broke rules, so the agent corrects it">
          <List size="sm">
            {(payload.problems as string[]).map((problem, index) => (
              <List.Item key={index} style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                {problem}
              </List.Item>
            ))}
          </List>
        </Alert>
      );
    case "review.comment":
      return <Text size="sm">{string(payload.author)} wrote a comment</Text>;
    case "step.start":
      return <Text size="sm">{agent} started</Text>;
    case "step.error":
    case "run.error":
      return (
        <Text size="sm" c="red" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {string(payload.error)}
        </Text>
      );
    case "error":
      return (
        <Text size="sm" c="red">
          {string(payload.message)}
        </Text>
      );
    case "run.awaiting_review":
      return <Text size="sm">The result was sent to review</Text>;
    case "run.rejected":
      return <Text size="sm">The result was rejected</Text>;
    case "run.completed":
      return <Text size="sm">The run is completed</Text>;
    case "run.cancelled":
      return <Text size="sm">The run was stopped</Text>;
    default:
      return null;
  }
}

function Block({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === "") return null;
  return (
    <Code block mah={300} style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", overflowY: "auto" }}>
      {string(value)}
    </Code>
  );
}

const string = (value: unknown): string =>
  typeof value === "string" ? value : value === undefined ? "" : JSON.stringify(value, null, 2);
