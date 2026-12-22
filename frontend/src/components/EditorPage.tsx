import { Alert, Anchor, Button, Grid, Group, Loader, Stack, Text, TextInput, Title } from "@mantine/core";
import { useQuery, type UseQueryOptions } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link, useParams } from "react-router";
import { ApiError } from "../api/client";
import { includesRole, useMe } from "../auth";
import type { Editor } from "../useEditor";
import { Locked } from "./CodeEditor";
import { ErrorMessage } from "./ErrorMessage";
import { scrollHere } from "./FormDialog";
import { RequireRole } from "./RequireRole";

type ItemProps<T, K extends readonly unknown[]> = {
  query: (id: string) => UseQueryOptions<T, Error, T, K>;
  /** `reload` replaces the form by what is saved now. */
  children: (row: T | undefined, reload: () => void) => ReactNode;
};

/** Loads what the address names. At ".../new" there is nothing to load. */
export function ItemPage<T, K extends readonly unknown[]>({ query, children }: ItemProps<T, K>) {
  const { id = "new" } = useParams();
  if (id === "new") return <RequireRole role="admin">{children(undefined, () => {})}</RequireRole>;
  return (
    <Item key={id} query={query(id)}>
      {children}
    </Item>
  );
}

function Item<T, K extends readonly unknown[]>(props: {
  query: UseQueryOptions<T, Error, T, K>;
  children: ItemProps<T, K>["children"];
}) {
  const item = useQuery(props.query);
  const reload = () => void item.refetch();
  if (item.data === undefined)
    return item.error ? (
      <ErrorMessage error={item.error} onRetry={reload} />
    ) : (
      <Loader aria-label="Loading" />
    );
  return (
    <Stack>
      {item.error && <ErrorMessage error={item.error} onRetry={reload} />}
      <div key={item.dataUpdatedAt}>{props.children(item.data, reload)}</div>
    </Stack>
  );
}

type Props = {
  title: string;
  list: { path: string; label: string };
  editor: Editor;
  reload: () => void;
  /** Next to the save button. */
  actions?: ReactNode;
  /** Next to the form. It stays usable for people who may not change the form. */
  aside?: ReactNode;
  children: ReactNode;
};

/** The frame of a form that fills a page. People who are not admins can only read it. */
export function EditorPage({ title, list, editor, reload, actions, aside, children }: Props) {
  const canEdit = useCanEdit();
  const { save, dirty, discard, dialog } = editor;
  const locked = !canEdit || save.isPending;
  const outdated = save.error instanceof ApiError && save.error.code === "changed";
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (dirty) save.mutate();
      }}
    >
      {dialog}
      <Stack>
        <Anchor component={Link} to={list.path} size="sm">
          {`← ${list.label}`}
        </Anchor>
        <Group justify="space-between">
          <Title order={2}>{title}</Title>
          {canEdit && (
            <Group>
              <Text size="sm" c="dimmed" role="status">
                {dirty ? "Unsaved changes" : save.isSuccess ? "Saved" : ""}
              </Text>
              {actions}
              <Button variant="default" onClick={discard} disabled={!dirty || save.isPending}>
                Discard changes
              </Button>
              <Button type="submit" disabled={!dirty} loading={save.isPending}>
                Save
              </Button>
            </Group>
          )}
        </Group>
        {save.error && (
          <div ref={scrollHere}>
            {outdated ? (
              <Alert color="yellow" title={save.error.message}>
                <Text size="sm" mb="xs">
                  Copy what you still need: loading the current version replaces what you typed.
                </Text>
                <Button size="xs" variant="light" color="yellow" onClick={reload}>
                  Load the current version
                </Button>
              </Alert>
            ) : (
              <ErrorMessage error={save.error} />
            )}
          </div>
        )}
        <Grid gap="xl">
          <Grid.Col span={{ base: 12, lg: aside ? 8 : 12 }}>
            <fieldset disabled={locked} style={{ border: 0, padding: 0, margin: 0 }}>
              <Locked value={locked}>
                <Stack>{children}</Stack>
              </Locked>
            </fieldset>
          </Grid.Col>
          {aside && <Grid.Col span={{ base: 12, lg: 4 }}>{aside}</Grid.Col>}
        </Grid>
      </Stack>
    </form>
  );
}

export function useCanEdit() {
  const { data: me } = useMe();
  return !!me && includesRole(me, "admin");
}

type FieldProps = { value: string; onChange: (value: string) => void };

export function NameField({ value, onChange, example }: FieldProps & { example: string }) {
  return (
    <TextInput
      label="Name"
      description={`Lower-case letters, digits and "-", such as ${example}.`}
      pattern="[a-z][a-z0-9\-]{0,62}"
      title='Start with a lower-case letter, then only lower-case letters, digits and "-"'
      required
      value={value}
      onChange={(event) => onChange(event.currentTarget.value)}
    />
  );
}

export function DescriptionField({
  value,
  onChange,
  hint,
  required,
}: FieldProps & { hint?: string; required?: boolean }) {
  return (
    <TextInput
      label="Description"
      description={hint}
      required={required}
      value={value}
      onChange={(event) => onChange(event.currentTarget.value)}
    />
  );
}

/** For optional fields: the server wants null instead of an empty text. */
export const orNull = (value: string) => value.trim() || null;
