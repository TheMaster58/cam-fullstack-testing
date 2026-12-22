import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { StepEvents } from "./components/Activity";
import { useEventStream, type StreamEvent } from "./useRunEvents";

const NONE: StepEvents = { events: [], writing: "" };

/** What the agents of a generate run do, by the id of the step. Older events come first. */
export function useStepEvents(runId: number): (stepId: string) => StepEvents {
  const client = useQueryClient();
  const [state, setState] = useState<{ lastId: number; steps: Record<string, StepEvents> }>({
    lastId: 0,
    steps: {},
  });
  const timer = useRef<number>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  useEventStream(runId, true, (event) => {
    setState((before) => {
      if (event.id && event.id <= before.lastId) return before; // it came a second time
      const { step_id } = event;
      if (!step_id) return before;
      const steps = { ...before.steps, [step_id]: add(before.steps[step_id] ?? NONE, event) };
      return { lastId: event.id || before.lastId, steps };
    });
    if (event.type.startsWith("run.") || event.type === "review.comment") {
      // Many come at once when the page opens
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(
        () => void client.invalidateQueries({ queryKey: ["runs", runId] }),
        200,
      );
    }
  });
  return (stepId) => state.steps[stepId] ?? NONE;
}

function add({ events, writing }: StepEvents, event: StreamEvent): StepEvents {
  if (event.type === "message.delta") {
    return { events, writing: writing + (event.payload.text as string) };
  }
  if (!event.id) return { events, writing };
  const answered = event.type === "message" || event.type.startsWith("run.");
  return { events: [...events, event], writing: answered ? "" : writing };
}
