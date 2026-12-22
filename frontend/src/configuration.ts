/** Requests for what admins configure: agents and everything they use. */
import { type QueryClient, queryOptions } from "@tanstack/react-query";
import { api, call } from "./api/client";
import type { components } from "./api/schema";

type Schemas = components["schemas"];
export type Agent = Schemas["AgentOut"];
export type AgentIn = Required<Schemas["AgentIn"]>;
export type AgentTool = Schemas["AgentToolRef"];
export type Prompt = Schemas["PromptOut"];
export type Skill = Schemas["SkillOut"];
export type SkillIn = Schemas["SkillIn"];
export type Script = Schemas["ScriptOut"];
export type ScriptIn = Schemas["ScriptIn"];
export type McpServer = Schemas["McpServerOut"];
export type McpServerIn = Schemas["McpServerIn"];
export type Pipeline = Schemas["PipelineOut"];
export type PipelineIn = Schemas["PipelineIn"];

const list = <T>(area: string, request: () => Promise<{ data?: T }>) =>
  queryOptions({ queryKey: ["config", area], queryFn: () => call(request()) });

export const agentsQuery = list("agents", () => api.GET("/api/agents"));
export const promptsQuery = list("prompts", () => api.GET("/api/prompts"));
export const skillsQuery = list("skills", () => api.GET("/api/skills"));
export const scriptsQuery = list("scripts", () => api.GET("/api/scripts"));
export const mcpServersQuery = list("mcp-servers", () => api.GET("/api/mcp-servers"));
export const pipelinesQuery = list("pipelines", () => api.GET("/api/pipelines"));
export const toolsQuery = list("tools", () => api.GET("/api/tools"));

/** Names appear in several lists, and secrets show who uses them. */
export async function refreshLists(client: QueryClient) {
  await Promise.all([
    client.invalidateQueries({ queryKey: ["config"] }),
    client.invalidateQueries({ queryKey: ["secrets"] }),
  ]);
}

/** For a form: always loaded when its page opens, and never replaced while somebody is typing. */
const item = <T>(area: string, id: string, request: () => Promise<{ data?: T }>) =>
  queryOptions({
    queryKey: ["config-item", area, id],
    queryFn: () => call(request()),
    staleTime: Infinity,
    gcTime: 0,
  });

const at = (version: string) => ({ "If-Match": version });

export const agents = {
  one: (id: string) =>
    item("agents", id, () => api.GET("/api/agents/{agent_id}", { params: { path: { agent_id: id } } })),
  save: (body: AgentIn, row?: Agent) =>
    call(
      row
        ? api.PUT("/api/agents/{agent_id}", {
            params: { path: { agent_id: row.id }, header: at(row.updated_at) },
            body,
          })
        : api.POST("/api/agents", { body }),
    ),
  remove: (id: string) => api.DELETE("/api/agents/{agent_id}", { params: { path: { agent_id: id } } }),
};

export const prompts = {
  one: (id: string) =>
    item("prompts", id, () => api.GET("/api/prompts/{prompt_id}", { params: { path: { prompt_id: id } } })),
  create: (body: Schemas["PromptIn"]) => call(api.POST("/api/prompts", { body })),
  update: (row: Prompt, body: Schemas["PromptUpdate"]) =>
    call(
      api.PUT("/api/prompts/{prompt_id}", {
        params: { path: { prompt_id: row.id }, header: at(row.updated_at) },
        body,
      }),
    ),
  addVersion: (row: Prompt, body: Schemas["PromptVersionIn"]) =>
    call(
      api.POST("/api/prompts/{prompt_id}/versions", {
        params: { path: { prompt_id: row.id }, header: at(row.updated_at) },
        body,
      }),
    ),
  activate: (row: Prompt, versionId: string) =>
    call(
      api.POST("/api/prompts/{prompt_id}/versions/{version_id}/activate", {
        params: { path: { prompt_id: row.id, version_id: versionId } },
      }),
    ),
  remove: (id: string) => api.DELETE("/api/prompts/{prompt_id}", { params: { path: { prompt_id: id } } }),
};

export const skills = {
  one: (id: string) =>
    item("skills", id, () => api.GET("/api/skills/{skill_id}", { params: { path: { skill_id: id } } })),
  save: (body: SkillIn, row?: Skill) =>
    call(
      row
        ? api.PUT("/api/skills/{skill_id}", {
            params: { path: { skill_id: row.id }, header: at(row.updated_at) },
            body,
          })
        : api.POST("/api/skills", { body }),
    ),
  remove: (id: string) => api.DELETE("/api/skills/{skill_id}", { params: { path: { skill_id: id } } }),
};

export const scripts = {
  one: (id: string) =>
    item("scripts", id, () => api.GET("/api/scripts/{script_id}", { params: { path: { script_id: id } } })),
  save: (body: ScriptIn, row?: Script) =>
    call(
      row
        ? api.PUT("/api/scripts/{script_id}", {
            params: { path: { script_id: row.id }, header: at(row.updated_at) },
            body,
          })
        : api.POST("/api/scripts", { body }),
    ),
  remove: (id: string) => api.DELETE("/api/scripts/{script_id}", { params: { path: { script_id: id } } }),
};

export const mcpServers = {
  one: (id: string) =>
    item("mcp-servers", id, () =>
      api.GET("/api/mcp-servers/{server_id}", { params: { path: { server_id: id } } }),
    ),
  save: (body: McpServerIn, row?: McpServer) =>
    call(
      row
        ? api.PUT("/api/mcp-servers/{server_id}", {
            params: { path: { server_id: row.id }, header: at(row.updated_at) },
            body,
          })
        : api.POST("/api/mcp-servers", { body }),
    ),
  discover: (id: string) =>
    call(api.POST("/api/mcp-servers/{server_id}/discover", { params: { path: { server_id: id } } })),
  remove: (id: string) => api.DELETE("/api/mcp-servers/{server_id}", { params: { path: { server_id: id } } }),
};

export const pipelines = {
  one: (id: string) =>
    item("pipelines", id, () =>
      api.GET("/api/pipelines/{pipeline_id}", { params: { path: { pipeline_id: id } } }),
    ),
  save: (body: PipelineIn, row?: Pipeline) =>
    call(
      row
        ? api.PUT("/api/pipelines/{pipeline_id}", {
            params: { path: { pipeline_id: row.id }, header: at(row.updated_at) },
            body,
          })
        : api.POST("/api/pipelines", { body }),
    ),
  remove: (id: string) =>
    api.DELETE("/api/pipelines/{pipeline_id}", { params: { path: { pipeline_id: id } } }),
};
