# User guide for QA engineers

CAM Fullstack Testing does two things: it **runs** Playwright tests against an environment and keeps the results, and it lets AI agents **write** such tests, which you review step by step.

## Sign in
Choose *Sign in with GitHub*. You need no GitLab account. New users are **viewers**, who can see everything but change nothing. To start runs and review, ask an admin for the role **qa**. To generate tests, your GitHub account also needs access to Copilot, because agents work with the account of whoever starts the run.

## The words
| Word | Meaning |
|---|---|
| Environment | Where the product runs, such as `qa` or `uat` |
| Product, service | What is tested, and its APIs and websites. Each service has an address and a login per environment |
| Suite | A choice of a product's scenarios, by tag, plus a description of what to test |
| Run | One execution of a suite, or one time that agents write tests for it |

## Run tests
1. Open *Products*, your product, *Suites*, and click **Run** next to a suite. *New suite* creates one.
2. Choose the environment. *Version* can stay empty: then the tests on the main branch run.
3. The run's page shows the progress, and then each scenario with its error, screenshots, trace and history.

Tags such as `@smoke and not @slow` select the scenarios of a suite. Scenarios with `@ui` are website tests, all others API tests. A suite marked *Changes data* never runs in production.

Every result shows the commit, the environment and who started the run. Reports, screenshots and traces are deleted after a while (30 days, unless your admin changed it); the results stay.

## Let agents write tests
1. The suite needs a *Pipeline* (the agents, in their order) and should say *What to test*: what the product should do, and what matters most. The better this text, the better the tests.
2. Click **Generate**, choose the environment in which the agents may try out their tests, and add instructions for this run if you like. Production is not possible.
3. The agents work one after another, usually a planner, a writer and a reviewer. **After each step the run waits for you.** Nothing continues before somebody has approved the step.

You are told in the app (the bell at the top) when a step waits for you. *My reviews* on the start page lists them all.

## Review a step
Open the run and the step. *Result* is the agent's report, *Changes* shows the files, *Comments* what others wrote, and *Activity* everything that the agent did.

| Button | What happens |
|---|---|
| **Approve & merge** | Exactly the version that you see becomes part of the main branch, and the next agent starts |
| **Request changes** | The agent improves its work with your feedback, and with the comments if you want. It stays the same merge request |
| *Edit* at a file in *Changes* | You correct something small yourself |
| **Re-run on latest main** | The agent works again on the newest main branch. You can let it start from nothing |
| **Rebase** | Puts the changes on top of the newest main branch, without the agent |
| **Reject** | The run ends, and nothing is merged |

What to look at: Does each scenario test something that matters? Would it fail if the product were broken? Is anything missing from the plan? Would it change data that others need?

**In GitLab instead:** *Open in GitLab* leads to the merge request. Merging it there does the same as *Approve & merge*, and closing it the same as *Reject*. It can take a minute until the app notices.

**"Waiting for 1 approval in GitLab":** your company requires approvals there. Somebody has to approve the merge request in GitLab, and then *Approve & merge* works. If an admin has entered your GitLab name, GitLab asks you to review the runs that you start.

## When something goes wrong
| You see | What to do |
|---|---|
| *It cannot be merged now: There are conflicts...* | Somebody changed the same files. *Re-run on latest main* |
| *There is a newer commit than the one you see* | *Show the new version*, and review that |
| The step has failed | Read *What went wrong*. Sign in again if it is about your GitHub login. Then re-run the step |
| Every scenario fails with a login error | An admin opens the settings of the service in this environment and clicks *Save and test* |
| *You have reached the limit of active runs* | Wait until one is finished, or stop one |
| A scenario fails only sometimes | *Trends* lists such scenarios, and the slowest ones |
