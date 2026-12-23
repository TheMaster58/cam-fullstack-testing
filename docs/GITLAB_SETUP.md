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

### A2. Start it
```
docker compose --profile gitlab up -d gitlab
```
The first start takes 5 to 10 minutes, including a download of 1.4 GB. The settings are in [`docker-compose.yml`](../docker-compose.yml). Stop it with `docker compose --profile gitlab stop gitlab` when you do not need it; its data is kept.

Add the line `127.0.0.1 gitlab` to `C:\Windows\System32\drivers\etc\hosts` (needs an editor started as administrator). Then `http://gitlab:8929` works in your browser **and** in the containers, so links to merge requests are valid everywhere.

### A3. Create the project and the token
```
cd backend
uv run python -m app.scripts.local_gitlab
```
It waits until GitLab is ready and then:
1. allows webhooks to other containers, which GitLab blocks by default,
2. creates the empty private project `qa/cam-fullstack-testing-artifacts`,
3. creates a project access token (role **Maintainer**, scopes `api` and `write_repository`, valid for a year) and adds the `GITLAB_` settings to `backend/.env`.

To sign in to GitLab yourself, set a password for the user `root`:
```
docker compose --profile gitlab exec gitlab gitlab-rake "gitlab:password:reset[root]"
```

### A4. The settings (`backend/.env`)
```
GITLAB_URL=http://gitlab:8929
GITLAB_PROJECT=qa/cam-fullstack-testing-artifacts
GITLAB_TOKEN=<project access token>
GITLAB_WEBHOOK_SECRET=<random string>
GITLAB_WEBHOOK_URL=http://api:8000/api/webhooks/gitlab   # how GitLab reaches the API; empty: only polling
```
Optional: `GITLAB_DEFAULT_BRANCH` (`main`), `GITLAB_CA_BUNDLE`, `GIT_BOT_NAME`, `GIT_BOT_EMAIL`. Without the `GITLAB_` settings the app starts, but cannot open or run tests.

### A5. Bootstrap the artifacts repo
```
docker compose run --rm api python -m app.scripts.bootstrap_artifacts_repo
```
The script is idempotent: each step is skipped if it is already done. It:
1. Pushes the contents of `backend/artifacts_template/` as the first commit on `main`.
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
- `pytest` (default) uses `FakeGitHost`, which keeps merge requests in memory and does real merges in a local Git repository. No GitLab is needed.
- `pytest -m gitlab` runs the same tests against the local container, plus a real webhook, the bootstrap script and the smoke test of A6 with scripted agents. They need only a running container, and use projects of their own whose names start with `test-`. One of them puts HTTPS with a private certificate authority in front of GitLab.
- `GITLAB_CE=<tag> docker compose --profile gitlab up -d gitlab` starts another version, to rehearse with the major version of your enterprise GitLab. Use a tag of [gitlab/gitlab-ce](https://hub.docker.com/r/gitlab/gitlab-ce/tags), and an empty volume: GitLab cannot go back to an older version with the same data.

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
| Can GitLab reach CAM Fullstack Testing over HTTPS (for webhooks)? | If not, rely on the poller (leave `GITLAB_WEBHOOK_URL` empty) |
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
GITLAB_CA_BUNDLE=/company/company.pem      # if needed: the file deploy/ca/company.pem
GIT_BOT_EMAIL=<address that passes push rules>
GITLAB_WEBHOOK_URL=https://<cam-fullstack-testing>/api/webhooks/gitlab   # leave empty if GitLab cannot reach it
```
**Before switching:** make sure **no generate run is `awaiting_review`**. Merge or reject them on the local instance, because MR numbers do not carry over. Then:
1. Create the API and the workers again: `docker compose up -d --force-recreate`. That also removes their local copies of the old repository. (Without Docker: delete the folder `DATA_DIR`, `backend/data` by default, and restart. It also contains the reports of earlier runs, so keep its folder `artifacts`.)
2. Run the bootstrap script, which only applies the settings and webhook that are missing.

### B5. If approval rules are enforced
- **CAM Fullstack Testing:** *Approve & merge* works only once GitLab has all approvals. Until then the step shows *Waiting for N approvals in GitLab*, next to the link to the merge request.
- **Reviewers:** they approve in GitLab with their own accounts. Enter their *Name in GitLab* on the page *Users*, and whoever starts a run becomes the **reviewer** of its merge requests. GitLab ignores people who are not members of the project.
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

**Rehearsed on 2026-12-23** with the local GitLab CE 19.6.4, by automated tests: the bootstrap script, the merge request gate with a webhook and with only the poller, *Request changes*, a certificate authority of its own, and reviewers. **Not possible there:** approval rules, which only paid versions have. They were tested with simulated answers of GitLab, so check that item with care. Execute runs and the search for secrets were tested without GitLab.
