import { Badge } from "@mantine/core";
import type { ResultStatus, RunStatus, StepStatus } from "../api/client";
import { STATUS } from "../runs";

export function StatusBadge({ status }: { status: RunStatus | ResultStatus | StepStatus }) {
  const { label, color } = STATUS[status];
  return (
    <Badge color={color} variant="light" tt="none" style={{ flexShrink: 0 }}>
      {label}
    </Badge>
  );
}
