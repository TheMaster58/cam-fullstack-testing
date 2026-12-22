# Tests written with CAM Fullstack Testing

Playwright tests in plain language ([playwright-bdd](https://vitalets.github.io/playwright-bdd/)). Agents write them, people review them in merge requests. They also run without CAM Fullstack Testing.

## Run the tests

Needs Node.js 22 or newer.

```
npm ci
npx playwright install chromium
npm test                                  # the example product
npm run report                            # opens the last report
```

For another product, set these variables first (in PowerShell: `$env:PRODUCT = "orders"`):

| Variable | Meaning |
|---|---|
| `PRODUCT` | Folder below `products/` |
| `CFT_SERVICES` | File with the addresses, like [`products/example/services.json`](products/example/services.json). Default: `services.json` in the product's folder |
| `TOKEN_<SERVICE>` | Access token, such as `TOKEN_ORDERS_API` for `orders-api`. Only for services whose `auth_type` is `client_credentials` or `static_bearer` |
| `UI_USER`, `UI_PASSWORD` | For websites whose `auth_type` is `ui_login` |

`npm test -- --grep @smoke` runs only some tests. `npm run check` finds mistakes in the TypeScript code.

## Where things are

```
common/                   shared by all products, changed only by people
products/<product>/
  features/api, features/ui    the scenarios
  steps/                       steps that only this product needs
  test-data/                   larger payloads
  login.ts                     how to sign in to the website
```

Tag every feature with `@api` or `@ui`. Scenarios without `@ui` run without a browser window.

## Steps for APIs

| Step | Notes |
|---|---|
| `Given I am authenticated to "orders-api"` | Chooses the service and adds its token |
| `Given I am not authenticated` | Same service, no token |
| `Given I am not authenticated to "orders-api"` | |
| `When I send a GET request to "/orders"` | Also `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD`, `OPTIONS`. The path is added to the service's address |
| `… with JSON body:` | Followed by the body in `"""` |
| `… with query:` | A table: name, value |
| `… with headers:` | A table: name, value |
| `Then the response status should be 201` | |
| `Then the response body should contain fields:` | A table of paths, such as `items[0].sku` |
| `Then the response field "status" should equal "NEW"` | Also `12.5`, `true`, `false`, `null`. `"12"` is a text, `12` a number |
| `Then the response field "id" should match "^\d+$"` | A regular expression |
| `When I save the response field "id" as "orderId"` | Later: `"/orders/{orderId}"` |

In a JSON body, `{orderId}` keeps the type of the saved value and `"{orderId}"` is always a text. If a product has only one API, it is chosen automatically.

## Steps for websites

| Step | Notes |
|---|---|
| `Given I open "/cart"` | `Given I open "/cart" on "shop"` if there are several websites |
| `When I click the button "Save"`, `When I click the link "Cart"` | The exact name |
| `When I fill in "Email" with "a@b.example"` | The field's label |
| `Then I should see the heading "Cart"` | |
| `Then I should see the text "Saved"` | |
| `Then I should be on "/cart"` | |

## Signing in to a website

`products/<product>/login.ts` signs in once, before the tests. They all start with that session, except scenarios with the tag `@signed-out`.

```ts
import type { Page } from "@playwright/test";

export async function login(page: Page, { user, password }: { user: string; password: string }) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("heading", { name: "Welcome" }).waitFor(); // only now is the session complete
}
```

**Never type a real password in a scenario or a step.** Playwright records everything that a test types, and the reports show it. The recordings of failed website tests also contain the session of the test user, so use accounts that exist only for testing.

## Own steps

```ts
import { expect } from "@playwright/test";
import { Then } from "../../../common/fixtures.ts";

Then("the cart should be empty", async ({ page }) => {
  await expect(page.getByRole("listitem")).toHaveCount(0);
});
```

Steps can use `page` (the browser) and `api` (requests, answers and saved values, see [`common/api.ts`](common/api.ts)).
