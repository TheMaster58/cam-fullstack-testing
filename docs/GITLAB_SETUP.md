# GitLab setup: local development and moving to enterprise GitLab

CAM Fullstack Testing stores test code and agent outputs in the GitLab repo **`cam-fullstack-testing-artifacts`**. It opens **one merge request per agent step** and continues a pipeline only after that MR is merged (see [../PLAN.md](../PLAN.md) §6–§7).

All GitLab access goes through `app/git_host/` (`GitHost` interface, `GitLabHost` implementation). Moving from local GitLab to enterprise GitLab is therefore **configuration plus a one-time repo bootstrap**, with no code changes.

---

## Part A: Local development with GitLab CE in Docker

### A1. Why GitLab CE
It is the same product as the enterprise instance: REST API, MRs, protected branches, webhooks and project access tokens all behave the same way. A fake would hide real API behavior; the local instance is free and needs no account.

**Resources:** about 4 GB RAM for the container. On Windows, give Docker Desktop (WSL2) at least 8 GB, for example in `%UserProfile%\.wslconfig`:
```
[wsl2]
memory=8GB
```

### A2. Compose profile (in `docker-compose.yml`)
```yaml
  gitlab:
    profiles: ["gitlab"]
    image: gitlab/gitlab-ce:<pinned-version>-ce.0   # pin; match the enterprise major version if known
    hostname: gitlab
    ports:
      - "8929:8929"     # web + API
      - "2224:22"       # ssh (optional; CAM Fullstack Testing uses HTTPS)
    environment:
      GITLAB_OMNIBUS_CONFIG: |
        external_url 'http://gitlab:8929'
        gitlab_rails['gitlab_shell_ssh_port'] = 2224
        puma['worker_processes'] = 0          # single-process mode: lower memory
        sidekiq['concurrency'] = 5
        prometheus_monitoring['enable'] = false
        gitlab_rails['usage_ping_enabled'] = false
    volumes:            # named volumes: bind mounts on Windows cause permission errors
      - gitlab_config:/etc/gitlab
      - gitlab_logs:/var/log/gitlab
      - gitlab_data:/var/opt/gitlab
    shm_size: "256m"
```
Add `127.0.0.1 gitlab` to `C:\Windows\System32\drivers\etc\hosts`, so `http://gitlab:8929` works from your browser **and** from the CAM Fullstack Testing containers. That way the URLs in MR links are valid everywhere.

```
docker compose --profile gitlab up -d gitlab
docker compose logs -f gitlab            # first boot takes 3–5 minutes
docker compose exec gitlab cat /etc/gitlab/initial_root_password   # valid for 24h: change it after logging in
```

### A3. One-time setup in the local GitLab UI (http://gitlab:8929, user `root`)
1. **Allow webhooks to CAM Fullstack Testing:** *Admin → Settings → Network → Outbound requests* → enable **Allow requests to the local network from webhooks and integrations**. Without this, GitLab refuses to call `http://api:8000`.
2. **Create a group and project:** group `qa`, project `cam-fullstack-testing-artifacts` (blank, private, **no** README, so the bootstrap script can push the first commit).
3. **Create a project access token:** *Project → Settings → Access tokens*. Name `cam-fullstack-testing-bot`, role **Maintainer**, scopes **`api`, `write_repository`**, with an expiry date. GitLab creates a bot user for it. That user is the "CAM Fullstack Testing Bot" that authors commits and MRs.
4. *(Optional, to test reviewing in GitLab as a person)* create a normal user, for example `qa.reviewer`, and add them to the project as Developer or Maintainer.

### A4. Configure CAM Fullstack Testing (`backend/.env`)
```
GIT_HOST=gitlab
GITLAB_URL=http://gitlab:8929
GITLAB_PROJECT=qa/cam-fullstack-testing-artifacts
GITLAB_TOKEN=<project access token>
GITLAB_WEBHOOK_SECRET=<random string>
GITLAB_DEFAULT_BRANCH=main
GIT_BOT_NAME=CAM Fullstack Testing Bot
GIT_BOT_EMAIL=cam-fullstack-testing-bot@noreply.local
```

### A5. Bootstrap the artifacts repo
```
docker compose run --rm api python -m app.scripts.bootstrap_artifacts_repo
```
The script is idempotent: each step is skipped if it is already done. It:
1. Pushes the contents of `backend/artifacts_template/` (Playwright-BDD scaffold, `common/`, `README.md`, `CODEOWNERS`, `.gitlab/merge_request_templates/agent-step.md`) as the first commit on `main`.
2. Protects `main`: *allowed to push*: no one; *allowed to merge*: Maintainers.
3. Sets the project's MR settings: merge method **merge commit**, *delete source branch* on by default, and *all threads must be resolved* **off**, because CAM Fullstack Testing's own comments must not block merges.
4. Creates the webhook: URL `http://api:8000/api/webhooks/gitlab`, secret `GITLAB_WEBHOOK_SECRET`, trigger **Merge request events** only.
5. Creates the labels `cam-fullstack-testing`, `product::*` and `step::*` as they are needed later.
6. Calls the API once to check that the token can read, push a branch, open an MR and close it.

### A6. Smoke test of the MR gate
1. Create an environment (`qa`), a product, a service and a suite in CAM Fullstack Testing, then start **Generate**.
2. Step 1 finishes and an MR appears in GitLab, and as a step card in CAM Fullstack Testing.
3. Merge it in **GitLab** → the webhook arrives → step 2 starts. Check *Project → Settings → Webhooks → Recent events* if it does not.
4. On step 2, click **Request changes** in **CAM Fullstack Testing** → the same MR gets a new commit and a comment.
5. Merge from **CAM Fullstack Testing** → step 3 starts. Turn the webhook off and check that the poller still advances the run within `GITLAB_POLL_INTERVAL_S`.

### A7. Automated tests
- `pytest` (default) uses `GIT_HOST=fake`: `FakeGitHost`, plus a local bare repo created in a temp dir as the push remote. No GitLab is needed.
- `pytest -m gitlab` runs the `GitLabHost` contract tests against the local container: open, update, comment, discussions, merge, close, rebase, and webhook signature checks.

---

## Part B: Moving to enterprise GitLab

### B1. Information to collect first
| Question | Why it matters |
|---|---|
| GitLab URL and version | API compatibility; pin the local CE image to the same major version for rehearsal |
| Group/namespace for `cam-fullstack-testing-artifacts`; can you create projects there? | Otherwise ask an admin to create it, empty |
| Are **project access tokens** allowed? (Self-managed: available on all tiers unless an admin disabled them. GitLab.com: Premium or higher.) | If not, use a **group access token** or a dedicated **service account / bot user** PAT with the same scopes |
| Maximum token lifetime, rotation policy | Token expiry breaks pushes; plan rotation (B6) |
| Are **MR approval rules** enforced (Premium)? | The bot cannot approve its own MR. See B5 |
| Can GitLab reach CAM Fullstack Testing over HTTPS (for webhooks)? | If not, rely on the poller (set `GITLAB_WEBHOOKS_ENABLED=false`) |
| Can CAM Fullstack Testing's workers reach GitLab over HTTPS? Is a proxy needed, or a corporate CA? | `HTTPS_PROXY`, `GITLAB_CA_BUNDLE` (also used for `git` with `http.sslCAInfo`) |
| Push rules (commit author email, signed commits, branch name regex, max file size) | Commit identity (`GIT_BOT_EMAIL`) and branch names (`cam-fullstack-testing/r<id>/<NN>-<agent>`) must pass them |
| Secret scanning / push protection | CAM Fullstack Testing already blocks secrets, so enterprise scanning is an extra layer and should pass |

### B2. Create the project and token
1. Create the empty project `cam-fullstack-testing-artifacts` (no README).
2. Create the token: **Maintainer**, scopes `api` and `write_repository`, with the longest expiry allowed. Store it in your secrets manager.
3. If Maintainer is not granted, **Developer** works when protected `main` allows Developers to merge, but the bootstrap script cannot then change project settings. Ask an admin to apply A5 steps 2–4 by hand.

### B3. Move the content
- **Fresh start (recommended):** point CAM Fullstack Testing at the new project and run `bootstrap_artifacts_repo` (A5). Then, to bring over test code already merged locally, push it once:
  ```
  git clone http://gitlab:8929/qa/cam-fullstack-testing-artifacts.git && cd cam-fullstack-testing-artifacts
  git remote add enterprise https://<enterprise-gitlab>/<group>/cam-fullstack-testing-artifacts.git
  git push enterprise main
  ```
- **Full history:** `git clone --mirror` the local repo, then `git push --mirror` to the enterprise project. Only branches and tags move: MRs, comments and approvals stay in the local instance.

### B4. Switch CAM Fullstack Testing's configuration
```
GITLAB_URL=https://<enterprise-gitlab>
GITLAB_PROJECT=<group>/cam-fullstack-testing-artifacts
GITLAB_TOKEN=<enterprise token>
GITLAB_WEBHOOK_SECRET=<new random string>
GITLAB_CA_BUNDLE=/etc/ssl/certs/corp-ca.pem      # if needed
GIT_BOT_EMAIL=<address that passes push rules>
GITLAB_WEBHOOKS_ENABLED=true|false
```
**Before switching:** make sure **no generate run is `awaiting_review`**. Merge or reject them on the local instance, because MR numbers do not carry over. Then:
1. Restart the API and workers.
2. Delete `REPO_CACHE_DIR`, so the mirror is cloned again from the new remote.
3. Run the bootstrap script, which only applies the settings and webhook that are missing.

### B5. If approval rules are enforced
- **CAM Fullstack Testing:** *Approve & merge* calls the merge API only once `approvals_left == 0`. Until then the step shows *Waiting for N approvals in GitLab* with a link.
- **Reviewers:** they approve in GitLab with their own accounts. Map CAM Fullstack Testing users to GitLab usernames (`users.gitlab_username`), so CAM Fullstack Testing can add them as **MR reviewers** automatically.
- **Optional:** `CODEOWNERS` in the artifacts repo can route `products/<slug>/` to that product's QA owners.

### B6. Operations
- **Token rotation:** create a new token, update `GITLAB_TOKEN`, restart, then revoke the old token. The bootstrap script's check step (A5.6) confirms that the new token works.
- **Monitoring:** the CAM Fullstack Testing health endpoint reports GitLab reachability and token expiry (from `GET /personal_access_tokens/self`), and warns 14 days before expiry.
- **Webhook failures:** GitLab turns off webhooks that keep failing. Re-enable them in *Settings → Webhooks*. Until then the poller keeps runs moving.

### B7. Acceptance checklist on enterprise GitLab
- [ ] The bootstrap script finishes and the check step passes.
- [ ] An execute run on `main` in the `qa` environment checks out and runs the tests.
- [ ] Generate run: an MR is opened for step 1 by the bot with the expected labels and template.
- [ ] Merging in GitLab advances the run (by webhook, or by poller within the interval).
- [ ] *Request changes* in CAM Fullstack Testing adds a commit to the same MR.
- [ ] Approval rules (if any) block *Approve & merge* until satisfied.
- [ ] No token or secret appears in commits, MR descriptions or job logs.
