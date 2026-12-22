/** Reads one "NAME=value" (or, with ":", "Name: value") per line. */
export function parseVariables(lines: string, separator: "=" | ":" = "="): Record<string, string> {
  const variables: Record<string, string> = {};
  for (const line of lines.split("\n").map((l) => l.trim())) {
    if (!line) continue;
    const split = line.indexOf(separator);
    const name = line.slice(0, Math.max(split, 0)).trim();
    if (!name)
      throw new Error(`“${line}” must look like ${separator === "=" ? "NAME=value" : "Name: value"}`);
    if (name in variables) throw new Error(`${name} is there twice`);
    variables[name] = line.slice(split + 1).trim();
  }
  return variables;
}

export const showVariables = (variables: Record<string, string> | null | undefined, separator = "=") =>
  Object.entries(variables ?? {})
    .map(([name, value]) => `${name}${separator}${value}`)
    .join("\n");
