import { Center, Input, Loader } from "@mantine/core";
import { createContext, lazy, Suspense, useContext } from "react";

export type EditorProps = {
  label: string;
  value: string;
  onChange: (value: string) => void;
  language?: "markdown" | "python" | "shell" | "javascript" | "plaintext";
  readOnly?: boolean;
};
export type DiffProps = { label: string; before: string; after: string };

// The editor is large, so it is only loaded by the pages that show it.
const MonacoEditor = lazy(async () => ({ default: (await import("./monaco")).MonacoEditor }));
const MonacoDiff = lazy(async () => ({ default: (await import("./monaco")).MonacoDiff }));

const loading = (
  <Center h={360}>
    <Loader aria-label="Loading the editor" />
  </Center>
);

/** A disabled <fieldset> does not reach into the editor, so the form also says here that it is locked. */
export const Locked = createContext(false);

/** For long texts and scripts. */
export function CodeEditor(props: Omit<EditorProps, "readOnly">) {
  const readOnly = useContext(Locked);
  return (
    <div>
      <Input.Label component="div">{props.label}</Input.Label>
      <Suspense fallback={loading}>
        <MonacoEditor {...props} readOnly={readOnly} />
      </Suspense>
    </div>
  );
}

export function CodeDiff(props: DiffProps) {
  return (
    <Suspense fallback={loading}>
      <MonacoDiff {...props} />
    </Suspense>
  );
}
