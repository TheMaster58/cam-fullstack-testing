# CAM Fullstack Testing

AI agents write Playwright tests in BDD format, QA engineers review each agent's output as a GitLab merge request, and CAM Fullstack Testing runs the tests and keeps the results.

| Folder | Contents |
|---|---|
| [`backend/`](backend/) | FastAPI app, workers, migrations and the template of the test repository |
| [`frontend/`](frontend/) | React app |
| [`docs/`](docs/) | [GitLab setup](docs/GITLAB_SETUP.md) |

- Design: [PLAN.md](PLAN.md)
- Implementation phases: [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)

Agents run through [CAM](https://github.com/TheMaster58/cam).
