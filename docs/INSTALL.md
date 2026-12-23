# Install with Docker

- [Part A](#part-a-on-your-own-computer): on your own computer, to try the app out. GitLab runs there too.
- [Part B](#part-b-on-an-ec2-instance): on a Linux instance of AWS EC2, for a team, with HTTPS.

What comes after that, such as users, backups and updates, is in the [admin guide](ADMIN_GUIDE.md).

---

## Part A: On your own computer

### A1. What you need
- **Docker** with Compose 2.24 or newer. On Windows and macOS: Docker Desktop with at least 8 GB of memory, better 12 GB. The local GitLab alone needs 4 GB.
- About 30 GB of free disk space.
- **Git** and [**uv**](https://docs.astral.sh/uv/getting-started/installation/). uv is only for the script that sets up GitLab.
- A **GitHub account**. Whoever lets agents write tests also needs GitHub Copilot.

On Windows, run all commands in **Git Bash**.

### A2. Create the GitHub login
In GitHub: *Settings → Developer settings → OAuth Apps → New OAuth App*.

| Field | Value |
|---|---|
| Homepage URL | `http://localhost:8088` |
| Authorization callback URL | `http://localhost:8000/api/auth/callback` |

Create a *client secret* there, and keep it and the *client ID* for the next step.

### A3. Download and configure
```
git clone https://github.com/TheMaster58/cam-fullstack-testing.git && cd cam-fullstack-testing
cp .env.example .env && cp backend/.env.example backend/.env
```
<a id="passwords"></a>Create the passwords and the encryption key. Do this **once**: with a new key, the app cannot read its stored secrets, and Postgres keeps its first password.
```
sed -i.bak "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 24)|; s|^REDIS_PASSWORD=.*|REDIS_PASSWORD=$(openssl rand -hex 24)|" .env
sed -i.bak "s|^CAM_SECRET_KEY=.*|CAM_SECRET_KEY=$(openssl rand -base64 32 | tr '+/' '-_')|" backend/.env
rm .env.bak backend/.env.bak
```
Then fill in three lines of `backend/.env` with an editor. Leave the others as they are; Docker sets the addresses itself.
```
GITHUB_CLIENT_ID=<client ID>
GITHUB_CLIENT_SECRET=<client secret>
ADMIN_GITHUB_LOGINS=<your GitHub login>
```

### A4. Start GitLab
Add this line to the hosts file, as administrator: `C:\Windows\System32\drivers\etc\hosts`, or `/etc/hosts` on macOS and Linux.
```
127.0.0.1 gitlab
```
Then:
```
docker compose --profile gitlab up -d gitlab
(cd backend && uv run python -m app.scripts.local_gitlab)
```
The script waits until GitLab is ready, which takes 5 to 10 minutes the first time. It creates the project for the tests, and adds the `GITLAB_` settings to `backend/.env`.

### A5. Start the app
```
docker compose up -d --build --wait
docker compose run --rm api python -m app.scripts.bootstrap_artifacts_repo   # prepares the GitLab project
docker compose run --rm api python -m app.scripts.seed                       # creates the agents
```
The first build downloads several gigabytes. Both scripts can be repeated.

Open **http://localhost:8088** and sign in with GitHub.

### A6. Try it out
The GitLab project contains a small example with its own demo server.

1. **Environments:** create `qa`. Do not mark it as production.
2. **Products:** create one with the short name `example`, and give it two services for `qa`, both without a login:

   | Service | Kind | Address |
   |---|---|---|
   | `tasks-api` | API | `http://localhost:4010/api` |
   | `tasks-web` | Website | `http://localhost:4010` |

   *Save and test* cannot reach them, because the demo server only runs during tests. That is normal.
3. **Suites:** create one with API and website tests, without tags, and with the pipeline `bdd-test-writer`.
4. Click **Run**: the scenarios should pass.
5. Click **Generate** and describe a test. This uses your Copilot account. Each step waits for your review; the [user guide](USER_GUIDE.md) explains it.

To see the merge requests at http://gitlab:8929, set a password for the user `root` (in Git Bash, put `winpty` in front):
```
docker compose --profile gitlab exec gitlab gitlab-rake "gitlab:password:reset[root]"
```

### A7. Stop, start, update

| Task | Command |
|---|---|
| Stop everything, keep the data | `docker compose --profile gitlab stop` |
| Start again | `docker compose --profile gitlab up -d` |
| Update | `git pull && docker compose up -d --build --wait` |
| **Delete everything**, including GitLab and all results | `docker compose --profile gitlab down -v` |

---

## Part B: On an EC2 instance

The instance runs the published images, so it builds nothing. Users reach it only with HTTPS.

### B1. What you need
- A **domain name** whose DNS you can change, such as `tests.example.com`.
- A **GitLab** that the instance can reach, with an empty project and a token: [GITLAB_SETUP.md, B1 and B2](GITLAB_SETUP.md#part-b-moving-to-enterprise-gitlab). Do not use the local GitLab of part A: other computers cannot reach it.
- A GitHub OAuth app as in [A2](#a2-create-the-github-login), but with the homepage `https://<domain>` and the callback URL `https://<domain>/api/auth/callback`.

### B2. Create the instance
*EC2 → Launch instance*:

| Setting | Value |
|---|---|
| Image | Ubuntu Server 24.04 LTS, **64-bit (x86)**. The published images do not run on Arm (Graviton) |
| Instance type | 4 vCPUs and 16 GB of memory, such as `m7i.xlarge` or `t3.xlarge` |
| Storage | 100 GB, `gp3`, encrypted |
| *Advanced → IAM instance profile* | None |
| *Advanced → Metadata version* | V2 only (token required) |
| *Advanced → Metadata response hop limit* | **1** |

> **Why the last three:** the app runs tests that agents wrote. Without a role and with a hop limit of 1, that code cannot get AWS credentials from the instance.

**Security group, inbound rules:**

| Port | Source | For |
|---|---|---|
| 22 | Your own IP address only | SSH |
| 443 | Your users | The app |
| 80 | Same as 443 | Sends browsers on to HTTPS |

- For a free certificate from **Let's Encrypt**, ports 80 and 443 must be open to everybody (`0.0.0.0/0`), because it checks the domain from changing addresses. Only people whom you allow can sign in.
- To open them only to your company's network, use your own certificate (see B5).
- If GitLab is to call the webhook, it must reach port 443 too. Otherwise leave `GITLAB_WEBHOOK_URL` empty, and the app asks GitLab every minute.

Allocate an **Elastic IP** and associate it with the instance, because its address otherwise changes with every stop. Create a DNS record of type `A` from your domain to that address, and wait until `nslookup <domain>` shows it.

### B3. Install Docker
```
ssh -i <key>.pem ubuntu@<domain>
```
On the instance:
```
sudo apt-get update && sudo apt-get install -y ca-certificates curl git openssl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt-get update && sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker ubuntu
exit
```
Connect again, so that the new group applies, and check it: `docker compose version` must show 2.24 or newer. Members of the group `docker` have full control over the instance.

### B4. Download and configure
Choose a version from the [tags](https://github.com/TheMaster58/cam-fullstack-testing/tags), and put your domain in the second line:
```
VERSION=v1.0.0-rc.2
DOMAIN=tests.example.com
git clone --branch $VERSION https://github.com/TheMaster58/cam-fullstack-testing.git && cd cam-fullstack-testing
cp .env.example .env && cp backend/.env.example backend/.env && chmod 600 .env backend/.env
printf '%s\n' "COMPOSE_FILE=docker-compose.yml:deploy/server.yml" "DOMAIN=$DOMAIN" "VERSION=$VERSION" >> .env
```
Create the passwords and the key with the [three commands of A3](#passwords), once. **Copy `CAM_SECRET_KEY` to your password manager:** without it, the secrets in a backup are lost.

Then edit `backend/.env`, for example with `nano`:

| Setting | Value |
|---|---|
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | From the OAuth app |
| `ADMIN_GITHUB_LOGINS` | GitHub logins of the admins, separated by commas |
| `ALLOWED_GITHUB_ORG` | Members of this organization can sign in. Empty: only the admins |
| `GITLAB_URL`, `GITLAB_PROJECT`, `GITLAB_TOKEN` | Your GitLab, the project's path, and its token |
| `GITLAB_WEBHOOK_SECRET` | A new random text: `openssl rand -hex 24` |
| `GITLAB_WEBHOOK_URL` | `https://<domain>/api/webhooks/gitlab`, or empty |

### B5. Only with certificates of your own
- **For the app:** put the certificate (with all intermediate ones) and its key in `deploy/https/`, and add this line to `.env`:
  ```
  TLS=tls /https/server.crt /https/server.key
  ```
- **For a GitLab with a private certificate authority:** put its file in `deploy/ca/`, and set `GITLAB_CA_BUNDLE=/company/<file>` in `backend/.env`.

### B6. Start the app
```
docker compose pull
docker compose up -d --wait
docker compose run --rm api python -m app.scripts.bootstrap_artifacts_repo
docker compose run --rm api python -m app.scripts.seed
curl https://$DOMAIN/api/health
```
Open `https://<domain>`, sign in, and continue with [*Set it up in the browser*](ADMIN_GUIDE.md#3-set-it-up-in-the-browser). The app starts by itself when the instance does.

### B7. Backups and updates
Save the database every night, with `crontab -e`:
```
0 2 * * * /home/ubuntu/cam-fullstack-testing/deploy/backup.sh
```
Copy the folder `backups/` to another place as well, since it is lost together with the instance. A snapshot of the EBS volume also works. Restoring and updating: [admin guide, 4 and 5](ADMIN_GUIDE.md#4-backups).

---

## If something does not work

| What you see | What to do |
|---|---|
| Any problem | `docker compose ps`, then `docker compose logs --tail 50 api worker-tests worker-agents` |
| `api` does not start | Its log names the settings that are missing or wrong |
| `password authentication failed for user "postgres"` | The database has an older password than `.env`: see the [README](../README.md#run-it) |
| `port is already allocated` | Another program uses the port. On your own computer, `WEB_PORT=8089` in `.env` changes that of the app. Port 8000 has to stay, because GitHub sends the browser there |
| GitHub: *redirect_uri is not associated with this application* | The callback URL of the OAuth app must match exactly |
| You cannot sign in | Your login must be in `ADMIN_GITHUB_LOGINS`, or you must be a member of `ALLOWED_GITHUB_ORG` |
| The browser warns about the certificate (EC2) | `docker compose logs https`. Usually the DNS record is missing, or ports 80 and 443 are not open to everybody |
| `no matching manifest for linux/arm64` | The instance has an Arm processor. Choose an x86 type |
| A run waits in the queue forever | `docker compose ps` must show both workers as `healthy` |
