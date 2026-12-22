import { Anchor, Code, Table, Typography } from "@mantine/core";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const components: Components = {
  // Loading a picture from elsewhere would tell its server who reads this, and when.
  img: ({ alt }) => <em>[picture{alt ? `: ${alt}` : ""}]</em>,
  a: ({ href, children }) => (
    <Anchor href={href} target="_blank" rel="noopener noreferrer nofollow">
      {children}
    </Anchor>
  ),
  pre: ({ children }) => <pre style={{ overflowX: "auto" }}>{children}</pre>,
  code: ({ children }) => <Code>{children}</Code>,
  table: ({ children }) => (
    <Table.ScrollContainer minWidth={400}>
      <Table>{children}</Table>
    </Table.ScrollContainer>
  ),
};

/** Text of agents and people. HTML in it is left out, and so are links that would run scripts. */
export function Markdown({ text }: { text: string }) {
  return (
    <Typography style={{ overflowWrap: "anywhere" }}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components} skipHtml>
        {text}
      </ReactMarkdown>
    </Typography>
  );
}
