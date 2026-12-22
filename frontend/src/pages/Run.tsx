import {
  Accordion,
  Alert,
  Anchor,
  Badge,
  Button,
  Code,
  Group,
  Image,
  Loader,
  Progress,
  ScrollArea,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { api, type Result, type Run as RunType } from "../api/client";
import { includesRole, useMe } from "../auth";
import { ErrorMessage } from "../components/ErrorMessage";
import { StatusBadge } from "../components/StatusBadge";
import { historyQuery, resultsQuery, runQuery } from "../queries";
import { duration, isActive, STATUS, summary, time } from "../runs";
import { useRunEvents } from "../useRunEvents";
import { GenerateRun } from "./GenerateRun";

export function Run() {
  const id = Number(useParams().id);
  const run = useQuery(runQuery(id));
  if (run.error && !run.data) return <ErrorMessage error={run.error} onRetry={() => void run.refetch()} />;
  if (!run.data) return <Loader aria-label="Loading" />;
  return (
    <Stack>
      <Header run={run.data} />
      {run.data.error && run.data.kind === "execute" && (
        <Alert color="orange" title={STATUS.error.label}>
          <Text size="sm" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {run.data.error}
          </Text>
        </Alert>
      )}
      {run.data.kind === "generate" ? (
        <GenerateRun key={id} run={run.data} />
      ) : isActive(run.data) ? (
        <Live key={id} runId={id} />
      ) : (
        <Results key={id} runId={id} />
      )}
    </Stack>
  );
}

function Header({ run }: { run: RunType }) {
  const { data: me } = useMe();
  const client = useQueryClient();
  const stop = useMutation({
    mutationFn: () => api.POST("/api/runs/{run_id}/cancel", { params: { path: { run_id: run.id } } }),
    onSettled: () => client.invalidateQueries({ queryKey: ["runs"] }),
  });
  const testsRan = Object.values(run.totals ?? {}).some((count) => count > 0);
  return (
    <Stack gap="xs">
      <Group justify="space-between">
        <Group>
          <Title order={2}>Run #{run.id}</Title>
          <StatusBadge status={run.status} />
        </Group>
        <Group>
          {isActive(run) && me && includesRole(me, "qa") && (
            <Button
              variant="light"
              color="red"
              disabled={run.cancel_requested}
              loading={stop.isPending}
              onClick={() => stop.mutate()}
            >
              {run.cancel_requested ? "Stopping" : "Stop"}
            </Button>
          )}
          {!isActive(run) && testsRan && (
            <>
              <Anchor href={`/api/runs/${run.id}/artifacts/log.txt`} download>
                Log
              </Anchor>
              <Anchor href={`/api/runs/${run.id}/report`} target="_blank" rel="noreferrer">
                Playwright report
              </Anchor>
            </>
          )}
        </Group>
      </Group>
      <Text>
        {run.product && (
          <>
            <Anchor component={Link} to={`/products/${run.product.id}/suites`}>
              {run.product.name}
            </Anchor>
            {": "}
          </>
        )}
        {run.suite?.name} in {run.environment?.name}
      </Text>
      <Text size="sm" c="dimmed">
        Started {time(run.created_at)}
        {run.triggered_by && ` by ${run.triggered_by}`}
        {run.started_at &&
          run.finished_at &&
          `, took ${duration(Date.parse(run.finished_at) - Date.parse(run.started_at))}`}
        .{run.ref && ` Version: ${run.ref}`}
        {run.commit_sha && !run.commit_sha.startsWith(run.ref ?? "-") && (
          <>
            {" "}
            <Code>{run.commit_sha.slice(0, 8)}</Code>
          </>
        )}
      </Text>
      {testsRan && <Text>{summary(run.totals)}</Text>}
      {stop.error && <ErrorMessage error={stop.error} />}
    </Stack>
  );
}

function Live({ runId }: { runId: number }) {
  const { total, done, log } = useRunEvents(runId, true);
  return (
    <Stack>
      {total > 0 ? (
        <>
          <Text>
            {done.length} of {total} scenarios
          </Text>
          <Progress value={(100 * done.length) / total} aria-label="Finished scenarios" />
        </>
      ) : (
        <Text>The tests have not started yet.</Text>
      )}
      <Stack gap={4}>
        {[...done].reverse().map(({ title, status }, index) => (
          <Group key={done.length - index} gap="xs" wrap="nowrap">
            <StatusBadge status={status} />
            <Text size="sm">{title}</Text>
          </Group>
        ))}
      </Stack>
      {log.length > 0 && (
        <ScrollArea.Autosize mah={300}>
          <Code block>{log.join("\n")}</Code>
        </ScrollArea.Autosize>
      )}
    </Stack>
  );
}

const PRIORITY: Result["status"][] = ["failed", "flaky", "not_run", "passed", "skipped"];
const priority = (result: Result) => PRIORITY.indexOf(result.status);

function Results({ runId }: { runId: number }) {
  const results = useQuery(resultsQuery(runId));
  if (results.error) return <ErrorMessage error={results.error} onRetry={() => void results.refetch()} />;
  if (!results.data) return <Loader aria-label="Loading results" />;
  const features = Object.entries(Object.groupBy(results.data, (r) => `${r.feature_name}\n${r.feature_path}`))
    .map(([key, group = []]) => ({ key, list: group.toSorted((a, b) => priority(a) - priority(b)) }))
    .toSorted((a, b) => priority(a.list[0]!) - priority(b.list[0]!));
  return (
    <Stack>
      {features.map(({ key, list }) => (
        <section key={key}>
          <Title order={3} size="h4">
            {list[0]!.feature_name}
          </Title>
          <Text size="sm" c="dimmed">
            {list[0]!.feature_path}
          </Text>
          <Accordion
            multiple
            defaultValue={list.filter((r) => r.status === "failed").map((r) => r.id)}
            order={4}
          >
            {list.map((result) => (
              <Accordion.Item key={result.id} value={result.id}>
                <Accordion.Control>
                  <Group gap="xs">
                    <StatusBadge status={result.status} />
                    <span>{result.scenario_name}</span>
                    <Text span size="sm" c="dimmed">
                      {duration(result.duration_ms)}
                    </Text>
                  </Group>
                </Accordion.Control>
                <Accordion.Panel>
                  <Details runId={runId} result={result} />
                </Accordion.Panel>
              </Accordion.Item>
            ))}
          </Accordion>
        </section>
      ))}
    </Stack>
  );
}

function Details({ runId, result }: { runId: number; result: Result }) {
  const [history, setHistory] = useState(false);
  const address = (path: string) =>
    `/api/runs/${runId}/artifacts/${path.split("/").map(encodeURIComponent).join("/")}`;
  const images = result.attachments.filter((a) => a.content_type.startsWith("image/"));
  const files = result.attachments.filter((a) => !a.content_type.startsWith("image/"));
  return (
    <Stack gap="sm" align="flex-start">
      {result.failed_step && (
        <Text>
          Failed step: <strong>{result.failed_step}</strong>
        </Text>
      )}
      {result.error_message && (
        <Code block w="100%" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {result.error_message}
        </Code>
      )}
      {images.map((image) => (
        <a key={image.path} href={address(image.path)} download>
          <Image
            src={address(image.path)}
            alt={image.name}
            maw={640}
            style={{ border: "1px solid var(--mantine-color-default-border)" }}
          />
        </a>
      ))}
      {files.map((file) => (
        <Text key={file.path} size="sm">
          <Anchor href={address(file.path)} download>
            Download {file.name}
          </Anchor>
          {file.name === "trace" && " and open it at trace.playwright.dev to see every step in the browser."}
        </Text>
      ))}
      <Group gap="xs">
        {result.tags.map((tag) => (
          <Badge key={tag} variant="default" tt="none">
            {tag}
          </Badge>
        ))}
        {result.retries > 0 && (
          <Text size="sm">Repeated {result.retries === 1 ? "once" : `${result.retries} times`}</Text>
        )}
      </Group>
      {history ? (
        <History runId={runId} resultId={result.id} />
      ) : (
        <Button size="compact-sm" variant="default" onClick={() => setHistory(true)}>
          Show history
        </Button>
      )}
    </Stack>
  );
}

function History({ runId, resultId }: { runId: number; resultId: string }) {
  const history = useQuery(historyQuery(runId, resultId));
  if (history.error) return <ErrorMessage error={history.error} onRetry={() => void history.refetch()} />;
  if (!history.data) return <Loader size="sm" aria-label="Loading history" />;
  return (
    <Stack gap={4}>
      <Text size="sm">The last runs in this environment, the newest first:</Text>
      <Group gap={4}>
        {history.data.map((entry) => (
          <Badge
            key={entry.run_id}
            component={Link}
            to={`/runs/${entry.run_id}`}
            color={STATUS[entry.status].color}
            variant={entry.run_id === runId ? "filled" : "light"}
            tt="none"
            style={{ cursor: "pointer" }}
            aria-label={`Run #${entry.run_id}: ${STATUS[entry.status].label}`}
          >
            #{entry.run_id}
          </Badge>
        ))}
      </Group>
    </Stack>
  );
}
