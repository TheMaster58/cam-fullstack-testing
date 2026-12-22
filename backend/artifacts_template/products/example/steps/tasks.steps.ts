import { expect } from "@playwright/test";
import { Then } from "../../../common/fixtures.ts";

Then("the list should contain {string}", async ({ page }, title: string) => {
  await expect(page.getByRole("listitem").filter({ hasText: title })).toBeVisible();
});
