# CAM Fullstack Testing: Design Plan

CAM Fullstack Testing is a platform where **AI agents write Playwright tests in BDD format (playwright-bdd)** for every product line in the organization. A QA engineer **reviews each agent's output as a GitLab merge request** before the next agent runs. CAM Fullstack Testing then **runs the tests** (API and UI) against configurable environments and **stores the results**.

- **Agents:** run on the GitHub Copilot SDK with the signed-in user's GitHub identity. Their configuration (agents, sub-agents, prompts, tools, skills, MCP servers, scripts) comes from **CAM** ([CAM design](https://github.com/TheMaster58/cam/blob/main/PLAN.md)).
- **Test code and every agent output:** stored in a separate GitLab repository, **`cam-fullstack-testing-artifacts`** (§6).
- **GitLab setup for local development and for moving to enterprise GitLab:** [docs/GITLAB_SETUP.md](docs/GITLAB_SETUP.md).

---

## 1. Responsibilities

| CAM Fullstack Testing owns | Comes from CAM |
|---|---|
| GitHub OAuth SSO, sessions, roles | Agent, prompt, skill, MCP, script and pipeline models + migrations |
| Products, services, **environments** (dev/QA/UAT/…), suites | Secrets encryption (also used for environment credentials) |
| **Git integration**: artifacts repo, one MR per agent step, review and merge gate | Step-by-step pipeline execution (`run_step`, `requires_approval`, `feedback`) |
| Playwright execution, results, execution artifacts | Per-step `changed_files`, event streaming, cancellation |
| Redis token cache for APIs under test | Prompt versioning, MCP discovery |
| Domain tools `call_api`, `run_playwright`; FastAPI + React UI | |

---

## 2. Two kinds of runs

| Run kind | What happens | Output |
|---|---|---|
| **Generate** | An agent pipeline writes or updates `.feature` files, step definitions, test plans and notes. **Every step ends with an MR** in `cam-fullstack-testing-artifacts`. The next step starts **only after that MR is merged**. | Merged test code + per-step agent outputs in GitLab |
| **Execute** | Playwright runs the tests from a commit of `cam-fullstack-testing-artifacts` (default: the latest `main`) against a chosen **environment**. No LLM is involved. | Per-scenario results in Postgres + reports, traces and screenshots on the artifacts volume |

---

## 3. Architecture

```mermaid
flowchart LR
    UI[React SPA] -->|REST + SSE| API[FastAPI]
    API --> PG[(Postgres)]
    API --> R[(Redis)]
    GL[GitLab<br/>cam-fullstack-testing-artifacts] -->|MR webhooks| API
    API -->|MR API: diff, notes, merge| GL
    WA[worker-agents] -->|clone / push branch / open MR| GL
    WA -->|cam.run_step| SDK[Copilot SDK]
    SDK --> MCP[Playwright MCP]
    SDK --> T[call_api / run_playwright]
    WT[worker-tests] -->|clone @ sha| GL
    WT --> PW[Playwright]
    T --> PW
    PW -->|token fixture| API
    PW --> SUT[Apps & APIs under test<br/>dev / QA / UAT ...]
    WA & WT --> R & PG
    WT --> FS[(Execution artifacts volume)]
```

- **API (FastAPI):** auth, configuration, starts runs, review actions, GitLab webhook, SSE, internal token endpoint, artifact serving.
- **One worker image** (`mcr.microsoft.com/playwright` + Python + git + the scaffold's `node_modules`). It runs as two services:
  - `worker-agents`: takes `generate` jobs, which run **one pipeline step per job**.
  - `worker-tests`: takes `execute` jobs.
- **Job queue:** a `jobs` table in Postgres (`FOR UPDATE SKIP LOCKED`). A job is created in the same transaction as the state change that needs it, so a run can never wait for a job that was lost. Redis holds only sessions, cached tokens and live events.
- **Repo cache:** each worker keeps a bare mirror of `cam-fullstack-testing-artifacts` (`/data/repo-cache`). For each job it runs `git fetch`, then `git worktree add <workdir> <sha>`, so jobs never do a full clone.
- **Git provider layer** (`app/git_host/`): a small `GitHost` interface with a `GitLabHost` implementation and an in-memory `FakeGitHost` for automated tests. Nothing else in the app calls GitLab directly, which makes the move to enterprise GitLab a configuration change (see the GitLab setup doc).

---

## 4. CAM Fullstack Testing repo layout

One Git repo (monorepo) with a `backend` and a `frontend` folder. Each has its own dependencies, tests and Docker image.
```
cam-fullstack-testing/
├── docker-compose.yml              # postgres, redis, api, worker-agents, worker-tests, web
│                                   # + profile "gitlab": local GitLab CE for development
├── deploy/                         # for a server: HTTPS (Caddy), published images, backup and restore
├── .github/workflows/              # ci.yml: tests; release.yml: publishes the images of a tag v*
├── docs/                           # INSTALL.md, USER_GUIDE.md, ADMIN_GUIDE.md
│   └── GITLAB_SETUP.md             # local GitLab CE setup + moving to enterprise GitLab
├── backend/
│   ├── pyproject.toml  uv.lock     # fastapi, redis, httpx, copilot-agent-manager @ git+...
│   ├── Dockerfile                  # targets: api, worker
│   ├── alembic.ini  migrations/
│   ├── artifacts_template/         # initial contents of cam-fullstack-testing-artifacts (pushed by the bootstrap script)
│   ├── app/
│   │   ├── main.py, config.py, db.py, models.py
│   │   ├── auth/                   # GitHub OAuth, sessions, roles
│   │   ├── git_host/               # base.py, gitlab.py, fake.py, repo.py (local git)
│   │   ├── routers/                # one file per area of §13
│   │   ├── jobs.py, worker.py      # job table and worker loop
│   │   ├── orchestrator.py         # generate-run state machine (§7)
│   │   ├── generate.py, execute.py # what the two kinds of job do
│   │   ├── playwright_runner.py, tokens.py, tools.py, events.py
│   │   └── scripts/                # bootstrap_artifacts_repo, seed, openapi
│   └── tests/
└── frontend/
    ├── package.json  Dockerfile  nginx.conf
    └── src/                        # api/ (generated types), components/, pages/
```

**`GitHost` interface** (all that the rest of the app needs):
```python
class GitHost(Protocol):
    remote: Remote                                   # address and token for git
    async def open_mr(self, source_branch, target_branch, title, description, labels) -> MR
    async def get_mr(self, iid) -> MR                # state: opened|merged|closed, merge_sha, web_url, has_conflicts
    async def mr_diff(self, iid) -> list[FileDiff]
    async def mr_discussions(self, iid) -> list[Note] # unresolved comments, used as feedback
    async def comment(self, iid, body) -> None
    async def merge(self, iid, message, sha) -> MR   # fails if the branch moved since the reviewer looked
    async def set_draft(self, iid, draft) -> None    # drafts cannot be merged
    async def ask_reviewer(self, iid, username) -> bool # False: there is nobody with this name
    async def close(self, iid) -> None
    async def rebase(self, iid) -> None
    async def delete_branch(self, name) -> None
    def verify_webhook(self, headers, body) -> WebhookEvent | None
```

---

## 5. Environments, products and services

Environments are **configured in the CAM Fullstack Testing UI**. The same environments apply to API testing and to UI testing.

```mermaid
erDiagram
    environments ||--o{ service_environments : "configured in"
    products ||--o{ services : has
    services ||--o{ service_environments : "per environment"
    products ||--o{ test_suites : has
```

| Table | Purpose |
|---|---|
| `environments` | Global list: `id, slug (dev, qa, uat, …), name, sort_order, is_production (blocks destructive suites), color`. Admins add, rename and reorder them in the UI |
| `products` | `id, slug (folder name in the artifacts repo), name, description` |
| `services` | What a product's tests talk to: `id, product_id, name (used in Gherkin, e.g. "orders-api" or "web"), kind (api\|web)` |
| `service_environments` | One row per service × environment: `base_url, auth_type (none\|client_credentials\|static_bearer\|ui_login), token_url, client_id, client_secret_ref → cam_secrets, scope, token_ttl_override_s, env jsonb ({VAR: "${secret:X}"\|literal}, e.g. UI_USER / UI_PASSWORD), enabled` |

**In the UI:** an *Environments* page manages the global list. A product's *Services* tab shows a grid of **services × environments**, where each cell holds the URL, auth settings and credentials (picked from secrets) plus a *Test connection* button.

**At run time:** the user picks an environment (the suite has a default). CAM Fullstack Testing resolves every service of the product for that environment and passes the result to Playwright as `CFT_ENV` and `services.json` (names → base URLs, with no secrets). Gherkin stays environment-independent:
`Given I am authenticated to "orders-api"` resolves to the orders-api URL and token **of the selected environment**. Generate runs also take an environment, which the agents use when exploring the app or API (default `qa`). Production environments are not allowed there.

---

## 6. The `cam-fullstack-testing-artifacts` GitLab repository

This repo holds all **test code** and **every agent's output**. It is also a working Playwright-BDD project: `npm ci && PRODUCT=orders CFT_ENV=qa npx bddgen && npx playwright test` works from a checkout, which makes local debugging and a future CI job possible.

```
cam-fullstack-testing-artifacts/
├── README.md                              # what this repo is; never edit test code without an MR
├── CODEOWNERS                             # optional: QA owners per products/<slug>/
├── .gitlab/
│   └── merge_request_templates/
│       └── agent-step.md                  # template CAM Fullstack Testing fills for every agent MR
├── package.json  package-lock.json        # @playwright/test, playwright-bdd (pinned)
├── playwright.config.ts                   # defineBddConfig; reads PRODUCT and CFT_ENV
├── tsconfig.json
├── common/                                # shared framework; changed only by humans (CODEOWNERS)
│   ├── fixtures.ts                        # services.json loader, authed API context, UI login
│   └── steps/
│       ├── api.steps.ts                   # status / fields / values / save-and-reuse steps
│       └── ui.steps.ts
└── products/
    └── <product-slug>/                    # e.g. orders
        ├── README.md                      # product notes kept by the agents (areas, conventions)
        ├── features/
        │   ├── api/<area>/*.feature       # @api
        │   └── ui/<area>/*.feature        # @ui
        ├── steps/*.steps.ts               # product-specific steps
        ├── test-data/*.json               # payloads and fixtures used by steps
        └── runs/                          # agent outputs, one folder per generate run
            └── 2026-12-21_r142_orders-smoke/
                ├── run.yaml               # run id, suite, environment, triggered_by, pipeline,
                │                          # input, link to CAM Fullstack Testing
                ├── 01-test-planner/
                │   ├── step.yaml          # agent, prompt version ids, attempt, MR link, reviewer
                │   ├── output.md          # agent's final message
                │   └── test-plan.md       # files the agent produced in its output folder
                ├── 02-bdd-writer/
                │   ├── step.yaml
                │   ├── output.md
                │   └── playwright-summary.json   # last run_playwright result
                └── 03-test-reviewer/
                    ├── step.yaml
                    └── output.md
```

**Rules that CAM Fullstack Testing enforces before pushing a step**
- An agent may change only `products/<its product>/**` (test code and `test-data/`) and its own folder `products/<slug>/runs/<run>/<NN-step>/`. Anything else (`common/`, other products, `package.json`) makes the step fail with a clear error, and the agent is told why in the re-run feedback.
- If a rule is broken, changes outside of these folders are undone and the agent gets one attempt to correct the rest. Then the step fails.
- `npx bddgen` must succeed on the result (Gherkin and step wiring are valid) before the MR is opened.
- No secrets: the diff is scanned for known secret values and token-like patterns. If any are found, the step fails.

**What does not go into Git:** execution outputs (HTML reports, traces, videos, screenshots) are large binaries that change on every run. They stay on the artifacts volume with results in Postgres (§9). A generate step's `playwright-summary.json` is small text and is committed.

**Branches and MRs**
- Step branch: `cam-fullstack-testing/r<run_id>/<NN>-<agent>`, created from the **current `main`**, which already contains the merged output of the previous step.
- MR title: `[CAM Fullstack Testing] orders-smoke · step 2/3 bdd-writer · run #142`. Labels: `cam-fullstack-testing`, `product::orders`, `step::bdd-writer`.
- The MR description comes from `agent-step.md`: agent summary (`output.md`), changed files, `bddgen` and `run_playwright` results, prompt versions, environment, a link to the step in CAM Fullstack Testing, and *how to review* instructions.
- A re-run after feedback **adds a commit to the same branch**: the agent continues from its earlier work and the reviewer's edits, and the MR, its discussion and its review history stay in one place. Only *Re-run on latest main* starts over and force-pushes.
- `main` is protected: no direct pushes and merges only through MRs. Execute runs always use a commit on `main`.

---

## 7. Generate run: a human review gate after every agent

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: worker picks step N
    running --> in_review: changes pushed + MR opened
    running --> step_failed: agent error / rule violation / bddgen fails
    queued --> cancelled
    running --> cancelled
    in_review --> cancelled: the MR is closed
    step_failed --> queued: user re-runs (optional feedback)
    in_review --> queued: "Request changes" (feedback) → re-run step N, same MR
    in_review --> merged: MR merged (CAM Fullstack Testing or GitLab UI)
    merged --> queued: next step N+1
    merged --> completed: last step
    in_review --> rejected: MR closed / "Reject"
    rejected --> [*]
    cancelled --> [*]
    completed --> [*]
```

**Step job (`run_generate_step(run_id, position)`)**
1. Fetch the mirror and create a worktree at `origin/main`, on a new step branch. For a re-run with feedback, use the existing step branch instead, so the agent improves its earlier work.
2. Call `cam.run_step(...)` with `input` = suite spec + user instructions, `previous_output` = the previous step's `output.md`, `feedback` (for a re-run), the environment, and the run's `extras`.
3. Write `run.yaml`, `step.yaml` and `output.md` into the step folder, then apply the rules in §6.
4. Commit as **CAM Fullstack Testing Bot** (with a `Triggered-by: <github login>` trailer), push the branch, then open or update the MR. While a re-run is in progress the MR is a **draft**, so nobody can merge it in GitLab by mistake.
5. Set step `in_review` and the run `awaiting_review`, and notify the triggering user (in-app; email or Slack later).

The worker is **not blocked** while a review is pending. Review can take hours, so the run state lives only in Postgres and the step job ends after pushing.

**Reviewing in CAM Fullstack Testing** (step view):
- What the reviewer sees:
  - the agent's output (`output.md`, rendered)
  - the full event timeline (messages, tool calls, `run_playwright` results)
  - the MR diff (from `GitHost.mr_diff`)
  - comments from GitLab and from CAM Fullstack Testing, side by side
- What the reviewer can do:
  - **Comment:** posted as a note on the MR.
  - **Approve & merge:** CAM Fullstack Testing merges exactly the commit the reviewer saw, with the bot token. The merge message records `Reviewed-by: <github login> (via CAM Fullstack Testing)`.
  - **Request changes:** feedback text, plus optionally the unresolved MR discussions, is posted to the MR, and step N is re-run with `feedback`.
  - **Edit directly:** a small Monaco editor commits a fix to the same branch, which is useful for small tweaks. The commit author is the bot, with a `Co-authored-by` trailer for the reviewer's GitHub login.
  - **Reject:** closes the MR and stops the run.

**Reviewing in GitLab:** the reviewer opens the MR link and reviews and merges there as usual.
- **Webhook** `POST /api/webhooks/gitlab` (verified with `X-Gitlab-Token`): merge request events with `action=merge` advance the run; `action=close` marks it rejected.
- A **poller** (in `worker-agents`, every 60s) checks every open CAM Fullstack Testing MR as a fallback for when webhooks cannot reach CAM Fullstack Testing (a common situation with enterprise GitLab). Both paths use the same idempotent `orchestrator.on_mr_state(...)`.
- To request changes from GitLab: leave comments on the MR and click **Re-run with MR comments** in CAM Fullstack Testing. It collects the unresolved discussions as `feedback`.

**After a merge:** step N+1 is queued automatically. If step N was the last step, the run is `completed`, and the user can choose **Run tests now** (an execute run at the merge SHA in the chosen environment).

**Conflicts:** if `main` has moved and the MR conflicts (because two runs touched the same files), the step view shows it with two options: **Rebase** (GitLab rebase API) or **Re-run on latest main**.

**Gate configuration:** the gate is CAM's `requires_approval` flag for each pipeline step. CAM Fullstack Testing's seed pipelines set it on every step, as requested. An admin can turn it off for a step, for example a formatting step, and that step then shares the next step's MR: the same job runs both steps on one branch. The last step always ends with an MR.

---

## 8. Test code: API and UI tests

**API tests** use a shared step library in `common/steps/api.steps.ts`, so agents write consistent Gherkin and add new step code only when nothing fits:

```gherkin
@api @orders @smoke
Feature: Orders API

  Background:
    Given I am authenticated to "orders-api"

  Scenario: Create order returns 201 with required fields
    When I send a POST request to "/v1/orders" with JSON body:
      """
      { "sku": "ABC-1", "quantity": 2 }
      """
    Then the response status should be 201
    And the response body should contain fields:
      | id | status | createdAt | items[0].sku |
    And the response field "status" should equal "CREATED"
    And the response field "items[0].quantity" should equal 2

  Scenario: Missing token is rejected
    Given I am not authenticated
    When I send a GET request to "/v1/orders"
    Then the response status should be 401

  Scenario: Invalid payload returns 400
    When I send a POST request to "/v1/orders" with JSON body:
      """
      { "quantity": -1 }
      """
    Then the response status should be 400
    And the response field "error.code" should equal "VALIDATION_ERROR"
```

| Common step | Checks |
|---|---|
| `Given I am authenticated to {service}` / `Given I am not authenticated` | Chooses the API context with or without a bearer token for the selected environment |
| `When I send a {METHOD} request to {path}` (+ `with JSON body:` / `with query:` / `with headers:`) | Sends the request with `fetch`. Playwright's `APIRequestContext` would write the token into traces and error messages |
| `Then the response status should be {int}` | Status code |
| `Then the response body should contain fields:` | Every listed path exists |
| `Then the response field {path} should equal {value}` / `should match {regex}` | Field value |
| `When I save the response field {path} as {var}` | Chains requests |

**UI tests** (`@ui`) use product step files built on role, label and test-ID locators. The `web` service's URL and login credentials come from the selected environment. The product's `login.ts` signs in once per run, before the tests start and outside of their traces, because Playwright records everything a test types. Scenarios tagged `@signed-out` start without that session. While writing steps, the agent explores the live app through the **Playwright MCP server**.

**Playwright config:** `features: products/${PRODUCT}/features/**/*.feature`, `steps: [common/**/*.ts, products/${PRODUCT}/steps/**/*.ts]`. Projects: `ui` (`@ui`, Chromium) and `api` (everything else, so that a scenario without a tag is not left out silently). Reporters: `json`, `html` and `junit`, plus a small line reporter that emits progress events. Settings: `trace: retain-on-failure`, `screenshot: only-on-failure`, `retries: 1`.

**Seed pipeline `bdd-test-writer`** (every step has `requires_approval`):
| Step | Agent | Main tools / skills |
|---|---|---|
| 1 | `test-planner`: writes `test-plan.md` (scenarios, tags, data) | builtin file tools; skill `bdd-style-guide` |
| 2 | `bdd-writer`: writes features, steps and test data; runs and fixes them | builtin file tools (no shell), `call_api`, Playwright MCP, `run_playwright`; skills `bdd-style-guide`, `api-steps-catalog`, `playwright-locators`; sub-agent `ui-explorer` |
| 3 | `test-reviewer`: checks quality, tags, use of common steps, assertions; makes small fixes | builtin file tools, `run_playwright` |

**Agent-written test code runs before anyone has reviewed it** (`run_playwright`). It therefore runs as a separate unprivileged user, in a copy of the worktree without Git data, with an allow-list of environment variables: no database URL, encryption key, GitLab token or GitHub token. Local MCP servers get the same treatment, because Copilot would otherwise pass them the worker's whole environment ([trial notes](docs/trial-notes.md)).

---

## 9. Execute run (Playwright runs tests and results are stored)

1. A user triggers `POST /suites/{id}/runs {environment_id, ref?}`, where `ref` defaults to `main`. CAM Fullstack Testing resolves it to a commit SHA and stores it on the run, so every result can be traced to exact test code.
2. `worker-tests` creates a worktree at that SHA, links `node_modules`, and writes `services.json`. It sets these environment variables:
   - `PRODUCT`, `CFT_ENV`
   - `CFT_API_URL`, `CFT_RUN_KEY`
   - the environment's `env` values (secrets resolved and redacted in logs)
3. It runs `bddgen --tags "<suite tags>"` and `playwright test --project <api|ui>` with a timeout, in its own process group so it can be cancelled. Progress lines become run events for the live view.
4. It parses `report.json` into `test_results` and sets the status and totals. Reports, traces, screenshots and videos go to `ARTIFACTS_DIR/{run_id}/` and are served at `/api/runs/{id}/artifacts/...`. A cron job removes them after `ARTIFACT_RETENTION_DAYS`, while result rows are kept for trends.
5. Suites marked `destructive` cannot run on an environment with `is_production = true`.

---

## 10. Authentication: GitHub OAuth SSO

**Decision:** auth lives in **CAM Fullstack Testing**, not CAM. CAM only receives a `token_provider`.

1. `GET /auth/login` redirects to GitHub `/login/oauth/authorize` with scopes `read:user user:email read:org` and a `state` value kept in Redis.
2. `GET /auth/callback` checks `state`, exchanges the code for a `gho_…` user token, reads `/user`, and checks `ALLOWED_GITHUB_ORG` membership. If no organization is configured, only `ADMIN_GITHUB_LOGINS` can sign in.
3. It upserts `users`, stores the token encrypted (CAM's Fernet key) and creates a Redis session behind an `HttpOnly; Secure; SameSite=Lax` cookie (8h sliding).
4. Roles:
   - **`admin`:** environments, services/credentials, agents and all CAM config, pipelines.
   - **`qa`:** generate, review/merge, execute.
   - **`viewer`:** read only.

**Copilot identity:** generate steps run on the **triggering user's** Copilot seat through their stored `gho_` token. A step that is re-run uses the token of whoever asked for the re-run.

**GitLab identity:** CAM Fullstack Testing talks to GitLab with **one bot token** (project access token). CAM Fullstack Testing users are GitHub identities and do not need GitLab accounts to review in CAM Fullstack Testing. Their identity goes into merge messages and commit trailers. People who review in GitLab use their own GitLab accounts. With the optional `users.gitlab_username` (page *Users*), whoever starts a run becomes the reviewer of its MRs.

---

## 11. Redis token caching for the APIs under test

`Tokens.get(service_env_id)` is the only way to get a token. There are two callers:
- the agent tool `call_api` (in-process), and
- the Playwright fixture, through the internal endpoint `GET /internal/runs/{run_id}/services/{name}/token[?refresh=1]` with `X-Run-Key`. It is reachable only on the internal network, and the key expires when the run ends.

```mermaid
sequenceDiagram
    participant F as Playwright fixture / call_api
    participant T as tokens.get_token
    participant R as Redis
    participant IdP as Token endpoint
    participant S as API under test
    F->>T: token for (service, environment)
    T->>R: GET tok:{service_env_id}:{scope}
    alt cache hit
        R-->>T: token
    else miss
        T->>R: SET lock:tok:{service_env_id}:{scope} NX EX 30
        T->>IdP: POST token_url (client_credentials)
        IdP-->>T: access_token, expires_in
        T->>R: SET tok:{service_env_id}:{scope} EX (expires_in - 60)
        T->>R: DEL lock
    end
    T-->>F: token
    F->>S: Authorization: Bearer token
    alt 401 on an authenticated call
        F->>T: refresh=1 (delete key, fetch new token once), retry once
    end
```

- Tokens are cached **per service and environment**, so QA and UAT tokens never mix. Every later run, from any user, reuses a token that is still valid.
- TTL = `expires_in − 60s` (half of the lifetime for short ones), and a lock stops parallel requests from fetching several tokens at once.
- Tokens never reach Postgres, Git, logs, reports or traces. A changed login setting or secret leads to a new token, and a refused token is renewed, so nobody has to clear the cache.

---

## 12. Data model (CAM Fullstack Testing tables)

| Table | Columns |
|---|---|
| `users` | `id, github_id, login, name, avatar_url, token_ciphertext, role, gitlab_username (nullable), last_login_at` |
| `environments`, `products`, `services`, `service_environments` | see §5 |
| `test_suites` | `id, product_id, name, slug, kind (api\|ui\|mixed), tag_expression, default_environment_id, pipeline_id → cam_pipelines, spec text, destructive bool, created_by` |
| `runs` | `id, kind (generate\|execute), suite_id, pipeline_id → cam_pipelines (generate), environment_id, triggered_by, status (queued\|running\|awaiting_review\|passed\|failed\|completed\|rejected\|error\|cancelled), commit_sha (execute), current_position (generate), runs_path (`products/<slug>/runs/<folder>`), totals jsonb, duration_ms, artifacts_path, summary, started_at, finished_at` |
| `run_steps` | `id, run_id, position, agent_name, attempt, status (queued\|running\|in_review\|merged\|failed\|rejected), branch, mr_iid, mr_url, head_sha, merge_sha, output_md, feedback, prompt_version_ids jsonb, changed_files jsonb, reviewed_by, reviewed_via (app\|gitlab), started_at, finished_at`, with `unique(run_id, position)` |
| `test_results` | `id, run_id, project, feature_path, feature_name, scenario_name, tags[], status, duration_ms, retries, failed_step, error_message, attachments jsonb` |
| `run_events` | `id, run_id, step_id (nullable), seq, type, agent, payload jsonb, created_at` |
| `jobs` | `id, kind (generate\|execute), run_id, step_id (nullable), status (queued\|running\|done\|failed\|lost), claimed_by, heartbeat_at, error, created_at` |

Test code is **not** stored in Postgres: Git is the source of truth. Postgres keeps run and step state, MR references and execution results.

---

## 13. API surface (`/api`)

| Area | Endpoints |
|---|---|
| Auth | `/auth/login`, `/auth/callback`, `/auth/logout`, `/me` |
| CAM config | `/agents`, `/prompts`, `/skills`, `/mcp-servers`, `/tools`, `/scripts`, `/secrets`, `/pipelines` (CRUD; every `PUT` replaces the whole object and needs `If-Match` with its `updated_at`), `POST /prompts/{id}/versions`, `POST /prompts/{id}/versions/{version_id}/activate`, `POST /mcp-servers/{id}/discover` |
| Environments | CRUD `/environments`, `PUT /environments/order` |
| Products & services | CRUD `/products`, `/products/{id}/services`, `PUT /services/{id}/environments/{env_id}`, `POST /services/{id}/environments/{env_id}/test`, `DELETE …/token-cache` |
| Test code (read-only, via GitLab) | `GET /products/{id}/tree?ref=`, `GET /products/{id}/file?path=&ref=` |
| Suites | CRUD `/suites`, `POST /suites/{id}/generate {environment_id, instructions}`, `POST /suites/{id}/runs {environment_id, ref?}` |
| Dashboard | `GET /dashboard`, `GET /dashboard/reviews` (steps that wait for a review, those of your own runs first) |
| Trends | `GET /trends?product_id=&environment_id=&days=` (pass rate per day, flaky and slowest scenarios) |
| Users (admin) | `GET /users`, `PUT /users/{id}/role`, `PUT /users/{id}/gitlab {username}` |
| Notifications | `GET /notifications`, `POST /notifications/read {up_to}` |
| Audit log | `GET /audit-log?before=&limit=` (admin) |
| Runs | `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/steps`, `GET /runs/{id}/events` (SSE), `POST /runs/{id}/cancel`, `GET /runs/{id}/results`, `GET /runs/{id}/results/{result_id}/history`, `GET /runs/{id}/artifacts/{path}`, `GET /runs/{id}/report` |
| Review | `GET /steps/{id}` (output, diff, discussions), `POST /steps/{id}/comment`, `POST /steps/{id}/merge {head_sha}`, `POST /steps/{id}/request-changes {feedback, include_mr_comments}`, `POST /steps/{id}/edit {path, content, base_sha}`, `POST /steps/{id}/reject`, `POST /steps/{id}/rerun {feedback, fresh}`, `POST /steps/{id}/rebase` |
| Webhooks | `POST /webhooks/gitlab` (verified with the webhook secret, no session) |
| Internal | `GET /internal/runs/{run_id}/services/{name}/token` (run key) |

---

## 14. Frontend pages
1. **Login.**
2. **Dashboard:** pass rate per product × environment, **My reviews** (steps waiting for me), latest failures.
3. **Environments** (admin): list, order, mark as production.
4. **Product:** *Services* grid (service × environment config), *Tests* (file browser of `main` from GitLab, read-only), *Suites*, *Runs*.
5. **Generate run view:** a pipeline stepper (planner → writer → reviewer) with each step's status and MR badge. Opening a step shows the agent output, event timeline, diff, comments and the review actions from §7, plus an *Open in GitLab* link.
6. **Execute run view:** environment and commit SHA, live progress, results grouped by feature, failure details, attachments, scenario history.
7. **Agent configuration pages:** agents, prompts, skills, scripts, MCP servers, secrets and pipelines (with a *requires approval* toggle per step).
8. **Trends:** pass rate per day, flaky and slowest scenarios, by product and environment.
9. **Audit log** (admin): who changed configuration, secrets (names only) and roles.

Every page has the **notifications** in its header: your runs that wait for a review, failed or are completed.

---

## 15. Configuration (env)
`DATABASE_URL`, `REDIS_URL`, `CAM_SECRET_KEY`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_OAUTH_CALLBACK_URL`, `ALLOWED_GITHUB_ORG`, `ADMIN_GITHUB_LOGINS`,
`GITLAB_URL`, `GITLAB_PROJECT` (path or id), `GITLAB_TOKEN`, `GITLAB_WEBHOOK_SECRET`, `GITLAB_DEFAULT_BRANCH=main`, `GITLAB_CA_BUNDLE` (optional), `GITLAB_WEBHOOK_URL` (empty: only polling), `GITLAB_POLL_INTERVAL_S=60`, `GIT_BOT_NAME`, `GIT_BOT_EMAIL`,
`GENERATE_CONCURRENCY`, `EXECUTE_CONCURRENCY`, `EXECUTE_TIMEOUT_S`, `DATA_DIR` (local copies, each process has its own), `ARTIFACTS_DIR` (reports, shared by API and workers), `NODE_MODULES_DIR`, `ARTIFACT_RETENTION_DAYS=30`, `MAX_ACTIVE_RUNS_PER_USER=10`, `MAX_ACTIVE_RUNS=50`, `LOG_FORMAT` (`text` or `json`), `INTERNAL_API_URL`, `FRONTEND_ORIGIN`.

---

## 16. Developing without a GitLab account

These options are covered in detail in [docs/GITLAB_SETUP.md](docs/GITLAB_SETUP.md).
- **Day-to-day development:** a local **GitLab CE** container (`docker compose --profile gitlab up`). It uses the same REST API, MR model, webhooks and project access tokens as the enterprise instance, so the code that runs locally is the code that runs in production.
- **Automated tests:** `FakeGitHost` plus a local bare repo as the remote. No GitLab is needed in CI, and the orchestrator state machine (merge, close, re-run, conflict, webhook/poller races) is fully unit-testable.
- **Contract tests:** a small `pytest -m gitlab` suite runs `GitLabHost` against the local GitLab CE container: open, comment, merge, close and webhook delivery.
- **Optional:** a free gitlab.com account also works with no code changes, for testing against GitLab SaaS.

---

## 17. Milestones
The phases, their order and their tests are in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

1. **Foundation:** compose (Postgres, Redis, local GitLab CE profile), worker image, backend skeleton, CAM from Git, migrations, GitHub OAuth, React shell.
2. **Environments + artifacts repo + execute runs:**
   - environments, products, services × environments UI
   - `bootstrap_artifacts_repo` (scaffold, common steps, MR template, protected `main`, webhook)
   - `GitHost` (GitLab + fake), repo cache/worktrees, `tokens.py` + internal endpoint, `playwright_runner`, results, artifacts
   - *Hand-written features in GitLab can be run against any environment at this point.*
3. **Configuration UI:** CAM config pages, including the *requires approval* toggle.
4. **Generate runs with MR gates:** orchestrator state machine, step job, rules check, MR creation, webhook + poller, review UI (comment / merge / request changes / edit / reject / rebase), seed pipeline and skills, `call_api`, `run_playwright`, Playwright MCP.
5. **Hardening:** cancellation, concurrency, redaction, conflict handling, notifications, retention, trends, contract tests against GitLab CE, and a rehearsal of the enterprise move (GitLab setup doc).

## 18. Open items to confirm
- Whether the org must approve the OAuth app. (Confirmed with CAM: a `gho_` token with the scopes in §10 can run Copilot sessions.)
- Enterprise GitLab: whether **project access tokens** are allowed (otherwise a service account or a group token); whether **approval rules** are enforced (*Approve & merge* then waits for people's approvals in GitLab, since the bot cannot approve its own MR; built, but not yet tried with a paid GitLab); and whether GitLab can reach CAM Fullstack Testing's webhook URL (otherwise the poller is the fallback).
- Whether a GitLab CI job in `cam-fullstack-testing-artifacts` should also run the tests on merge (the repo layout already supports it).
- Network reach from the workers to every environment, especially UAT.
