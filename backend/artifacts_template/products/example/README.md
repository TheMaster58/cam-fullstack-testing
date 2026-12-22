# Example product

A tiny task list, so that the project can be tried without any settings. `demo-server.mjs` is started automatically. Delete this folder when you no longer need it.

In CAM Fullstack Testing, add a product with the short name `example` and these services, both without a login:

| Service | Kind | Address |
|---|---|---|
| `tasks-api` | API | `http://localhost:4010/api` |
| `tasks-web` | Website | `http://localhost:4010` |

*Save and test* cannot reach them, because the server only runs during the tests.
