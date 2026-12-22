import { Code, Grid, Loader, NavLink, ScrollArea, Stack, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { ErrorMessage } from "../components/ErrorMessage";
import { fileQuery, treeQuery } from "../queries";

type Props = { product: { id: string; slug: string } };

/** The product's folder in GitLab, to read. */
export function ProductTests({ product }: Props) {
  const [query] = useSearchParams();
  const selected = query.get("file");
  const tree = useQuery(treeQuery(product.id));
  if (tree.error) return <ErrorMessage error={tree.error} onRetry={() => void tree.refetch()} />;
  if (!tree.data) return <Loader aria-label="Loading files" />;
  if (tree.data.files.length === 0)
    return (
      <Text>
        There are no tests yet. They belong in the folder <Code>products/{product.slug}</Code> of the test
        repository in GitLab.
      </Text>
    );
  return (
    <Stack>
      <Text c="dimmed">
        What is on the branch {tree.data.ref} in GitLab now, at{" "}
        <Code>{tree.data.commit_sha.slice(0, 8)}</Code>. Changes are made there.
      </Text>
      <Grid>
        <Grid.Col span={{ base: 12, md: 4 }}>
          <Files files={tree.data.files} folder="" selected={selected} />
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 8 }}>
          {selected ? <File productId={product.id} path={selected} /> : <Text>Choose a file.</Text>}
        </Grid.Col>
      </Grid>
    </Stack>
  );
}

function Files({ files, folder, selected }: { files: string[]; folder: string; selected: string | null }) {
  const inside = files.filter((file) => file.startsWith(folder)).map((file) => file.slice(folder.length));
  const folders = [...new Set(inside.filter((f) => f.includes("/")).map((f) => f.slice(0, f.indexOf("/"))))];
  return (
    <>
      {folders.map((name) => (
        <NavLink key={name} component="button" label={name} defaultOpened childrenOffset="md">
          <Files files={files} folder={`${folder}${name}/`} selected={selected} />
        </NavLink>
      ))}
      {inside
        .filter((file) => !file.includes("/"))
        .map((name) => (
          <NavLink
            key={name}
            component={Link}
            to={`?${new URLSearchParams({ file: folder + name })}`}
            label={name}
            active={selected === folder + name}
          />
        ))}
    </>
  );
}

function File({ productId, path }: { productId: string; path: string }) {
  const file = useQuery(fileQuery(productId, path));
  if (file.error) return <ErrorMessage error={file.error} onRetry={() => void file.refetch()} />;
  if (!file.data) return <Loader aria-label="Loading file" />;
  return (
    <Stack gap="xs">
      <Text fw={600}>{path}</Text>
      {file.data.text === null ? (
        <Text>This file cannot be shown here, because it is large or not a text. Open it in GitLab.</Text>
      ) : (
        <ScrollArea>
          <Code block>{file.data.text}</Code>
        </ScrollArea>
      )}
    </Stack>
  );
}
