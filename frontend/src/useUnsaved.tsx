import { Button, Group, Modal, Text } from "@mantine/core";
import { useCallback, useEffect, useRef } from "react";
import { useBlocker } from "react-router";

/** Asks before somebody leaves a page with unsaved changes. Render `dialog`; call `release` after saving. */
export function useUnsaved(dirty: boolean) {
  const guarded = useRef(false);
  useEffect(() => {
    guarded.current = dirty;
    if (!dirty) return;
    const ask = (event: BeforeUnloadEvent) => event.preventDefault(); // the browser shows its own question
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [dirty]);
  const blocker = useBlocker(useCallback(() => guarded.current, []));
  const release = useCallback(() => {
    guarded.current = false;
  }, []);

  const dialog = blocker.state === "blocked" && (
    <Modal
      opened
      onClose={blocker.reset}
      title="Leave without saving?"
      closeButtonProps={{ "aria-label": "Close" }}
    >
      <Text mb="md">Your changes on this page will be lost.</Text>
      <Group justify="flex-end">
        <Button variant="default" onClick={blocker.reset} data-autofocus>
          Stay
        </Button>
        <Button color="red" onClick={blocker.proceed}>
          Leave without saving
        </Button>
      </Group>
    </Modal>
  );
  return { dialog, release };
}
