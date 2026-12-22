import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { ResultStatus } from "./api/client";

const LOG_LINES = 500;
const RECONNECT_MS = 3000;

type LiveRun = {
  lastId: number;
  total: number;
  done: { title: string; status: ResultStatus }[];
  log: string[];
};
type RunEvent = {
  type: string;
  payload: { total?: number; title?: string; status?: ResultStatus; text?: string };
};

/** What happens in an active run. The results are loaded from the API when it ends. */
export function useRunEvents(runId: number, active: boolean): LiveRun {
  const client = useQueryClient();
  const [live, setLive] = useState<LiveRun>({ lastId: 0, total: 0, done: [], log: [] });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!active) return;
    let timer: number | undefined;
    const source = new EventSource(`/api/runs/${runId}/events`);
    const reload = () => void client.invalidateQueries({ queryKey: ["runs"] });
    source.onmessage = ({ data, lastEventId }: MessageEvent<string>) => {
      const event = JSON.parse(data) as RunEvent;
      setLive((before) => add(before, Number(lastEventId), event));
      if (event.type === "tests.begin") reload(); // it is not waiting any more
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
  return live;
}

function add(live: LiveRun, id: number, { type, payload }: RunEvent): LiveRun {
  if (id <= live.lastId) return live; // a new connection starts from the beginning
  const next = { ...live, lastId: id };
  if (type === "tests.begin") next.total = payload.total ?? 0;
  if (type === "test.end")
    next.done = [...live.done, { title: payload.title ?? "", status: payload.status ?? "not_run" }];
  if (type === "log") next.log = [...live.log, payload.text ?? ""].slice(-LOG_LINES);
  return next;
}
