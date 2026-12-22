# CAM Fullstack Testing

AI agents write Playwright tests in BDD format, QA engineers review each agent's output as a GitLab merge request, and CAM Fullstack Testing runs the tests and keeps the results.

| Folder | Contents |
|---|---|
| [`backend/`](backend/) | FastAPI app, workers, migrations and the template of the test repository |
| [`frontend/`](frontend/) | React app |
| [`docs/`](docs/) | [GitLab setup](docs/GITLAB_SETUP.md) |

## Run it

With Docker (needs [`.env`](.env.example) and [`backend/.env`](backend/.env.example)):

```
docker compose up --build        # http://localhost:8088
```

After a login GitHub sends the browser to port 8000, so stop a backend that you started by hand on that port.

If your database is older than the passwords in `.env`, set the new one once:

```
docker compose up -d postgres
echo "ALTER USER postgres PASSWORD :'new'" | docker compose exec -T postgres sh -c 'psql -U postgres -v new="$POSTGRES_PASSWORD"'
```

For development, start [backend](backend/README.md) and [frontend](frontend/README.md) by hand; both reload when a file changes.

## Read more

- Design: [PLAN.md](PLAN.md)
- Implementation phases: [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)

Agents run through [CAM](https://github.com/TheMaster58/cam).
