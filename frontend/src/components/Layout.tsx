import {
  AppShell,
  Avatar,
  Burger,
  Button,
  Center,
  Container,
  Group,
  Loader,
  Menu,
  NavLink,
  Text,
  Title,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconBook,
  IconChartLine,
  IconCode,
  IconHistory,
  IconHome,
  IconKey,
  IconLogout,
  IconMessage,
  IconPackage,
  IconPlayerPlay,
  IconPlug,
  IconRobot,
  IconServer,
  IconTimeline,
  IconUsers,
} from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, Outlet, useLocation } from "react-router";
import { api, type Role, type User } from "../api/client";
import { forgetUser, includesRole, useMe } from "../auth";
import { ErrorMessage } from "./ErrorMessage";
import { Notifications } from "./Notifications";

const PAGES: { path: string; label: string; icon: typeof IconHome; role: Role }[] = [
  { path: "/", label: "Home", icon: IconHome, role: "viewer" },
  { path: "/products", label: "Products", icon: IconPackage, role: "viewer" },
  { path: "/runs", label: "Runs", icon: IconPlayerPlay, role: "viewer" },
  { path: "/trends", label: "Trends", icon: IconChartLine, role: "viewer" },
  { path: "/environments", label: "Environments", icon: IconServer, role: "viewer" },
  { path: "/pipelines", label: "Pipelines", icon: IconTimeline, role: "viewer" },
  { path: "/agents", label: "Agents", icon: IconRobot, role: "viewer" },
  { path: "/prompts", label: "Prompts", icon: IconMessage, role: "viewer" },
  { path: "/skills", label: "Skills", icon: IconBook, role: "viewer" },
  { path: "/scripts", label: "Scripts", icon: IconCode, role: "viewer" },
  { path: "/mcp-servers", label: "MCP servers", icon: IconPlug, role: "viewer" },
  { path: "/secrets", label: "Secrets", icon: IconKey, role: "admin" },
  { path: "/users", label: "Users", icon: IconUsers, role: "admin" },
  { path: "/audit-log", label: "Audit log", icon: IconHistory, role: "admin" },
];

/** Around every page except the login page. */
export function Layout() {
  const { data: me, error, refetch } = useMe();
  const { pathname, search } = useLocation();
  const [menuOpen, menu] = useDisclosure();

  if (error) {
    return (
      <Container size="xs" pt="20vh">
        <ErrorMessage error={error} onRetry={() => void refetch()} />
      </Container>
    );
  }
  if (me === undefined) {
    return (
      <Center h="100vh">
        <Loader aria-label="Loading" />
      </Center>
    );
  }
  if (me === null) {
    const here = pathname + search;
    return (
      <Navigate to={here === "/" ? "/login" : `/login?${new URLSearchParams({ next: here })}`} replace />
    );
  }
  return (
    <AppShell
      header={{ height: 56 }}
      navbar={{ width: 220, breakpoint: "sm", collapsed: { mobile: !menuOpen } }}
      padding="lg"
    >
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between" wrap="nowrap">
          <Group wrap="nowrap">
            <Burger
              opened={menuOpen}
              onClick={menu.toggle}
              hiddenFrom="sm"
              size="sm"
              aria-label="Navigation"
            />
            <Title order={1} size="h4" lineClamp={1}>
              CAM Fullstack Testing
            </Title>
          </Group>
          <Group gap="xs" wrap="nowrap">
            <Notifications />
            <UserMenu user={me} />
          </Group>
        </Group>
      </AppShell.Header>
      <AppShell.Navbar p="xs" style={{ overflowY: "auto" }}>
        {PAGES.filter((page) => includesRole(me, page.role)).map(({ path, label, icon: Icon }) => (
          <NavLink
            key={path}
            component={Link}
            to={path}
            label={label}
            leftSection={<Icon size={18} aria-hidden />}
            active={pathname === path || (path !== "/" && pathname.startsWith(`${path}/`))}
            onClick={menu.close}
          />
        ))}
      </AppShell.Navbar>
      <AppShell.Main>
        <Outlet />
      </AppShell.Main>
    </AppShell>
  );
}

function UserMenu({ user }: { user: User }) {
  const client = useQueryClient();
  const signOut = useMutation({
    mutationFn: () => api.POST("/api/auth/logout"),
    onSuccess: () => forgetUser(client),
  });
  return (
    <Menu position="bottom-end">
      <Menu.Target>
        <Button
          variant="subtle"
          color="gray"
          leftSection={<Avatar src={user.avatar_url} size={26} alt="" />}
          loading={signOut.isPending}
          aria-label={user.name ?? user.login}
        >
          <Text span inherit truncate maw={200} visibleFrom="xs">
            {user.name ?? user.login}
          </Text>
        </Button>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Label>
          {user.login} · {user.role}
        </Menu.Label>
        {signOut.error && <Menu.Label c="red">{signOut.error.message}</Menu.Label>}
        <Menu.Item leftSection={<IconLogout size={16} aria-hidden />} onClick={() => signOut.mutate()}>
          Sign out
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}
