import { TextInput } from "@mantine/core";

/** The server's rule for names that become folder names. */
export function SlugInput({ label = "Short name", example }: { label?: string; example: string }) {
  return (
    <TextInput
      name="slug"
      label={label}
      description={`Lower-case letters, digits and "-", such as ${example}. It cannot be changed later.`}
      pattern="[a-z][a-z0-9\-]{0,62}"
      title='Start with a lower-case letter, then only lower-case letters, digits and "-"'
      required
      data-autofocus
    />
  );
}
