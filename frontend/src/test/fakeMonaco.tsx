import type { DiffProps, EditorProps } from "../components/CodeEditor";

export const MonacoEditor = ({ label, value, onChange, readOnly }: EditorProps) => (
  <textarea
    aria-label={label}
    value={value}
    readOnly={readOnly}
    onChange={(event) => onChange(event.currentTarget.value)}
  />
);

export const MonacoDiff = ({ label, before, after }: DiffProps) => (
  <div role="figure" aria-label={label}>{`${before} → ${after}`}</div>
);
