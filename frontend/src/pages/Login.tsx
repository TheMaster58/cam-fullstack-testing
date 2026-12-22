import { Alert, Button, Container, Paper, Stack, Text, Title } from "@mantine/core";
import { IconBrandGithub } from "@tabler/icons-react";
import { Navigate, useSearchParams } from "react-router";
import { localPath, useMe } from "../auth";

const ERRORS: Record<string, string> = {
  expired: "The login took too long or was opened in another browser. Please try again.",
  denied: "The login was cancelled on GitHub.",
  not_member: "Your GitHub account is not a member of the organization that uses this app.",
  approval_needed: "Your organization has to approve this app on GitHub first. Ask one of its owners.",
  github_unavailable: "GitHub did not answer as expected. Please try again in a moment.",
};

export function Login() {
  const { data: me } = useMe();
  const [params] = useSearchParams();
  const next = localPath(params.get("next"));
  const error = params.get("error");

  if (me) return <Navigate to={next} replace />;
  return (
    <Container size="xs" pt="18vh">
      <Paper withBorder p="xl" radius="md">
        <Stack>
          <Title order={1} size="h2">
            CAM Fullstack Testing
          </Title>
          <Text c="dimmed">Agents write tests, people review them, and the results stay in one place.</Text>
          {error && <Alert color="red">{ERRORS[error] ?? "The login did not work. Please try again."}</Alert>}
          <Button
            component="a"
            href={`/api/auth/login?${new URLSearchParams({ next })}`}
            leftSection={<IconBrandGithub size={18} aria-hidden />}
          >
            Sign in with GitHub
          </Button>
        </Stack>
      </Paper>
    </Container>
  );
}
