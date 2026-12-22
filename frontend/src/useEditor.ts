import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { refreshLists } from "./configuration";
import { useUnsaved } from "./useUnsaved";

type Options<Row, Draft> = {
  /** Undefined for a new one. */
  row: Row | undefined;
  toDraft: (row: Row | undefined) => Draft;
  /** With several requests, call `progress` after each, so that the next attempt is based on it. */
  save: (draft: Draft, row: Row | undefined, progress: (row: Row) => void) => Promise<Row>;
  /** Of the list, such as "/agents". */
  path: string;
};

/** A form for one row: what was typed, whether it is saved, and the version that it is based on. */
export function useEditor<Row extends { id: string }, Draft extends object>(options: Options<Row, Draft>) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [row, setRow] = useState(options.row);
  const [start, setStart] = useState(() => options.toDraft(options.row));
  const [draft, setDraft] = useState(start);
  const dirty = JSON.stringify(draft) !== JSON.stringify(start);
  const { dialog, release } = useUnsaved(dirty);

  const reset = (saved: Row) => {
    const next = options.toDraft(saved);
    setRow(saved);
    setStart(next);
    setDraft(next);
  };
  const save = useMutation({
    mutationFn: () => options.save(draft, row, setRow),
    onSuccess: async (saved) => {
      reset(saved);
      release();
      void refreshLists(client);
      if (!options.row) await navigate(`${options.path}/${saved.id}`, { replace: true });
    },
  });
  return {
    row,
    setRow,
    reset,
    draft,
    dirty,
    dialog,
    save,
    change: (values: Partial<Draft>) => {
      if (save.isSuccess) save.reset(); // no longer "Saved"
      setDraft((current) => ({ ...current, ...values }));
    },
    discard: () => {
      save.reset();
      setDraft(start);
    },
  };
}

export type Editor = Pick<
  ReturnType<typeof useEditor<{ id: string }, object>>,
  "dirty" | "dialog" | "save" | "discard"
>;
