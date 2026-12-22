import { Button, Group, Modal, Stack } from "@mantine/core";
import type { ReactNode } from "react";
import { ErrorMessage } from "./ErrorMessage";

type Props = {
  title: string;
  /** Called with the form's fields. */
  onSubmit: (fields: FormData) => void;
  onClose: () => void;
  pending: boolean;
  error: Error | null;
  submit?: string;
  color?: string;
  /** More buttons, on the left. A `name` on a submit button is part of the fields. */
  actions?: ReactNode;
  children: ReactNode;
};

/** A form in a dialog. Render it only while it is open, so it starts fresh each time. */
export function FormDialog(props: Props) {
  const { title, onSubmit, onClose, pending, error, submit = "Save", color, actions, children } = props;
  return (
    <Modal opened onClose={onClose} title={title} size="lg" closeButtonProps={{ "aria-label": "Close" }}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const { submitter } = event.nativeEvent;
          onSubmit(new FormData(event.currentTarget, submitter));
        }}
      >
        <Stack>
          {children}
          {error && (
            <div ref={scrollHere}>
              <ErrorMessage error={error} />
            </div>
          )}
          <Group justify="space-between">
            <Group>{actions}</Group>
            <Group>
              <Button variant="default" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" color={color} loading={pending}>
                {submit}
              </Button>
            </Group>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** As a `ref`: long forms scroll to the answer when it appears. */
export const scrollHere = (element: HTMLElement | null) => element?.scrollIntoView({ block: "center" });

/** A text field, trimmed; null if it is empty or not shown. */
export function text(fields: FormData, name: string): string | null {
  const value = fields.get(name);
  return (typeof value === "string" && value.trim()) || null;
}
