/** What the example tests: a list of tasks, as an API and as a page. */
import { createServer } from "node:http";

const tasks = [];
const PAGE = `<!doctype html><title>Tasks</title><h1>Tasks</h1>
<form><label>New task <input name="title"></label> <button>Add</button></form><ul></ul>
<script>
  document.querySelector("form").onsubmit = (event) => {
    event.preventDefault();
    const item = document.createElement("li");
    item.textContent = new FormData(event.target).get("title");
    document.querySelector("ul").append(item);
    event.target.reset();
  };
</script>`;

createServer(async (request, response) => {
  const json = (status, body) =>
    response.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(body));
  const [, id] = request.url.match(/^\/api\/tasks\/(\d+)$/) ?? [];
  if (request.url === "/") return response.writeHead(200, { "Content-Type": "text/html" }).end(PAGE);
  if (request.url === "/api/tasks" && request.method === "POST") {
    let body = "";
    for await (const chunk of request) body += chunk;
    const { title } = JSON.parse(body);
    if (!title) return json(400, { error: { code: "TITLE_MISSING" } });
    const task = { id: tasks.length + 1, title, done: false };
    tasks.push(task);
    return json(201, task);
  }
  if (id && tasks[id - 1]) return json(200, tasks[id - 1]);
  json(404, { error: { code: "NOT_FOUND" } });
}).listen(4010);
