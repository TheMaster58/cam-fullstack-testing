import { Alert, Button, NativeSelect, NumberInput, Switch, Textarea, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, call, type Environment, type Service, type ServiceSettings } from "../api/client";
import { secretsQuery, servicesQuery } from "../queries";
import { ErrorMessage } from "./ErrorMessage";
import { FormDialog, scrollHere, text } from "./FormDialog";

type AuthType = NonNullable<ServiceSettings["auth_type"]>;

const LOGINS: { value: AuthType; label: string }[] = [
  { value: "none", label: "None" },
  { value: "client_credentials", label: "OAuth client credentials" },
  { value: "static_bearer", label: "Fixed token" },
  { value: "ui_login", label: "Login page, with a user name and password" },
];

type Props = { productId: string; service: Service; environment: Environment; onClose: () => void };

/** How to reach one service in one environment. */
export function ServiceSettingsDialog({ productId, service, environment, onClose }: Props) {
  const client = useQueryClient();
  const settings = service.environments.find((s) => s.environment_id === environment.id);
  const [auth, setAuth] = useState<AuthType>(settings?.auth_type ?? "none");
  const secrets = useQuery(secretsQuery);
  const params = { path: { service_id: service.id, environment_id: environment.id } };
  const refresh = () => client.invalidateQueries({ queryKey: servicesQuery(productId).queryKey });

  const save = useMutation({
    mutationFn: async (fields: FormData) => {
      const body = toSettings(fields);
      await api.PUT("/api/services/{service_id}/environments/{environment_id}", { params, body });
      await refresh();
      if (!fields.has("test")) return null;
      return call(api.POST("/api/services/{service_id}/environments/{environment_id}/test", { params }));
    },
    onSuccess: (result) => {
      if (!result) onClose();
    },
  });
  const remove = useMutation({
    mutationFn: () => api.DELETE("/api/services/{service_id}/environments/{environment_id}", { params }),
    onSuccess: async () => {
      await refresh();
      onClose();
    },
  });

  return (
    <FormDialog
      title={`${service.name} in ${environment.name}`}
      onSubmit={save.mutate}
      onClose={onClose}
      pending={save.isPending}
      error={save.error ?? remove.error}
      actions={
        <>
          <Button type="submit" name="test" value="1" variant="light" disabled={save.isPending}>
            Save and test
          </Button>
          {settings && (
            <Button
              variant="subtle"
              color="red"
              onClick={() => remove.mutate()}
              loading={remove.isPending}
              disabled={save.isPending}
            >
              Remove
            </Button>
          )}
        </>
      }
    >
      <TextInput
        name="base_url"
        label="Address"
        placeholder="https://orders.qa.example.com"
        defaultValue={settings?.base_url}
        required
        data-autofocus
      />
      <NativeSelect
        label="Login"
        data={LOGINS}
        name="auth_type"
        value={auth}
        onChange={(event) => setAuth(event.currentTarget.value as AuthType)}
      />
      {auth === "client_credentials" && (
        <>
          <TextInput
            name="token_url"
            label="Token address"
            placeholder="https://login.example.com/oauth/token"
            defaultValue={settings?.token_url ?? ""}
            required
          />
          <TextInput name="client_id" label="Client ID" defaultValue={settings?.client_id ?? ""} required />
          <TextInput name="scope" label="Scope" defaultValue={settings?.scope ?? ""} />
          <NumberInput
            name="token_ttl_override_s"
            label="Token lifetime in seconds"
            description="Only if the login server does not say it."
            defaultValue={settings?.token_ttl_override_s ?? ""}
            min={1}
            allowDecimal={false}
          />
        </>
      )}
      {(auth === "client_credentials" || auth === "static_bearer") &&
        (secrets.error ? (
          <ErrorMessage error={secrets.error} onRetry={() => void secrets.refetch()} />
        ) : (
          <NativeSelect
            // The options must exist before the default value can be selected.
            key={secrets.data ? "loaded" : "loading"}
            name="auth_secret"
            label="Secret"
            description={`The ${auth === "static_bearer" ? "token" : "client secret"}. Add it on the page Secrets first.`}
            data={[{ value: "", label: "Choose a secret" }, ...(secrets.data ?? []).map((s) => s.name)]}
            defaultValue={settings?.auth_secret ?? ""}
            required
          />
        ))}
      <Textarea
        name="env"
        label="Variables for the tests"
        description={
          (auth === "ui_login" ? "Needs UI_USER and UI_PASSWORD. " : "") +
          "One NAME=value per line. For a secret: UI_PASSWORD=${secret:NAME}"
        }
        defaultValue={Object.entries(settings?.env ?? {})
          .map(([name, value]) => `${name}=${value}`)
          .join("\n")}
        autosize
        minRows={2}
      />
      <Switch name="enabled" label="Use in test runs" defaultChecked={settings?.enabled ?? true} />
      {save.data && (
        <Alert
          ref={scrollHere}
          color={save.data.ok ? "green" : "red"}
          title={save.data.ok ? "It works" : "It does not work"}
        >
          {save.data.message}
        </Alert>
      )}
    </FormDialog>
  );
}

function toSettings(fields: FormData): ServiceSettings {
  const lifetime = text(fields, "token_ttl_override_s");
  return {
    base_url: text(fields, "base_url") ?? "",
    auth_type: fields.get("auth_type") as AuthType,
    token_url: text(fields, "token_url"),
    client_id: text(fields, "client_id"),
    auth_secret: text(fields, "auth_secret"),
    scope: text(fields, "scope"),
    token_ttl_override_s: lifetime ? Number(lifetime) : null,
    env: parseVariables(text(fields, "env") ?? ""),
    enabled: fields.has("enabled"),
  };
}

function parseVariables(lines: string): Record<string, string> {
  const variables: Record<string, string> = {};
  for (const line of lines.split("\n").map((l) => l.trim())) {
    if (!line) continue;
    const split = line.indexOf("=");
    const name = line.slice(0, Math.max(split, 0)).trim();
    if (!name) throw new Error(`“${line}” must look like NAME=value`);
    if (name in variables) throw new Error(`${name} is there twice`);
    variables[name] = line.slice(split + 1).trim();
  }
  return variables;
}
