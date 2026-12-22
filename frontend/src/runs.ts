/** How runs and results are shown everywhere. */
import type { ResultStatus, Run, RunStatus, StepStatus } from "./api/client";

const ACTIVE: RunStatus[] = ["queued", "running", "awaiting_review"];

export const isActive = (run: Pick<Run, "status">) => ACTIVE.includes(run.status);

export const STATUS: Record<RunStatus | ResultStatus | StepStatus, { label: string; color: string }> = {
  queued: { label: "Waiting", color: "gray" },
  running: { label: "Running", color: "blue" },
  awaiting_review: { label: "In review", color: "violet" },
  passed: { label: "Passed", color: "green" },
  failed: { label: "Failed", color: "red" },
  completed: { label: "Completed", color: "green" },
  rejected: { label: "Rejected", color: "red" },
  error: { label: "Could not run", color: "orange" },
  cancelled: { label: "Stopped", color: "gray" },
  flaky: { label: "Flaky", color: "yellow" },
  skipped: { label: "Skipped", color: "gray" },
  not_run: { label: "Not run", color: "gray" },
  waiting: { label: "Not started", color: "gray" },
  in_review: { label: "In review", color: "violet" },
  merged: { label: "Approved", color: "green" },
};

const ORDER: ResultStatus[] = ["passed", "failed", "flaky", "skipped", "not_run"];

/** For example "3 passed, 1 failed". */
export const summary = (totals: Run["totals"]) =>
  ORDER.filter((status) => totals?.[status])
    .map((status) => `${totals?.[status]} ${STATUS[status].label.toLowerCase()}`)
    .join(", ");

export function duration(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  if (ms < 10_000) return `${(ms / 1000).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

export const time = (value: string) =>
  new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
