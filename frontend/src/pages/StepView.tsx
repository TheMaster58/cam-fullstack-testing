import {
  Alert,
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  Loader,
  Paper,
  Stack,
  Tabs,
  Text,
  Textarea,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type ReviewComment, type Run, type Step, type StepDetails } from "../api/client";
import { includesRole, useMe } from "../auth";
import { Activity, type StepEvents } from "../components/Activity";
import { CodeEditor } from "../components/CodeEditor";
import { Diff } from "../components/Diff";
import { ErrorMessage } from "../components/ErrorMessage";
import { FormDialog, text } from "../components/FormDialog";
import { Markdown } from "../components/Markdown";
import { fileQuery, stepQuery } from "../queries";
import { time } from "../runs";

type Dialog =
  { kind: "changes" | "rerun" | "fresh" | "reject" } | { kind: "edit"; path: string; sha: string };
type Action = { request: () => Promise<unknown>; own?: boolean };
type Props = { run: Run; step: Step; steps: Step[]; activity: StepEvents };

/** One step: what its agent did, and what a reviewer can do about it. */
export function StepView({ run, step, steps, activity }: Props) {
  const { data: me } = useMe();
  const client = useQueryClient();
  const details = useQuery(stepQuery(step));
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [tab, setTab] = useState<string | null>(null);
  const [version, setVersion] = useState(0); // counts own changes, which need not be announced
  const act = useMutation({
    mutationFn: ({ request }: Action) => request(),
    onSuccess: () => setDialog(null),
    // Also after an error: somebody else may have decided in the meantime
    onSettled: async (_, error, { own }) => {
      await client.invalidateQueries({ queryKey: ["runs"] });
      if (own && !error) setVersion((n) => n + 1);
    },
  });
  const open = (next: Dialog) => {
    act.reset();
    setDialog(next);
  };
  const close = () => {
    act.reset();
    setDialog(null);
  };
  const canReview = !!me && includesRole(me, "qa");
  const params = { params: { path: { step_id: step.id } } };

  return (
    <Stack>
      <Explanation step={step} steps={steps} />
      {act.error && !dialog && <ErrorMessage error={act.error} />}
      {canReview && step.status === "failed" && (
        <Group>
          <Button disabled={act.isPending} onClick={() => open({ kind: "rerun" })}>
            Re-run
          </Button>
        </Group>
      )}
      {details.error && !details.data && (
        <ErrorMessage error={details.error} onRetry={() => void details.refetch()} />
      )}
      {!details.data && !details.error && <Loader aria-label="Loading the step" />}
      {details.data && (
        <Result
          key={`${step.status} ${step.attempt} ${version}`}
          latest={details.data}
          activity={activity}
          tab={tab}
          onTab={setTab}
          canReview={canReview}
          busy={act.isPending}
          onDialog={open}
          onApprove={(head_sha) =>
            act.mutate({
              request: () => api.POST("/api/steps/{step_id}/merge", { ...params, body: { head_sha } }),
            })
          }
          onRebase={() =>
            act.mutate({ own: true, request: () => api.POST("/api/steps/{step_id}/rebase", params) })
          }
        />
      )}
      {(dialog?.kind === "rerun" || dialog?.kind === "fresh") && (
        <FormDialog
          title={dialog.kind === "fresh" ? "Re-run on latest main" : `Re-run ${step.agent_name}`}
          submit="Re-run"
          pending={act.isPending}
          error={act.error}
          onClose={close}
          onSubmit={(fields) =>
            act.mutate({
              request: () =>
                api.POST("/api/steps/{step_id}/rerun", {
                  ...params,
                  body: {
                    feedback: text(fields, "feedback"),
                    fresh: fields.has("fresh") || dialog.kind === "fresh",
                  },
                }),
            })
          }
        >
          {dialog.kind === "fresh" ? (
            <Text size="sm">
              The agent starts again from the newest main branch. Its earlier work in this step, and what was
              edited since, is replaced.
            </Text>
          ) : (
            <Text size="sm">The agent continues with its earlier work, if there is any.</Text>
          )}
          <Feedback initial={step.status === "failed" ? step.feedback : null} />
          {dialog.kind === "rerun" && (
            <Checkbox
              name="fresh"
              label="Start again from the newest main branch, without the earlier work"
            />
          )}
        </FormDialog>
      )}
      {dialog?.kind === "changes" && (
        <FormDialog
          title="Request changes"
          submit="Request changes"
          pending={act.isPending}
          error={act.error}
          onClose={close}
          onSubmit={(fields) =>
            act.mutate({
              request: () =>
                api.POST("/api/steps/{step_id}/request-changes", {
                  ...params,
                  body: {
                    feedback: text(fields, "feedback") ?? "",
                    include_mr_comments: fields.has("comments"),
                  },
                }),
            })
          }
        >
          <Text size="sm">{step.agent_name} works on the same merge request again.</Text>
          <Feedback />
          {!!details.data?.comments.length && (
            <Checkbox
              name="comments"
              defaultChecked
              label={`Also send the ${count(details.data.comments.length, "comment")} of the merge request`}
              description="Without those of threads that are resolved in GitLab, and those that an earlier attempt knew."
            />
          )}
        </FormDialog>
      )}
      {dialog?.kind === "reject" && (
        <FormDialog
          title="Reject this result?"
          submit="Reject"
          color="red"
          pending={act.isPending}
          error={act.error}
          onClose={close}
          onSubmit={() => act.mutate({ request: () => api.POST("/api/steps/{step_id}/reject", params) })}
        >
          <Text>The merge request is closed and the whole run ends. This cannot be undone.</Text>
        </FormDialog>
      )}
      {dialog?.kind === "edit" && run.product && (
        <EditDialog
          product={run.product}
          path={dialog.path}
          sha={dialog.sha}
          pending={act.isPending}
          error={act.error}
          onClose={close}
          onSave={(content) =>
            act.mutate({
              own: true,
              request: () =>
                api.POST("/api/steps/{step_id}/edit", {
                  ...params,
                  body: { path: dialog.path, content, base_sha: dialog.sha },
                }),
            })
          }
        />
      )}
    </Stack>
  );
}

/** What the status means, and what happens next. */
function Explanation({ step, steps }: { step: Step; steps: Step[] }) {
  const after = steps.filter((other) => other.position > step.position);
  const next = after[0]?.agent_name;
  const last = step.requires_approval
    ? step
    : (after.find((other) => other.requires_approval) ?? steps.at(-1)!);
  const following = steps.find((other) => other.position > last.position)?.agent_name;
  const by = step.reviewed_by ? ` by ${step.reviewed_by}` : "";
  const where = step.reviewed_via === "gitlab" ? " in GitLab" : "";
  const sentence: Record<Step["status"], string> = {
    waiting: "This step starts when the one before it is approved.",
    queued: "This step waits for a free worker.",
    running: `${step.agent_name} is working. The result appears here when it is finished.`,
    in_review: following
      ? `Review the result. When you approve it, it is merged and ${following} starts.`
      : "Review the result. When you approve it, it is merged and the run is completed.",
    merged: `Approved${by}${where}.${following ? "" : " This was the last step."}`,
    failed: "The step has failed. Nothing was sent to review. Re-run it when the problem is solved.",
    rejected: `Rejected${by}${where}. The run has ended.`,
    cancelled: "This run was stopped before the step was approved.",
  };
  return (
    <Stack gap="xs">
      <Group justify="space-between">
        <Text>
          {sentence[step.status]}
          {last !== step &&
            ` It is reviewed together with ${next === last.agent_name ? next : last.agent_name}.`}
          {step.attempt > 1 && ` Attempt ${step.attempt}.`}
        </Text>
        {step.mr_url && (
          <Anchor href={step.mr_url} target="_blank" rel="noreferrer">
            Open in GitLab (!{step.mr_iid})
          </Anchor>
        )}
      </Group>
      {step.error && (
        <Alert color="orange" title="What went wrong">
          <Text size="sm" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {step.error}
          </Text>
        </Alert>
      )}
      {step.feedback && (step.status === "queued" || step.status === "running") && (
        <Paper withBorder p="sm">
          <Text size="sm" fw={600}>
            What the agent was asked to change
          </Text>
          <Markdown text={step.feedback} />
        </Paper>
      )}
    </Stack>
  );
}

type ResultProps = {
  latest: StepDetails;
  activity: StepEvents;
  tab: string | null;
  onTab: (tab: string | null) => void;
  canReview: boolean;
  busy: boolean;
  onDialog: (dialog: Dialog) => void;
  onApprove: (sha: string) => void;
  onRebase: () => void;
};

/** Keeps showing the version that the reviewer is reading until they ask for a newer one. */
function Result(props: ResultProps) {
  const { latest, activity, tab, onTab, canReview, busy, onDialog, onApprove, onRebase } = props;
  const [shown, setShown] = useState(latest);
  // Something was missing, so nobody can have reviewed it
  if (shown !== latest && shown.git_problem && !latest.git_problem) setShown(latest);

  const reviewing = canReview && latest.status === "in_review";
  const sha = shown.mr?.sha;
  const newer = !!sha && !!latest.mr && latest.mr.sha !== sha;
  const comments = latest.git_problem ? shown.comments : latest.comments;
  const problem = latest.mr?.problem;
  const hasOutput = !!shown.output_md;
  return (
    <Stack>
      {latest.git_problem && (
        <Alert color="orange" title={latest.git_problem}>
          The changes and comments may be missing or old. They are loaded again regularly.
        </Alert>
      )}
      {newer && (
        <Alert color="blue" title="There is a newer commit than the one you see">
          <Button size="xs" variant="light" disabled={!!latest.git_problem} onClick={() => setShown(latest)}>
            Show the new version
          </Button>
        </Alert>
      )}
      {latest.status === "in_review" && problem && (
        <Alert color="orange" title={`It cannot be merged now: ${problem}`}>
          {latest.mr?.has_conflicts &&
            "The main branch has changed in the same places. Re-run the step on the latest main, or solve the conflicts in GitLab."}
        </Alert>
      )}
      {reviewing && (
        <Group>
          <Button
            color="green"
            disabled={busy || !sha || newer || !!shown.git_problem || !!problem}
            onClick={() => sha && onApprove(sha)}
          >
            Approve & merge
          </Button>
          <Button variant="light" disabled={busy} onClick={() => onDialog({ kind: "changes" })}>
            Request changes
          </Button>
          <Button variant="default" disabled={busy} onClick={() => onDialog({ kind: "fresh" })}>
            Re-run on latest main
          </Button>
          <Button
            variant="default"
            disabled={busy || !!latest.mr?.has_conflicts}
            title="Puts the changes on top of the newest main branch, without the agent"
            onClick={onRebase}
          >
            Rebase
          </Button>
          <Button variant="light" color="red" disabled={busy} onClick={() => onDialog({ kind: "reject" })}>
            Reject
          </Button>
        </Group>
      )}
      <Tabs value={tab ?? (hasOutput ? "result" : "activity")} onChange={onTab} keepMounted={false}>
        <Tabs.List>
          {hasOutput && <Tabs.Tab value="result">Result</Tabs.Tab>}
          {shown.mr && <Tabs.Tab value="changes">Changes ({shown.diff.length})</Tabs.Tab>}
          {shown.mr_iid && <Tabs.Tab value="comments">Comments ({comments.length})</Tabs.Tab>}
          <Tabs.Tab value="activity">Activity</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="result" pt="md">
          <Markdown text={shown.output_md ?? ""} />
        </Tabs.Panel>
        <Tabs.Panel value="changes" pt="md">
          <Diff
            files={shown.diff}
            disabled={busy || newer}
            onEdit={reviewing && sha ? (path) => onDialog({ kind: "edit", path, sha }) : undefined}
          />
        </Tabs.Panel>
        <Tabs.Panel value="comments" pt="md">
          <Comments stepId={shown.id} comments={comments} canWrite={canReview} />
        </Tabs.Panel>
        <Tabs.Panel value="activity" pt="md">
          <Activity {...activity} />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

type CommentsProps = { stepId: string; comments: ReviewComment[]; canWrite: boolean };

function Comments({ stepId, comments, canWrite }: CommentsProps) {
  const client = useQueryClient();
  const [body, setBody] = useState("");
  const send = useMutation({
    mutationFn: () =>
      api.POST("/api/steps/{step_id}/comment", { params: { path: { step_id: stepId } }, body: { body } }),
    onSuccess: async () => {
      setBody("");
      await client.invalidateQueries({ queryKey: ["runs"] });
    },
  });
  return (
    <Stack>
      {comments.length === 0 && <Text>There are no open comments.</Text>}
      {comments.map((comment, index) => (
        <Paper key={index} withBorder p="sm">
          <Group gap="xs">
            <Text size="sm" fw={600}>
              {comment.author}
              {comment.path && (
                <Text span size="sm" c="dimmed">
                  {" "}
                  {comment.path}
                  {comment.line !== null && `, line ${comment.line}`}
                </Text>
              )}
            </Text>
            <Text size="sm" c="dimmed">
              {time(comment.created_at)}
            </Text>
            <Badge variant="default" tt="none">
              {comment.via === "gitlab" ? "GitLab" : "App"}
            </Badge>
          </Group>
          <Markdown text={comment.body} />
        </Paper>
      ))}
      {canWrite && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            send.mutate();
          }}
        >
          <Stack align="flex-start">
            <Textarea
              label="New comment"
              description="It also appears in the merge request in GitLab."
              value={body}
              onChange={(event) => setBody(event.currentTarget.value)}
              maxLength={20_000}
              autosize
              minRows={2}
              maxRows={12}
              w="100%"
            />
            {send.error && <ErrorMessage error={send.error} />}
            <Button type="submit" variant="light" loading={send.isPending} disabled={!body.trim()}>
              Comment
            </Button>
          </Stack>
        </form>
      )}
    </Stack>
  );
}

function Feedback({ initial }: { initial?: string | null }) {
  return (
    <Textarea
      name="feedback"
      label="What should change?"
      defaultValue={initial ?? ""}
      maxLength={20_000}
      autosize
      minRows={4}
      maxRows={16}
    />
  );
}

type EditProps = {
  product: { id: string; slug: string };
  path: string;
  sha: string;
  pending: boolean;
  error: Error | null;
  onClose: () => void;
  onSave: (content: string) => void;
};

function EditDialog({ product, path, sha, pending, error, onClose, onSave }: EditProps) {
  const file = useQuery({
    ...fileQuery(product.id, path.replace(`products/${product.slug}/`, ""), sha),
    staleTime: Infinity, // a commit does not change, and typing must not be interrupted
  });
  const [typed, setTyped] = useState<string | null>(null);
  const content = typed ?? file.data?.text;
  return (
    <FormDialog
      title={`Edit ${path.split("/").at(-1)}`}
      pending={pending}
      error={error ?? file.error}
      onClose={onClose}
      onSubmit={() => {
        if (typeof content === "string") onSave(content);
      }}
    >
      {file.isPending && <Loader aria-label="Loading the file" />}
      {file.data?.text === null && <Text>This file cannot be edited here. Change it in GitLab.</Text>}
      {typeof content === "string" && (
        <CodeEditor label={path} value={content} onChange={setTyped} language={language(path)} />
      )}
      <Text size="sm" c="dimmed">
        Saving adds a commit to the merge request.
      </Text>
    </FormDialog>
  );
}

const count = (n: number, what: string) => `${n} ${what}${n === 1 ? "" : "s"}`;

const language = (path: string) =>
  path.endsWith(".md") ? "markdown" : /\.(ts|js|json)$/.test(path) ? "javascript" : "plaintext";
