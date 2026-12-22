import { Alert, Button, Group, Loader, Paper, Stack, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api, call, type Run, type Step } from "../api/client";
import { includesRole, useMe } from "../auth";
import { ErrorMessage } from "../components/ErrorMessage";
import { StatusBadge } from "../components/StatusBadge";
import { stepsQuery } from "../queries";
import { isActive } from "../runs";
import { useStepEvents } from "../useStepEvents";
import { StepView } from "./StepView";

/** A run in which agents write tests: its steps, and the one that is looked at. */
export function GenerateRun({ run }: { run: Run }) {
  const [search] = useSearchParams();
  const steps = useQuery(stepsQuery(run.id, isActive(run)));
  const events = useStepEvents(run.id);
  if (steps.error && !steps.data)
    return <ErrorMessage error={steps.error} onRetry={() => void steps.refetch()} />;
  if (!steps.data) return <Loader aria-label="Loading steps" />;
  const list = steps.data;
  const chosen = list.find((step) => String(step.position) === search.get("step")) ?? newest(list);
  if (!chosen) return <Text>This run has no steps.</Text>;
  return (
    <Stack>
      {run.status === "completed" && <Completed run={run} commit={list.at(-1)?.merge_sha} />}
      <Group component="nav" aria-label="Steps" align="stretch">
        {list.map((step) => (
          <Paper
            key={step.id}
            component={Link}
            to={`?step=${step.position}`}
            aria-current={step === chosen ? "step" : undefined}
            withBorder
            p="sm"
            flex="1 1 180px"
            c="inherit"
            td="none"
            style={step === chosen ? { borderColor: "var(--mantine-primary-color-filled)" } : undefined}
          >
            <Stack gap={4} align="flex-start">
              <Text size="sm" fw={600}>
                {step.position}. {step.agent_name}
              </Text>
              <StatusBadge status={step.status} />
            </Stack>
          </Paper>
        ))}
      </Group>
      <StepView key={chosen.id} run={run} step={chosen} steps={list} activity={events(chosen.id)} />
    </Stack>
  );
}

/** Where the run is now. */
const newest = (steps: Step[]) =>
  steps.findLast((step) => step.status !== "waiting" && step.status !== "cancelled") ?? steps[0];

function Completed({ run, commit }: { run: Run; commit?: string | null }) {
  const { data: me } = useMe();
  const client = useQueryClient();
  const navigate = useNavigate();
  const start = useMutation({
    mutationFn: ({ suite, environment }: { suite: string; environment: string }) =>
      call(
        api.POST("/api/suites/{suite_id}/runs", {
          params: { path: { suite_id: suite } },
          body: { environment_id: environment, ref: commit },
        }),
      ),
    onSuccess: async (started) => {
      void client.invalidateQueries({ queryKey: ["runs"] });
      await navigate(`/runs/${started.id}`);
    },
  });
  const { suite, environment } = run;
  return (
    <Alert color="green" title="All steps are approved, and the tests are on the main branch">
      {suite && environment && me && includesRole(me, "qa") && (
        <Stack align="flex-start">
          <Button
            loading={start.isPending}
            onClick={() => start.mutate({ suite: suite.id, environment: environment.id })}
          >
            Run tests now
          </Button>
          {start.error && <ErrorMessage error={start.error} />}
        </Stack>
      )}
    </Alert>
  );
}
