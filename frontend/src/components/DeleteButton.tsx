import { ActionIcon, Text } from "@mantine/core";
import { IconTrash } from "@tabler/icons-react";
import { type QueryKey, useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { FormDialog } from "./FormDialog";

type Props = { name: string; request: () => Promise<unknown>; changes: QueryKey; note?: string };

/** Asks first. The server refuses if the thing is still in use; the dialog then shows by what. */
export function DeleteButton({ name, request, changes, note }: Props) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const remove = useMutation({
    mutationFn: request,
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: changes });
      setOpen(false);
    },
  });
  return (
    <>
      <ActionIcon
        variant="subtle"
        color="red"
        aria-label={`Delete ${name}`}
        onClick={() => {
          remove.reset();
          setOpen(true);
        }}
      >
        <IconTrash size={18} aria-hidden />
      </ActionIcon>
      {open && (
        <FormDialog
          title={`Delete ${name}?`}
          submit="Delete"
          color="red"
          onSubmit={() => remove.mutate()}
          onClose={() => setOpen(false)}
          pending={remove.isPending}
          error={remove.error}
        >
          <Text>{note ?? "This cannot be undone."}</Text>
        </FormDialog>
      )}
    </>
  );
}
