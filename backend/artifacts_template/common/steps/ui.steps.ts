/** Simple steps for websites. Anything specific to a product belongs into its own steps folder. */
import { expect } from "@playwright/test";
import { Given, Then, When } from "../fixtures.ts";
import { join, onlyService, service } from "../services.ts";

Given("I open {string}", async ({ page }, path: string) => {
  await page.goto(join(onlyService("web"), path));
});
Given("I open {string} on {string}", async ({ page }, path: string, name: string) => {
  await page.goto(join(service(name), path));
});

When("I click the button {string}", async ({ page }, name: string) => {
  await page.getByRole("button", { name, exact: true }).click();
});
When("I click the link {string}", async ({ page }, name: string) => {
  await page.getByRole("link", { name, exact: true }).click();
});
When("I fill in {string} with {string}", async ({ page }, label: string, value: string) => {
  await page.getByLabel(label, { exact: true }).fill(value);
});

Then("I should see the heading {string}", async ({ page }, name: string) => {
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
});
Then("I should see the text {string}", async ({ page }, text: string) => {
  await expect(page.getByText(text).first()).toBeVisible();
});
Then("I should be on {string}", async ({ page }, path: string) => {
  await expect(page).toHaveURL(join(onlyService("web"), path));
});
