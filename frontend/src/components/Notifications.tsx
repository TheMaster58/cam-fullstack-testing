import { ActionIcon, Indicator, NavLink, Popover, ScrollArea, Text } from "@mantine/core";
import { IconBell } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, type Notification } from "../api/client";
import { notificationsQuery } from "../queries";
import { time } from "../runs";
import { ErrorMessage } from "./ErrorMessage";

function headline({ kind, agent, run }: Notification): string {
  if (kind === "review") return `${agent ?? "An agent"} has finished: review the result`;
  if (kind === "completed") return run.kind === "generate" ? "All steps are approved" : "All tests passed";
  return agent ? `${agent} has failed` : "Failed";
}

/** What happened to the runs that you have started. Opening the list marks it as read. */
export function Notifications() {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const { data, error } = useQuery(notificationsQuery);
  const read = useMutation({
    mutationFn: (up_to: number) => api.POST("/api/notifications/read", { body: { up_to } }),
    // The new ones stay bold until the list is loaded again
    onSuccess: () =>
      client.setQueryData(notificationsQuery.queryKey, (before) => before && { ...before, unread: 0 }),
  });
  const unread = data?.unread ?? 0;
  const newest = data?.items[0]?.id;
  const toggle = (next: boolean) => {
    setOpen(next);
    if (next && unread > 0 && newest) read.mutate(newest);
  };
  return (
    <Popover opened={open} onChange={toggle} position="bottom-end" width={340} trapFocus hideDetached={false}>
      <Popover.Target>
        <Indicator label={unread > 99 ? "99+" : unread} size={16} disabled={unread === 0} color="red">
          <ActionIcon
            variant="subtle"
            color="gray"
            size="lg"
            aria-label={unread ? `Notifications, ${unread} new` : "Notifications"}
            onClick={() => toggle(!open)}
          >
            <IconBell size={20} aria-hidden />
          </ActionIcon>
        </Indicator>
      </Popover.Target>
      <Popover.Dropdown p="xs">
        {error && !data && <ErrorMessage error={error} />}
        {data?.items.length === 0 && (
          <Text size="sm" p="xs">
            Nothing has happened to your runs in the last 30 days.
          </Text>
        )}
        {!!data?.items.length && (
          <ScrollArea.Autosize mah={420}>
            <div role="list" aria-label="Notifications">
              {data.items.map((item) => (
                <div role="listitem" key={item.id}>
                  <NavLink
                    component={Link}
                    to={`/runs/${item.run.id}${item.position ? `?step=${item.position}` : ""}`}
                    onClick={() => setOpen(false)}
                    label={headline(item)}
                    description={
                      <>
                        {[`Run #${item.run.id}`, item.run.suite?.name, item.run.environment?.name]
                          .filter(Boolean)
                          .join(" · ")}
                        <br />
                        {time(item.created_at)}
                      </>
                    }
                    fw={item.unread ? 700 : undefined}
                  />
                </div>
              ))}
            </div>
          </ScrollArea.Autosize>
        )}
      </Popover.Dropdown>
    </Popover>
  );
}
