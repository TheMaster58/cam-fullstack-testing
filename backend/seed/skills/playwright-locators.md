---
description: How to test websites here - the common steps, how to find elements, how to wait, and how the login works. Use it for every scenario with the tag @ui.
---
# Common steps

```gherkin
Given I open "/cart"
Given I open "/cart" on "shop"
When I click the button "Save"
When I click the link "Cart"
When I fill in "Email" with "a@b.example"
Then I should see the heading "Cart"
Then I should see the text "Saved"
Then I should be on "/cart"
```

# Own steps

Put them into the product's `steps` folder:

```ts
import { expect } from "@playwright/test";
import { Then } from "../../../common/fixtures.ts";

Then("the cart should have {int} items", async ({ page }, count: number) => {
  await expect(page.getByRole("list", { name: "Cart" }).getByRole("listitem")).toHaveCount(count);
});
```

Find elements like a person does, in this order:

1. `getByRole` with the accessible name
2. `getByLabel` for fields
3. `getByText` for texts that are not controls
4. `getByTestId` if nothing else is unique

Do not use CSS classes, XPath, or positions such as `.nth(3)`. If several elements match, first find the region around the right one.

# Waiting

`await expect(locator).toBeVisible()` waits by itself. Never use `page.waitForTimeout` or `networkidle`. Do not read a value and compare it afterwards: use `toHaveText`, `toHaveValue` or `toHaveCount`, which try again.

# Login

`products/<product>/login.ts` signs in once, before the tests. Never type a password in a step. Scenarios with the tag `@signed-out` start without the login. The shape of the file is in `README.md`.
