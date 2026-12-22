/** The Monaco editor with only the parts we need. Use it through CodeEditor.tsx, which loads it later. */
import { useComputedColorScheme } from "@mantine/core";
import { useEffect, useRef } from "react";
import * as monaco from "monaco-editor/editor/editor.api.js";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import "monaco-editor/features/bracketMatching/register.js";
import "monaco-editor/features/clipboard/register.js";
import "monaco-editor/features/codeEditor/register.js";
import "monaco-editor/features/codicon/register.js";
import "monaco-editor/features/contextmenu/register.js";
import "monaco-editor/features/cursorUndo/register.js";
import "monaco-editor/features/diffEditor/register.js";
import "monaco-editor/features/find/register.js";
import "monaco-editor/features/folding/register.js";
import "monaco-editor/features/indentation/register.js";
import "monaco-editor/features/linesOperations/register.js";
import "monaco-editor/features/multicursor/register.js";
import "monaco-editor/features/toggleTabFocusMode/register.js";
import "monaco-editor/features/wordOperations/register.js";
import "monaco-editor/languages/definitions/javascript/register.js";
import "monaco-editor/languages/definitions/markdown/register.js";
import "monaco-editor/languages/definitions/python/register.js";
import "monaco-editor/languages/definitions/shell/register.js";
import type { DiffProps, EditorProps } from "./CodeEditor";

window.MonacoEnvironment = { getWorker: () => new EditorWorker() };

const OPTIONS: monaco.editor.IEditorOptions & monaco.editor.IGlobalEditorOptions = {
  automaticLayout: true,
  minimap: { enabled: false },
  scrollBeyondLastLine: false,
  wordWrap: "on",
  scrollbar: { alwaysConsumeMouseWheel: false }, // the page goes on scrolling at the end of the text
};
const FRAME = { height: 360, border: "1px solid var(--mantine-color-default-border)" };

function useTheme() {
  const scheme = useComputedColorScheme("light");
  useEffect(() => monaco.editor.setTheme(scheme === "dark" ? "vs-dark" : "vs"), [scheme]);
}

export function MonacoEditor({ label, value, onChange, language = "markdown", readOnly }: EditorProps) {
  useTheme();
  const box = useRef<HTMLDivElement>(null);
  const editor = useRef<monaco.editor.IStandaloneCodeEditor>(null);
  const shown = useRef(""); // what the editor and the form agree on
  const replacing = useRef(false);
  const report = useRef(onChange);

  useEffect(() => {
    report.current = onChange;
  }, [onChange]);
  useEffect(() => {
    const created = monaco.editor.create(box.current!, { ...OPTIONS, value: "" });
    shown.current = "";
    created.onDidChangeModelContent(() => {
      if (replacing.current) return; // nobody typed this
      const text = created.getValue({ lineEnding: "\n", preserveBOM: false }); // also on Windows: scripts run on Linux
      shown.current = text;
      report.current(text);
    });
    editor.current = created;
    return () => {
      created.getModel()?.dispose();
      created.dispose();
    };
  }, []);
  useEffect(() => {
    const model = editor.current?.getModel();
    if (!model || value === shown.current) return;
    shown.current = value;
    replacing.current = true; // the editor may change line ends, which must not look like a change by a person
    model.setValue(value);
    replacing.current = false;
  }, [value]);
  useEffect(() => {
    editor.current?.updateOptions({ ariaLabel: label, readOnly, domReadOnly: readOnly });
    monaco.editor.setModelLanguage(editor.current!.getModel()!, language);
  }, [label, language, readOnly]);

  return <div ref={box} style={FRAME} />;
}

export function MonacoDiff({ label, before, after }: DiffProps) {
  useTheme();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const original = monaco.editor.createModel(before, "markdown");
    const modified = monaco.editor.createModel(after, "markdown");
    const diff = monaco.editor.createDiffEditor(box.current!, {
      ...OPTIONS,
      readOnly: true,
      originalEditable: false,
    });
    diff.setModel({ original, modified });
    return () => {
      diff.dispose();
      original.dispose();
      modified.dispose();
    };
  }, [before, after]);
  return <div ref={box} role="figure" aria-label={label} style={FRAME} />;
}
