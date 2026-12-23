# CAM Fullstack Testing

AI agents write Playwright tests in BDD format, QA engineers review each agent's output as a GitLab merge request, and CAM Fullstack Testing runs the tests and keeps the results.

| Folder | Contents |
|---|---|
| [`backend/`](backend/) | FastAPI app, workers, migrations and the template of the test repository |
| [`frontend/`](frontend/) | React app |
| [`docs/`](docs/) | [Installation](docs/INSTALL.md), [user guide](docs/USER_GUIDE.md), [admin guide](docs/ADMIN_GUIDE.md) and [GitLab setup](docs/GITLAB_SETUP.md) |
| [`deploy/`](deploy/) | What a server needs in addition: HTTPS, backup and restore |

## Run it

**First time:** [step by step with Docker](docs/INSTALL.md), on your own computer or on AWS EC2.

After that, with Docker (needs [`.env`](.env.example) and [`backend/.env`](backend/.env.example)):

```
docker compose up --build        # http://localhost:8088
```

After a login GitHub sends the browser to port 8000, so stop a backend that you started by hand on that port.

If your database is older than the passwords in `.env`, set the new one once:

```
docker compose up -d postgres
echo "ALTER USER postgres PASSWORD :'new'" | docker compose exec -T postgres sh -c 'psql -U postgres -v new="$POSTGRES_PASSWORD"'
```

On a server, with HTTPS: see the [admin guide](docs/ADMIN_GUIDE.md).

For development, start [backend](backend/README.md) and [frontend](frontend/README.md) by hand; both reload when a file changes.

## Read more

- Design: [PLAN.md](PLAN.md)
- Implementation phases: [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)

Agents run through [CAM](https://github.com/TheMaster58/cam).
