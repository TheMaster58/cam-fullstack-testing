# CAM Fullstack Testing: Implementation Plan (phase by phase)

> **For agentic workers:** implement one phase at a time with superpowers:executing-plans and superpowers:test-driven-development. Stop after each phase for the user's go-ahead.

**Goal:** the platform described in [PLAN.md](PLAN.md): agents write BDD tests, people review each step as a GitLab MR, CAM Fullstack Testing runs the tests and keeps the results.

**Approach:** one repo with a `backend` and a `frontend` folder. Each phase ends with working, tested code, a commit and a tag. Test execution (Phases 5–10) comes before agents (11–16), so CAM Fullstack Testing is already useful with hand-written tests, and Copilot usage starts only in Phase 13.

**Spec:** [PLAN.md](PLAN.md) and [docs/GITLAB_SETUP.md](docs/GITLAB_SETUP.md). `§` refers to PLAN.md.

| Phase | Result | Milestone |
|---|---|---|
| 0 ✅ | Repo tooling, and trials of the riskiest assumptions | 1 Foundation |
| 1 ✅ | Backend skeleton: settings, database, migrations, health | 1 |
| 2 ✅ | GitHub login and roles | 1 |
| 3 ✅ | Frontend shell | 1 |
| 4 ✅ | Job queue, worker, Docker images, compose | 1 |
| 5 ✅ | Environments, products and services | 2 Run tests |
| 6 ✅ | Playwright-BDD template with the common API steps | 2 |
| 7 ✅ | Git: local worktrees, GitLab, bootstrap script | 2 |
| 8 ✅ | Token cache for the APIs under test | 2 |
| 9 ✅ | Execute runs | 2 |
| 10 ✅ | Suites and run pages: **hand-written tests run from the UI** | 2 |
| 11 ✅ | Agent configuration API | 3 Configuration |
| 12 ✅ | Agent configuration pages | 3 |
| 13 ✅ | Agent tools and the seed pipeline | 4 Generate |
| 14 ✅ | Orchestrator and step job | 4 |
| 15 ✅ | Review API, webhook and poller | 4 |
| 16 ✅ | Review pages: **agents write tests, people approve them** | 4 |
| 17 ✅ | Hardening | 5 |
| 18 | Enterprise rehearsal and release (built; the checklist on the enterprise GitLab is open) | 5 |

---

## Global constraints

| Topic | Decision |
|---|---|
| Backend | Python 3.12, `uv`, FastAPI, SQLAlchemy 2 async + asyncpg, Alembic, pydantic-settings, httpx, `redis` |
| CAM | `copilot-agent-manager @ git+https://github.com/TheMaster58/cam.git@v0.1.0`. Only its public API (`cam.__all__`, `cam.testing`). Something missing is fixed in CAM and released there |
| Frontend | Node 24, React 19, TypeScript 5 (required by `openapi-typescript`), Vite, React Router, TanStack Query, **Mantine** for components |
| Tests under test | `@playwright/test`, `playwright-bdd`, `@playwright/mcp`: exact versions. The worker image tag matches the `@playwright/test` version |
| Data access | Routers and jobs own the transaction; helper functions never commit. No transaction stays open during an agent run, a test run or a network call |
| IDs | `runs.id` is a `bigint` identity (it appears as "run #142"); all other tables use UUIDs, like CAM |
| Errors | `AppError(status, code, message)` → `{"error": {"code", "message"}}`. CAM's `NotFound` → 404, `ConfigError` → 422 |
| Quality | ruff (110 columns), `mypy --strict`; ESLint, `tsc`, Vitest. Tests first |
| pytest markers | `gitlab` (local GitLab CE), `browser` (real Playwright), `live` (real Copilot). Default runs exclude `gitlab` and `live` |
| Secrets | Never in Git, logs, events, API responses or error messages. Secret fields are write-only: the API returns `is_set`, not the value |
| Commits | One or more per phase, tagged `phase-N` |

### Local development
- Postgres (5432) and Redis (6379) already run on this machine, so development uses them: databases `cam_fullstack_testing_dev` and `cam_fullstack_testing_test`. Compose brings its own and does **not** publish their ports, which avoids a clash.
- API and frontend run directly on Windows (`uv run`, `npm run dev`) for fast reloads. **Workers run in Docker**, as in production: process handling, users and shells differ on Windows.
- GitLab CE needs about 4 GB of memory; Docker has 32 GB here.

### What is needed from you
| Before phase | What |
|---|---|
| 2 | OAuth app **client secret** in `backend/.env` (`GITHUB_CLIENT_SECRET`). The client ID and the callback `http://localhost:8000/api/auth/callback` already exist |
| 2 (optional) | The organization's GitHub name. Without it, only `ADMIN_GITHUB_LOGINS` can sign in |
| 7 | Admin rights once, to add `127.0.0.1 gitlab` to the Windows hosts file |
| 13 | A little Copilot usage for live tests |
| 18 | Answers to the enterprise GitLab questions (GITLAB_SETUP.md, B1) |

---

## Review focus

Situations the design implies but that are easy to miss. Each has a test in the phase that owns it.

1. **A worker dies in the middle of a job** (restart, crash): the run must not say "running" forever. → Phase 4
2. **The branch changes between looking at a diff and pressing Approve:** the unseen commit must not be merged. → Phase 15
3. **The same merge arrives twice** (webhook and poller, or a double click): the next step must start once. → Phase 15
4. **Unreviewed test code tries to read CAM Fullstack Testing's own secrets:** it must not find them. → Phase 9
5. **The user's GitHub token was revoked while a run waited for review:** the step must fail with "sign in again", not a stack trace. → Phase 14

---

# Milestone 1: Foundation

## Phase 0: Repo tooling and trials

**Goal:** confirmed answers to the assumptions that could change the design. Trials go in `spikes/` and results in `docs/trial-notes.md`.

| # | Question | If the answer is no |
|---|---|---|
| 1 | Does Copilot start a stdio MCP server in the session's working directory, so that `--storage-state ../private/state.json` works for Playwright MCP? | Release a CAM version that sets it |
| 2 | Do `bddgen` and Playwright run in a Git worktree whose `node_modules` is a symlink? | Run `npm ci` per lockfile into a cached copy |
| 3 | In the Playwright image, can a root process start Chromium tests as `pwuser`, and is `/proc/<parent>/environ` unreadable for them? | Run tests in a separate container |
| 4 | Does the Playwright HTML report work when served with `Content-Security-Policy: sandbox allow-scripts`? | Offer it as a download only |

**Result:** all four work, two of them with small changes. See [docs/trial-notes.md](docs/trial-notes.md). The CI workflow starts in Phase 1, when there is code to check.

**Done when:** `docs/trial-notes.md` answers all four, and PLAN.md reflects any difference.

---

## Phase 1: Backend skeleton

**Goal:** the API starts, migrates its database and reports its health.

**Files:** `backend/pyproject.toml`, `.env.example`, `alembic.ini`, `migrations/`, `app/{main,config,db,models,errors}.py`, `app/routers/health.py`, `app/scripts/create_dbs.py`, `tests/conftest.py`

**Interfaces**
```python
# config.py: the only module that reads the environment
class Settings(BaseSettings): ...            # §15; refuses to start if a required value is missing
def get_settings() -> Settings
# db.py
def create_db(settings) -> Database          # .engine, .session() -> AsyncSession, .dispose()
async def migrate(database_url: str) -> None # CAM's migrations first, then CAM Fullstack Testing's
# main.py
def create_app(settings: Settings) -> FastAPI
```

**Rules**
- CAM Fullstack Testing and CAM share one database with separate version tables (`alembic_version`, `cam_alembic_version`). Autogenerate ignores `cam_*` tables, while foreign keys may point to them.
- `migrate` holds a Postgres advisory lock, so two containers starting together do not collide.
- `GET /api/health` → `{"status", "database", "redis", "migrations"}`, and 503 if any is not `ok`. It never contains connection strings.

**Tests:** a missing setting names the variable · migrating an empty database creates both sets of tables · migrating twice, and twice at once, is harmless · autogenerate finds no difference · health with Redis down gives 503 · unknown errors give a generic 500 without details.

**Done when:** `uv run uvicorn app.main:create_app --factory` serves a healthy `/api/health`, and `.github/workflows/ci.yml` runs a green `backend` job.

---

## Phase 2: GitHub login and roles

**Goal:** sign in with GitHub; every endpoint knows who is calling.

**Files:** `app/auth/{github,sessions,crypto,deps}.py`, `app/routers/auth.py`, migration `users`

**Interfaces**
```python
class GitHubOAuth:                            # httpx; tests use httpx.MockTransport
    def authorize_url(self, state: str) -> str
    async def exchange(self, code: str) -> str
    async def user(self, token: str) -> GitHubUser
    async def is_org_member(self, token: str, org: str) -> bool
class SessionStore:                           # Redis: session:<sha256 of the cookie value>
    async def create(self, user_id) -> str;  async def get(self, sid) -> UUID | None;  async def delete(self, sid)
class TokenCipher:                            # MultiFernet with CAM_SECRET_KEY
    def encrypt(self, value: str) -> str;  def decrypt(self, value: str) -> str
CurrentUser = Annotated[User, Depends(...)]   # 401
def require_role(role: Role)                  # 403; admin > qa > viewer
```

**Rules**
- `state` is single-use, lives 10 minutes in Redis and must match a cookie set by `/login`, so a login link from someone else does not work.
- Users named in `ADMIN_GITHUB_LOGINS` are `admin` at every login. New organization members start as `viewer`; admins change roles with `PUT /api/users/{id}/role`.
- Membership is checked at every login. A 403 from GitHub shows "your organization must approve this app".
- Cookie: `HttpOnly`, `SameSite=Lax`, 8 h sliding, `Secure` whenever the callback URL is `https`.
- Requests that change something must have an `Origin` equal to `FRONTEND_ORIGIN`. Exempt: the webhook (Phase 15).
- A session also ends after 24 h, because membership is checked only at login.
- A test calls every route without a login and fails if one answers. Only health, login, callback and logout are public.

**Tests:** full login with a mocked GitHub · wrong, reused or expired `state` · not a member · no organization configured: admin allowed, others refused · token stored encrypted and never returned by `/api/me` · logout ends the session · session slides and expires · role matrix · foreign `Origin` refused.

**Done when:** a real login in the browser ends with your name in `/api/me`.

---

## Phase 3: Frontend shell

**Goal:** login page, navigation, and a typed connection to the API.

**Files:** `frontend/{package.json,vite.config.ts}`, `src/{main,App}.tsx`, `src/api/{client.ts,schema.d.ts}`, `src/components/{Layout,RequireRole,ErrorMessage}.tsx`, `src/pages/{Login,Home}.tsx`, `backend/app/scripts/openapi.py`

**Rules**
- API types are generated: `npm run api` writes `openapi.json` and `schema.d.ts`. CI fails if they are out of date.
- Vite forwards `/api` to `localhost:8000`, so the browser sees one origin and the login cookie works on both ports.
- `client.ts` turns `{"error"}` responses into `ApiError(code, message)`. A 401 returns to the login page and remembers where you were.
- Navigation shows only what your role allows; the backend still decides. The first admin page is *Users*, where roles are changed.

**Tests (Vitest, Testing Library):** signed out → login page · signed in → name and navigation · viewer sees no admin entries · an API error shows its message.

**Done when:** `npm run dev` lets you sign in, see your name and sign out; CI has a green `frontend` job.

---

## Phase 4: Jobs, worker and Docker

**Goal:** `docker compose up` starts everything, and a job created by the API runs in a worker.

**Files:** `app/{jobs,worker,events}.py`, migration for `runs`, `run_steps`, `run_events`, `jobs`, `backend/Dockerfile`, `frontend/{Dockerfile,nginx.conf}`, `docker-compose.yml`

**Interfaces**
```python
# jobs.py
async def enqueue(session, kind: JobKind, run_id: int, step_id: UUID | None = None) -> Job   # caller commits
async def claim(session, kinds: list[JobKind], worker_id: str) -> Job | None                 # SKIP LOCKED
class JobContext: job: Job; cancel: asyncio.Event; db: Database
Handler = Callable[[JobContext], Awaitable[None]]
# worker.py
async def run_worker(kinds, handlers: dict[JobKind, Handler], concurrency: int, stop: asyncio.Event) -> None
# events.py
async def append_event(session, run_id, type, payload, *, step_id=None, agent=None) -> int
async def publish_live(redis, run_id, type, payload)       # text deltas: shown live, not stored
async def stream(run_id, after: int) -> AsyncIterator[RunEvent]   # stored events after `after`, then live ones
```

**Rules**
- The worker looks for jobs every second, sends a heartbeat every 5 s, and on the same beat checks `runs.cancel_requested_at` and sets `cancel`.
- A job without a heartbeat for 60 s becomes `lost` and its run or step fails with "The worker stopped". It is **not** retried automatically: agent runs cost money, and a person can press Re-run.
- On `SIGTERM` the worker takes no new jobs, cancels the running ones and records that.
- Lock order everywhere: first the run, then its jobs. Otherwise cancelling and finishing at the same moment can deadlock.
- `append_event` takes an advisory lock per run, so events become visible in order and the live view cannot skip one.
- The worker removes secret settings from `os.environ` before CAM starts, because Copilot passes its environment to every MCP server.
- Worker image: Playwright image + Python + git + the backend + pinned `@playwright/mcp` + the Copilot runtime (`python -m copilot download-runtime`). nginx serves the frontend and forwards `/api`, but not `/internal`.
- Published ports are bound to `127.0.0.1`: web `8088` (8080 is taken by Jenkins on this machine), API `8000`.

**Tests:** secret settings are gone from `os.environ` once the worker runs · two workers never get the same job · a rolled-back transaction leaves no job · **a worker killed mid-job → `lost`, run failed, message set** · cancel reaches a running handler within 10 s · a handler error marks the job failed and the worker goes on · event stream resumes from `Last-Event-ID` without gaps or repeats.

**Done when:** `docker compose up --build` shows a healthy app at `http://localhost:8088`, and a test job runs in `worker-tests`.

---

# Milestone 2: Run tests

## Phase 5: Environments, products and services

**Goal:** admins describe what is tested and where (§5).

**Files:** `app/routers/{environments,products,services,secrets}.py`, `app/environments.py`, frontend pages *Environments* and *Product → Services*

**Interfaces**
```python
async def resolve_services(session, product_id, environment_id) -> list[ResolvedService]
#   name, kind, base_url, auth_type, service_env_id; no secrets
async def resolve_env(session, secrets, product_id, environment_id) -> dict[str, str]
#   the services' `env` values with ${secret:X} filled in; two services giving one variable different values: AppError
```

**Rules**
- Slugs (`^[a-z][a-z0-9-]{0,62}$`) cannot change after creation, because they are folder names in Git.
- Credentials are CAM secrets, chosen by name. The secrets page creates, replaces and deletes them, and never shows a value. A secret in use cannot be deleted; the message lists its users.
- *Test connection*: fetches a token if the service uses one, then requests `base_url`. It shows the status or a short reason, never the token or the response body.
- An environment that has runs cannot be deleted, because results must stay traceable. (Until runs have an `environment_id`, only services keep it.)

**Tests:** CRUD with roles · slug rules · order · resolving with a disabled or missing service names it · conflicting variables · no endpoint ever returns a secret value · connection test: ok, wrong credentials, unreachable, timeout.

**Done when:** the services × environments grid works in the browser with a real service.

---

## Phase 6: Playwright-BDD template

**Goal:** the project that `cam-fullstack-testing-artifacts` starts with (§6, §8). It runs on its own, without CAM Fullstack Testing.

**Files:** everything in `backend/artifacts_template/`, including `common/{fixtures,token}.ts`, `common/steps/{api,ui}.steps.ts`, `common/progress-reporter.ts`, `products/example/`

**Interfaces to CAM Fullstack Testing**
```
in:   PRODUCT, CFT_ENV, CFT_SERVICES (path of services.json), CFT_OUTPUT_DIR,
      CFT_API_URL + CFT_RUN_KEY + CFT_RUN_ID (tokens), the environment's variables
out:  report.json, junit.xml, html/, attachments in CFT_OUTPUT_DIR;
      progress lines on stdout: ::cft::{"type":"test.end","title":...,"status":...}
```

**Rules**
- All common steps from §8, with JSON paths such as `items[0].sku`. Saved values are used as `{var}` in paths and bodies.
- Failure messages show expected and actual values, and never the `Authorization` header.
- Token fixture: CAM Fullstack Testing's endpoint if a run key is set, otherwise the variable `TOKEN_<SERVICE>` for local debugging. The endpoint answers `{"token": "..."}`, with `null` if the service needs none. After a 401 it refreshes the token once and repeats the request once.
- UI login: a product may provide `products/<slug>/login.ts` exporting `login(page, {user, password})`. It runs once per run, before the tests, so that the password is not recorded in reports. All `@ui` scenarios reuse the session, except those tagged `@signed-out`.

**Tests (`browser`):** the template runs against a small test server (`tests/fixtures/sut.py`): each common step passing **and** failing, token refresh, UI login, `bddgen` rejecting an undefined step.

**Done when:** `npm ci && npx bddgen && npx playwright test` passes in a copy of the template.

---

## Phase 7: Git and GitLab

**Goal:** CAM Fullstack Testing can create the artifacts repo, check out any commit and handle MRs.

**Files:** `app/git_host/{base,fake,gitlab,repo}.py`, `app/scripts/bootstrap_artifacts_repo.py`, GitLab profile in compose

**Interfaces:** `GitHost` as in PLAN.md §4, and:
```python
class ArtifactsRepo:                          # git CLI on a bare mirror, one lock per mirror
    async def fetch(self) -> None
    async def resolve(self, ref: str) -> str                      # commit SHA
    def worktree(self, path: Path, start: str, branch: str | None = None) -> AsyncContextManager[Worktree]
    async def tree(self, ref, prefix) -> list[str];  async def read(self, ref, path) -> bytes
class Worktree:
    path: Path
    async def commit(self, message: str, trailers: dict[str, str]) -> str | None   # None: nothing changed
    async def push(self, *, expected: str | None = None) -> None  # with expected: --force-with-lease
```

**Rules**
- The GitLab token is passed to `git` through an environment-based credential helper: it is not in URLs, `.git/config` or process arguments.
- Arguments from users or agents never start with `-`: refs are checked with `git check-ref-format` and paths follow `--`.
- Worktrees are always removed, and leftovers of dead workers are pruned at start.
- `GitLabHost` calls the REST API with `httpx`, like the GitHub login, so python-gitlab is not needed. GitLab works out many things in the background (new commits, conflicts, deleted branches); `GitLabHost` waits for them.
- The bootstrap script follows GITLAB_SETUP.md A5 and can be repeated safely.

**Tests:** `FakeGitHost` and `GitLabHost` pass the **same** contract tests (the latter with `-m gitlab`): open, diff, discussions, comment, draft, merge, merge with an old `sha` refused, close, rebase, conflict, webhook signature · worktrees with a local bare repo, in parallel, with odd file names · the token appears in no error or log.

**Done when:** the bootstrap script fills an empty project in local GitLab CE, twice without harm.

---

## Phase 8: Token cache

**Goal:** one way to get a token for an API under test (§11).

**Files:** `app/tokens.py`, `app/routers/internal.py`

**Interfaces**
```python
class Tokens:  async def get(service_env_id: UUID, *, refresh=False) -> str | None    # None: no token needed
class RunKeys: async def create(run_id, product_id, environment_id, *, ttl_s) -> str;  async def revoke(run_id) -> None
# GET /internal/runs/{run_id}/services/{name}/token[?refresh=1]   header X-Run-Key
```

**Rules**
- Lifetime `expires_in − 60 s`, or `token_ttl_override_s`. Tokens that live for less than 2 minutes are shared for half of their life. If the server does not say how long, 5 minutes are assumed.
- One fetch at a time per key. The lock has a random owner value, so an expired lock cannot be released by the wrong process.
- A refresh within 5 s of the previous one returns the new token instead of fetching again, so 50 tests with a 401 cause one request.
- Tokens are encrypted in Redis. Only the hash of a run key is stored. A key works for its own run's product and environment only.
- The name of a token in Redis depends on the login settings and the secret's last change, so changing them leads to a new token. If the login server fails, everybody waiting gets that answer, and it is asked again 5 s later.

**Tests:** hit, miss, expiry · 20 parallel calls → one request · many refreshes → one request · lock holder dies · QA and UAT separate · wrong key, other run's key, ended run · identity provider errors without the client secret in the message.

**Done when:** two consecutive runs of the Phase 6 template share one token.

---

## Phase 9: Execute runs

**Goal:** run a commit's tests in an environment and store the results (§9).

**Files:** `app/{execute,playwright_runner,node_modules,report,redact,proc,tags}.py`, `app/routers/{suites,runs}.py`, migration for `test_suites` (and `runs.suite_id`, which Phase 4 leaves out) and `test_results`

**Interfaces**
```python
# proc.py
async def run_process(cmd, *, cwd, env, timeout_s, cancel, on_line, user=None, stop_grace_s=10) -> ProcResult
# playwright_runner.py: also used by the agents' run_playwright tool
async def run_playwright(workdir, folder, node_modules, *, product, environment, services, env, projects,
                         tags, timeout_s, cancel, on_line) -> PlaywrightResult      # status, problem, results
# node_modules.py
async def install(project, cache, cancel, *, user=None) -> Path
# report.py
def parse_report(report, output) -> list[ScenarioResult]
def collect(source, target, redact) -> None      # copies the files of a run, without links
# git_host/source.py: the repository of this process, prepared when it is needed first
class RepoSource:  async def newest() -> ArtifactsRepo
```

**Rules**
- Runs get an `environment_id`. From then on, an environment that has runs cannot be deleted (rule from Phase 5).
- **Test processes run as `pwuser` and get only listed variables**, in a copy of the worktree without `.git`. No inherited environment.
- `node_modules` is cached per lockfile hash. If the lockfile matches the worker image, nothing is installed.
- Cancel and timeout end the whole process tree and keep the results so far.
- Status: `passed`; `failed` if a test failed; `error` if the tests could not run, for example when `bddgen` fails, with the end of the log. A tag expression that matches no tests is an `error`, not a pass.
- Secret values are replaced by `***` in logs, error messages and stored results.
- Destructive suites are refused on production environments, both when the run is created and when it starts.
- Artifacts: only files below the run's folder (no links out of it), `nosniff`, everything as a download. The HTML report opens in a sandbox with an in-memory `localStorage` (trial notes, 4). Browsers send no cookies from there, so `GET /runs/{id}/report` leads to an address with a key that works for an hour.
- Tags are chosen with `bddgen --tags`, which understands whole tag expressions; `--grep` would not.
- A stopped Playwright gets 10 s to write its report. Without one (always on Windows), the results come from the progress lines.
- Runs at the same time share the user `pwuser`, so their tests are protected from our secrets, but not from each other.

**Tests:** passed, failed, flaky, skipped · scenario outlines · `bddgen` error · no matching tests · cancel · timeout · **a test that reads `process.env` and `/proc` finds no CAM Fullstack Testing secret** (in the worker image: `pytest -m image`) · redaction · path traversal · destructive on production.

**Done when:** `POST /api/suites/{id}/runs` in compose runs the example product from local GitLab and stores its results.

---

## Phase 10: Suites and run pages

**Goal:** everything so far, usable in the browser.

**Pages:** *Product → Tests* (read-only file browser), *Suites*, *Runs*, *Execute run* (§14, 6), *Dashboard* with the pass rate per product × environment.

**Rules**
- The run page reads the event stream and continues after a lost connection. When the run ends it loads the final state from the API.
- Results are grouped by feature, failures first, with failed step, message and screenshot. Traces are downloads with a hint how to open them.
- Scenario history: the last 20 results of the same scenario in the same environment.
- The dashboard counts the scenarios of the newest finished run of each suite. Stopped runs do not count.

**Tests:** Vitest for each page's states (empty, loading, error, data) · one end-to-end Playwright test in CI: create suite → run → see a failure and its screenshot, in `backend/tests/e2e`. The test prepares the session itself, so the app needs no test-only login.

**Done when:** you write a feature in GitLab, merge it, and run it from CAM Fullstack Testing. **Milestone 2: tag `v0.1.0`.**

---

# Milestone 3: Agent configuration

## Phase 11: Configuration API

**Goal:** manage everything CAM stores (§13).

**Files:** `app/routers/{agents,prompts,skills,mcp_servers,scripts,tools,pipelines}.py`, `app/{cam_setup,discovery,mcp_wrapper,credentials}.py`, migration for `runs.pipeline_id`

**Rules**
- Admins edit; other roles can read. Script contents and MCP settings are visible to admins only.
- `PUT /agents/{id}` replaces the agent with its tools, skills, scripts and sub-agents in one transaction, and returns CAM's validation issues. Saving an agent with problems is allowed; **running** it is not.
- `PUT /pipelines/{id}` replaces the steps. While a run of that pipeline is active, changes are refused with 409, because runs refer to step positions. Runs get a `pipeline_id` for this. `start_generate` (Phase 14) must insert the run **before** it reads the steps: the insert waits for a change that is being saved.
- Local (stdio) MCP servers always run through the wrapper that switches to `pwuser` and clears the environment, except for the server's own `env`. They are stored as `mcp-wrapper NAMES COMMAND ARGS...`, because CAM takes the command from the database. Code that creates servers without the API (Phase 13) must use `mcp_wrapper.wrap`.
- Tools are discovered by `worker-agents`, which the API asks through Redis: only its image has the local servers and `pwuser`.
- A prompt is changed by adding a version; an old version can be activated again.
- MCP servers: `POST /mcp-servers/{id}/discover`, and values that look like credentials are refused with a hint to use `${secret:NAME}`.
- `shell` and `web.fetch` are marked as risky, with CAM's explanation.

**Tests:** CRUD and roles for each area · deleting something in use → 409 with its users · concurrent edits: `If-Match` with `updated_at`, else 409 · discovery with CAM's test server · edits during an active run.

**Done when:** the demo pipeline can be built through the API alone.

---

## Phase 12: Configuration pages

**Goal:** the same in the browser: agents, prompts, skills, scripts, MCP servers, secrets, pipelines.

**Files:** `src/pages/configuration/*`, `src/components/{EditorPage,ConfigList,CodeEditor,monaco}.tsx`, `src/{useEditor,useUnsaved,configuration}.ts(x)`, `backend/tests/e2e/{configuration.mjs,journeys.py}`

**Rules**
- The agent form groups tools by source (built-in, custom, per MCP server), with risky ones marked. Validation issues appear next to the form after saving.
- Prompts: Monaco editor, version list, comparison of two versions, *Activate*.
- Pipelines: reorder steps, *requires approval* per step, on for new steps.
- Leaving a page with unsaved changes asks first.
- Every form is based on the version that it loaded. After a 409, what was typed stays until the person loads the current version.
- Everybody can open the pages; only admins can change something.
- Monaco is part of the build (nothing from a CDN; its worker is a file, because the security policy forbids `blob:`), and only the pages with an editor load it. It always saves line ends as `\n`, also on Windows. `CodeEditor` is reused in Phase 16.

**Tests:** Vitest for the forms, including a 409 and validation issues · end-to-end: create a prompt, an agent and a pipeline.

**Done when:** the demo pipeline can be built in the browser.

---

# Milestone 4: Agents write tests

## Phase 13: Agent tools and seed pipeline

**Goal:** the tools, skills and prompts of `bdd-test-writer` (§8).

**Files:** `app/tools.py`, `app/agent_workspace.py`, `app/scripts/seed.py`, `backend/seed/` (prompts and skills as Markdown), `tests/agents/`

**Interfaces**
```python
@cam.tool  async def call_api(params: CallApiParams, ctx) -> str
#   service, method, path, query, headers, json_body, authenticated=True → status, headers, body (max 20 kB)
@cam.tool  async def run_playwright(params: RunPlaywrightParams, ctx) -> str
#   project, grep, feature_paths → totals and failures; writes playwright-summary.json
class RunExtras(TypedDict): kit; run_id; step_id; product_id/_slug; environment_id/_slug; services; env; redact; private_dir; output_dir; ...
@dataclass  class Kit: settings; db; secrets; tokens; run_keys; http      # one per worker
# app/agent_workspace.py
async def prepare(kit, *, run_id, step_id, product_id, environment_id, workdir, private_dir, output_dir, cancel) -> RunExtras
def briefing(extras) -> str                                               # goes in front of the agent's task
```

**Rules**
- `call_api` takes a **service name and a path**, not a URL, and refuses to leave that service, also after redirects. Agents cannot set `Authorization`.
- Both tools remove secret values and tokens from what the agent sees.
- Playwright MCP runs with the options in the trial notes. Agents that use it also need `files.read`, because snapshots may be files.
- The browser session for Playwright MCP is prepared before the step with the product's `login.ts`, in `private_dir` outside the agent's working folder. If there is no `login.ts`, the agent is told to write it first.
- Seeding never overwrites something an admin changed: it reports the difference.
- `prepare` must run before the agent changes anything, because it installs the npm packages of the reviewed version. `private_dir` must be `<workdir>/../private`, and `workdir` a folder with the name `work`. It refuses production environments.
- If the agent writes `login.ts` during the step, the next `run_playwright` signs the browser in.
- Agents get only the Playwright MCP tools listed in `MCP_TOOLS` (`seed.py`): none that run code, read cookies or tokens, or send files.
- `api-steps-catalog` and `playwright-locators` must contain every step in `common/steps`; a test compares them.

**Tests:** calls to other hosts, `//host`, `..` and redirects refused · refresh after 401 · large and binary bodies · redaction · `run_playwright` passes, fails, and with invalid Gherkin · seed twice · `live`: `bdd-writer` writes a passing feature for the test server.

**Done when:** `cam.run_agent` with the seeded `bdd-writer` produces a feature that passes.

---

## Phase 14: Orchestrator and step job

**Goal:** a generate run goes from *queued* to *in review* with an MR (§7).

**Files:** `app/{orchestrator,generate,rules,reviews,step_files}.py`, `POST /suites/{id}/generate`, `tests/generate/`

**Interfaces**
```python
# orchestrator.py: the only code that changes the status of generate runs. Every function locks the run row first.
async def start_generate(session, suite, environment, user, instructions) -> Run
async def step_started(session, step_id) -> None
async def step_pushed(session, step_id, mr: MR, head_sha: str, results: list[cam.StepResult]) -> bool   # False: cancelled meanwhile
async def step_failed(session, step_id, error: str) -> None
async def rerun(session, step_id, user, *, feedback: str | None, fresh: bool = False) -> None
async def on_mr_state(session, mr: MR, *, via: Literal["app", "gitlab"], reviewer: str | None) -> bool
async def cancel(session, run_id, user) -> None
# rules.py
def check_changes(changed: Mapping[str, str], product: str, *step_dirs: str) -> list[str]
def find_secrets(diff: str, known: Iterable[str]) -> list[str]        # file and line, never the value
# reviews.py: the same for GitLab and our state together; what the routes call
async def request_rerun(db, host, step_id, user, *, feedback: str | None, fresh: bool = False) -> None
async def cancel(db, host, run_id, user) -> Run
```

**Rules**
- An illegal transition raises `AppError(409, "invalid_state")`. The allowed transitions are one table in the code, equal to the diagram in §7.
- The job follows §7. A re-run continues on the step branch, unless `fresh`. The MR is a draft from the moment a re-run is requested until its push.
- Steps without approval run in the same job, up to and including the next step with approval, or the last one.
- Rules use the real Git diff, not only CAM's `changed_files`. Links that point outside the allowed folders are refused.
- If a rule fails, nothing is pushed. The agent gets **one** automatic attempt to fix it, with the rule's message as feedback; after that the step fails.
- An agent that changes nothing still gets an MR with its `output.md`.
- `token_provider` returns the token of the user who started this attempt. CAM's `AuthError` → "GitHub no longer accepts your sign-in. Sign in again and press Re-run."
- A step's status `waiting` means that its turn has not come. Steps that share a merge request always change their status together, and a re-run repeats all of them with the same feedback.
- Before the agent's second attempt, its changes to files outside of its folders are undone: it may have no tool to do that.
- `bddgen` runs only if the step changed something besides its own folder in `runs/`.
- Texts of agents go to GitLab only through `step_files.harmless`: GitLab carries out a line like `/merge` as the author, which would be us. This also applies to the comments of Phase 15.
- An open merge request is found by its branch, so a worker that disappears after the push does no harm.
- A re-run needs the pipeline as it was at the start (409 `pipeline_changed`).
- CAM keeps its session for the whole run, so it gets its own connection in `AUTOCOMMIT` mode: no transaction stays open.

**Tests** (`FakeSdkClient`, `FakeGitHost`, local bare repo): every transition, and every illegal one · three steps with approval · steps without approval · rule violations: other product, `common/`, `package.json`, link, secret · automatic fix succeeds, fails · **revoked token** · cancel while queued, running and in review · lost worker, then re-run · re-run keeps the reviewer's edit · `fresh` starts from `main`.

**Done when:** a scripted three-step run reaches `completed` with merged content on `main` of the test repo.

---

## Phase 15: Review API, webhook and poller

**Goal:** people decide, in CAM Fullstack Testing or in GitLab, with the same effect.

**Files:** `app/routers/{steps,webhooks}.py`, `app/{reviews,edits,poller}.py`, `GET /runs/{id}/steps`, `tests/generate/{test_reviews,test_webhook_and_poller,test_smoke_gitlab}.py`

**Rules**
- `POST /steps/{id}/merge {head_sha}` merges only that commit; if the branch moved, 409 "The merge request changed. Review it again."
- Webhook, poller and CAM Fullstack Testing's own merge all call `on_mr_state`. The first one wins; later ones do nothing.
- The webhook only names the MR. Its state is always read from GitLab, so a forged or old message cannot approve anything.
- The next step starts only when the merge commit is on the fetched `main`.
- `request-changes` posts the feedback to the MR and can include the unresolved discussions.
- `edit`: only files that the rules of §6 allow, only while in review, with the file's old version to detect a conflict. Secrets are checked as for an agent.
- Role `qa` for all review actions. Merge messages and trailers name the reviewer.
- The poller stops at GitLab errors, waits longer each time (at most 15 minutes), and shows the problem in `/api/health` as `gitlab` and `gitlab_problem`. The health check still succeeds: the app itself works, and Docker must not restart it.
- If the merge request was already decided in GitLab, every review action records that decision and answers 409 `already_decided`.
- GitLab shows the bot as the author of comments made in the app. Who wrote them is kept as an event `review.comment`. An app comment counts as feedback only for the next attempt, because it cannot be resolved.
- A re-run after a failure keeps the feedback of the failed attempt, unless there is a new one.
- `edit` sends `base_sha`, the version in which the file was read. It is refused only if this file has changed since. `bddgen` does not run for edits.

**Tests:** **merge with an outdated `head_sha`** · **same merge twice, from webhook and poller at once → one next step** · closing in GitLab → rejected · wrong webhook signature · GitLab down, then back · conflict → rebase, or fresh re-run · edit outside the product refused · viewer refused · contract tests with local GitLab.

**Done when:** the smoke test in GITLAB_SETUP.md A6 passes through the API.

---

## Phase 16: Review pages

**Goal:** the generate run view (§14, 5).

**Files:** `frontend/src/pages/{GenerateRun,StepView}.tsx`, `components/{Activity,Diff,Markdown}.tsx`, `useStepEvents.ts`, `GET /dashboard/reviews`, `tests/e2e/{test_reviews.py,reviews.mjs}`, `tests/generate/test_live.py`

**Rules**
- Stepper with status and MR link; per step the output, timeline, diff and comments; the actions of §7.
- Agent output is rendered as Markdown without raw HTML or remote images.
- *Approve & merge* sends the `head_sha` of the diff on screen. If a newer commit arrives, the page says so and disables the button until it is shown.
- Buttons are disabled while an action runs, and each status explains what happens next.
- *My reviews* on the dashboard: steps in review, first those of runs you started.
- After the last merge: *Run tests now*, for the merged commit in the environment of the run.
- The page keeps showing the version that the reviewer reads. Only their own edits and rebases appear without asking.
- *Approve & merge* is also disabled if the changes could not be loaded.
- Events carry the `step_id`, because sub-agents have names of their own.
- With conflicts, *Rebase* is disabled, since GitLab refuses it then. The way out is *Re-run on latest main*, or solving them in GitLab.

**Tests:** Vitest for each step status and action · end-to-end with the fakes: generate → request changes → edit → merge → … → completed → run tests.

**Done when:** a **live** run with Copilot and local GitLab writes a passing feature for the test server, reviewed partly in CAM Fullstack Testing and partly in GitLab. **Milestone 4: tag `v0.2.0`.**

---

# Milestone 5: Ready for the organization

## Phase 17: Hardening
- **Limits:** concurrent runs per user and in total; one active generate run per suite.
- **Notifications:** in-app list for "waiting for review", "failed" and "completed". Email or Slack only if you want them.
- **Retention:** artifacts after `ARTIFACT_RETENTION_DAYS`, message events after 90 days. Results stay.
- **Trends:** pass rate over time, flaky scenarios, slowest scenarios.
- **Audit log:** who changed configuration, secrets (names only) and roles.
- **Operation:** structured logs with run and step numbers; health includes GitLab and warns 14 days before its token expires; key rotation for CAM secrets **and** user tokens.
- **Files:** `app/{limits,audit,retention,logs}.py`, `app/scripts/rotate_keys.py`, `app/routers/{notifications,trends,audit_log}.py`, `frontend/src/pages/{Trends,AuditLog}.tsx`, `components/{Notifications,PassRateChart}.tsx`, `tests/operation/`, `tests/execute/test_load.py`

**Rules**
- A run over the limit is refused (429). Runs in review do not count, and re-runs of a step are never refused because of the limits.
- Notifications come from the stored events of the runs a person has started, of the last 30 days. Stopped and rejected runs are not in the list, since a person did that.
- After 90 days all details of a finished run go (messages, tools, log). Its states (`run.*`), results and totals stay.
- A run whose worker is restarted ends as *Could not run* or *Failed* and can be started again. It does not start by itself, because tests may have changed data.
- All events of a run are stored before its last one. A viewer's page stops listening there.
- Tests run next to Postgres and Redis before anybody has reviewed them, so both need long random passwords, which only root can read in the workers.
- Access logs contain no login codes and no keys of reports.
- Not in the audit log: the admin role that `ADMIN_GITHUB_LOGINS` gives at login, and what scripts change.

- **Tests:** a load test with 20 parallel execute runs; restarting each container during a run; `/security-review` of the whole repo, findings fixed.

**Done when:** restarting any container at any time leaves no run stuck.

## Phase 18: Enterprise rehearsal and release
- Contract tests against the enterprise GitLab's major version, a corporate CA, approval rules (GITLAB_SETUP.md B5) and no webhooks.
- Images published by CI; compose file for a server with HTTPS; backup and restore of Postgres, tried once.
- User guide for QA engineers; admin guide.
- The acceptance checklist in GITLAB_SETUP.md B7.
- **Files:** `deploy/{server.yml,Caddyfile,backup.sh,restore.sh}`, `.github/workflows/release.yml`, `docs/{USER_GUIDE,ADMIN_GUIDE}.md`, `tests/git_host/test_company_certificate.py`, `tests/operation/{test_server.py,server.yaml}`

**Rules**
- On a server, only Caddy has open ports. The key of its certificate is not in the workers, where unreviewed code runs.
- `release.yml` publishes images only for tags `v*`. Every image has the version as its tag; there is no `latest`.
- A restore first loads the backup into a new database, and swaps the two only if that worked. The old one is kept.
- A reviewer who cannot be assigned in GitLab is only logged: the step still goes to review.

**State:** everything is built and rehearsed with the local GitLab. The checklist B7 on the enterprise GitLab is open, since it needs access to it.

**Done when:** the checklist passes. **Tag `v1.0.0`.**

---

## Acceptance checklist
Shown by automated tests. GitHub's login is simulated in them, and GitLab is the local one or simulated.

- [x] A QA engineer signs in with GitHub and needs no GitLab account
- [x] An admin adds an environment, a product and a service without touching a file
- [x] The same suite runs against two environments with separate tokens
- [x] A generate run opens one MR per approved step and never continues without a merge
- [x] *Request changes* improves the existing work in the same MR
- [x] Merging in GitLab and in CAM Fullstack Testing have the same effect
- [x] Every result can be traced to a commit, an environment and a person
- [x] No secret appears in Git, logs, events, reports or API responses
