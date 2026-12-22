import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useEffectEvent, useState } from "react";
import type { ResultStatus } from "./api/client";

const LOG_LINES = 500;
const RECONNECT_MS = 3000;

/** `id` is 0 for live events, which are not stored. */
export type StreamEvent = {
  id: number;
  type: string;
  agent: string | null;
  step_id: string | null;
  created_at: string | null;
  payload: Record<string, unknown>;
};

/** Follows a run until it ends. After a lost connection, events can come a second time. */
export function useEventStream(runId: number, active: boolean, receive: (event: StreamEvent) => void) {
  const client = useQueryClient();
  const [attempt, setAttempt] = useState(0);
  const onEvent = useEffectEvent(receive);

  useEffect(() => {
    if (!active) return;
    let timer: number | undefined;
    const source = new EventSource(`/api/runs/${runId}/events`);
    const reload = () => void client.invalidateQueries({ queryKey: ["runs"] });
    source.onmessage = ({ data, lastEventId }: MessageEvent<string>) => {
      const event = JSON.parse(data) as Omit<StreamEvent, "id">;
      // The browser repeats the id of the last stored event for live ones, which have no time
      onEvent({ ...event, id: event.created_at === null ? 0 : Number(lastEventId) });
    };
    source.addEventListener("end", () => {
      source.close();
      reload();
    });
    // The browser itself connects again after a lost connection, but not when the server refused.
    source.onerror = () => {
      if (source.readyState !== EventSource.CLOSED) return;
      reload();
      timer = window.setTimeout(() => setAttempt((n) => n + 1), RECONNECT_MS);
    };
    return () => {
      source.close();
      window.clearTimeout(timer);
    };
  }, [runId, active, attempt, client]);
}

type LiveRun = {
  lastId: number;
  total: number;
  done: { title: string; status: ResultStatus }[];
  log: string[];
};
type TestPayload = { total?: number; title?: string; status?: ResultStatus; text?: string };

/** What happens in an active test run. The results are loaded from the API when it ends. */
export function useRunEvents(runId: number, active: boolean): LiveRun {
  const client = useQueryClient();
  const [live, setLive] = useState<LiveRun>({ lastId: 0, total: 0, done: [], log: [] });
  useEventStream(runId, active, (event) => {
    setLive((before) => add(before, event));
    // it is not waiting any more
    if (event.type === "tests.begin") void client.invalidateQueries({ queryKey: ["runs"] });
  });
  return live;
}

function add(live: LiveRun, { id, type, payload: data }: StreamEvent): LiveRun {
  const payload: TestPayload = data;
  if (id <= live.lastId) return live; // a new connection starts from the beginning
  const next = { ...live, lastId: id };
  if (type === "tests.begin") next.total = payload.total ?? 0;
  if (type === "test.end")
    next.done = [...live.done, { title: payload.title ?? "", status: payload.status ?? "not_run" }];
  if (type === "log") next.log = [...live.log, payload.text ?? ""].slice(-LOG_LINES);
  return next;
}
