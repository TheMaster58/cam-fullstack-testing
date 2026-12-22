import { ActionIcon, Badge, Box, Code, Group, Paper, ScrollArea, Stack, Text } from "@mantine/core";
import { IconPencil } from "@tabler/icons-react";
import type { FileDiff } from "../api/client";

const CHANGE: Record<FileDiff["change"], { label: string; color: string }> = {
  added: { label: "New", color: "green" },
  modified: { label: "Changed", color: "blue" },
  deleted: { label: "Deleted", color: "red" },
  renamed: { label: "Renamed", color: "gray" },
};

function background(line: string): string | undefined {
  if (line.startsWith("+")) return "var(--mantine-color-green-light)";
  if (line.startsWith("-")) return "var(--mantine-color-red-light)";
  if (line.startsWith("@@")) return "var(--mantine-color-default-hover)";
}

type Props = { files: FileDiff[]; onEdit?: (path: string) => void; disabled?: boolean };

/** Changed files. `onEdit` is missing for people who may only look. */
export function Diff({ files, onEdit, disabled }: Props) {
  if (files.length === 0) return <Text>No files were changed.</Text>;
  return (
    <Stack>
      {files.map((file) => (
        <Paper key={file.path} withBorder component="section" aria-label={file.path}>
          <Group px="sm" py={6} gap="xs" wrap="nowrap">
            <Badge color={CHANGE[file.change].color} variant="light" tt="none" style={{ flexShrink: 0 }}>
              {CHANGE[file.change].label}
            </Badge>
            <Text size="sm" ff="monospace" flex={1} style={{ overflowWrap: "anywhere" }}>
              {file.path}
            </Text>
            {onEdit && file.change !== "deleted" && !isRecord(file.path) && (
              <ActionIcon
                variant="subtle"
                aria-label={`Edit ${file.path}`}
                disabled={disabled}
                onClick={() => onEdit(file.path)}
              >
                <IconPencil size={18} aria-hidden />
              </ActionIcon>
            )}
          </Group>
          {file.text ? (
            <ScrollArea.Autosize mah={600} type="auto">
              <Code block p={0} style={{ width: "max-content", minWidth: "100%" }}>
                {file.text
                  .replace(/\n$/, "")
                  .split("\n")
                  .map((line, index) => (
                    <Box key={index} px="sm" bg={background(line)}>
                      {line || " "}
                    </Box>
                  ))}
              </Code>
            </ScrollArea.Autosize>
          ) : (
            <Text size="sm" c="dimmed" px="sm" pb="sm">
              {file.truncated ? "" : "There is no text to show."}
            </Text>
          )}
          {file.truncated && (
            <Text size="sm" c="orange" px="sm" py={6}>
              This change is too large to show completely. Look at it in GitLab.
            </Text>
          )}
        </Paper>
      ))}
    </Stack>
  );
}

/** What the app itself has written down about the run. */
const isRecord = (path: string) => /\/runs\/[^/]+\/([^/]+\/step|run)\.yaml$/.test(path);
