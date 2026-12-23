# Admin guide

How to install the app on a server, set it up and keep it running. Step-by-step instructions for your own computer and for AWS EC2 are in [INSTALL.md](INSTALL.md); this guide is for any Linux server. GitLab has [its own guide](GITLAB_SETUP.md).

## 1. What you need
- A Linux server (x86, not Arm) with Docker Compose 2.24 or newer and Git. As a start: 4 cores, 16 GB of memory and 100 GB of disk space.
- A domain name for it. Ports 80 and 443 must be open to your users. Nothing else is reachable from outside.
- From the server: access to GitHub and Copilot, to GitLab, and to every environment that is tested.
- A GitHub OAuth app (*Settings → Developer settings → OAuth Apps*) with the callback URL `https://<domain>/api/auth/callback`.
- An empty GitLab project with an access token: [GITLAB_SETUP.md, B1 and B2](GITLAB_SETUP.md#part-b-moving-to-enterprise-gitlab).

> **Tests are code that agents wrote.** They run in the worker containers, which can reach everything that the server can reach. Give the server access only to the environments under test, and use test accounts there.

## 2. Install
```
git clone --branch v1.0.0-rc.2 https://github.com/TheMaster58/cam-fullstack-testing.git && cd cam-fullstack-testing
cp .env.example .env && cp backend/.env.example backend/.env && chmod 600 .env backend/.env
```
If the images are private, sign in once with a GitHub token that can read packages: `docker login ghcr.io`.

**`.env`**: two long random passwords, and the lines for a server:
```
POSTGRES_PASSWORD=...
REDIS_PASSWORD=...
COMPOSE_FILE=docker-compose.yml:deploy/server.yml
DOMAIN=tests.example.com
VERSION=v1.0.0-rc.2
```

**`backend/.env`**: the addresses of the database, of Redis and of the app are set by the compose files. Fill in:

| Setting | Value |
|---|---|
| `CAM_SECRET_KEY` | Encrypts all secrets. The file says how to create it. **Without it, a backup's secrets are lost**, so keep a copy in your password manager |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | From the OAuth app |
| `ADMIN_GITHUB_LOGINS` | GitHub logins of the admins, separated by commas |
| `ALLOWED_GITHUB_ORG` | Members of this organization can sign in. Empty: only the admins |
| `GITLAB_...` | See [GITLAB_SETUP.md, B4](GITLAB_SETUP.md#b4-switch-cam-fullstack-testings-configuration) |

**HTTPS:** Caddy gets a certificate from Let's Encrypt by itself if the server can be reached from the internet. Otherwise put your company's certificate (with all intermediate ones) and its key in `deploy/https/`, and add this to `.env`:
```
TLS=tls /https/server.crt /https/server.key
```

**A certificate authority of your own** for GitLab: put its file in `deploy/ca/`, for example `deploy/ca/company.pem`, and set `GITLAB_CA_BUNDLE=/company/company.pem` in `backend/.env`.

Then start it, prepare the GitLab project, and create the agents:
```
docker compose up -d --wait
docker compose run --rm api python -m app.scripts.bootstrap_artifacts_repo
docker compose run --rm api python -m app.scripts.seed
```

## 3. Set it up in the browser
Sign in with a login from `ADMIN_GITHUB_LOGINS`, and create in this order:
1. **Environments**, such as `qa` and `uat`. Mark the real one as *Production*: agents never work there, and neither do suites that change data.
2. **Secrets**: passwords and client secrets of the test accounts. Nobody can read them again, only replace them.
3. **Products** and their *Services*. For each environment, a service has an address and a login that uses the secrets. *Save and test* tries it out.
4. **Users**: everybody signs in once, and then you give them the role `qa` or `admin`. *Name in GitLab* is optional: GitLab then asks them to review the runs that they start. They must be members of the GitLab project.

The last command of the installation created agents, prompts, skills and a pipeline. Change them on their pages; each prompt keeps its earlier versions. *Requires approval* at a pipeline's step decides whether people review it; leave it on unless a step only formats files. The *Audit log* shows who changed what.

## 4. Backups
`deploy/backup.sh` saves the database in `backups/`, and deletes its backups that are older than 30 days (`KEEP_DAYS`). Every night, with `crontab -e`:
```
0 2 * * * /path/to/cam-fullstack-testing/deploy/backup.sh
```
Copy the files to another machine as well. Keep `CAM_SECRET_KEY` somewhere else, since it opens the secrets in them. Not included: the tests, which are in GitLab, and reports and screenshots, which are deleted after `ARTIFACT_RETENTION_DAYS` anyway.

To restore one:
```
deploy/restore.sh backups/app-20270101-020000.dump
```
A file that cannot be read changes nothing. The app stops for about a minute. The database from before is kept as `app_before_restore` until the next restore. **Try this once** before you depend on it.

On a new server: install it as above with the same `CAM_SECRET_KEY`, then restore.

## 5. Update
```
deploy/backup.sh
git fetch --tags && git checkout v1.1.0      # and the same VERSION in .env
docker compose pull && docker compose up -d --wait
```
Running jobs get 40 seconds to finish; what is cut off can be started again. Steps in review are not affected. The database is updated at the start and cannot go back, so to return to an older version, set the old `VERSION`, and restore the backup.

## 6. Keep an eye on it
- `https://<domain>/api/health` says whether the database, Redis and GitLab answer. Admins see a warning in the app 14 days before the GitLab token expires.
- `docker compose ps` shows the state of every part, `docker compose logs -f api worker-tests worker-agents` one JSON object per line, with the numbers of the run and the step.

| Task | How |
|---|---|
| More tests at the same time | `EXECUTE_CONCURRENCY`, or `docker compose up -d --scale worker-tests=3` |
| Replace the GitLab token | [GITLAB_SETUP.md, B6](GITLAB_SETUP.md#b6-operations) |
| Replace `CAM_SECRET_KEY` | Put the new key in front of the old one (`new,old`), `docker compose up -d --wait`, `docker compose run --rm api python -m app.scripts.rotate_keys`, then remove the old key and start again. Older backups still need the old key |
| Somebody leaves | Remove them from the GitHub organization and make them a `viewer`. They cannot sign in again; a present session ends by itself |
