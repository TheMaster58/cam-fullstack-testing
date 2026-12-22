---
description: How features, scenarios, tags and test data are written and named here. Use it whenever you plan, write or review tests.
---
# Files

- `products/<product>/features/api/<area>/<topic>.feature` or `features/ui/<area>/<topic>.feature`: one topic per file, names in lower case with `-`.
- Larger request bodies belong into `test-data/`, steps of the product into `steps/<topic>.steps.ts`.

# Tags

- Every feature has `@api` or `@ui` in front of `Feature:`. Only `@ui` starts a browser.
- `@smoke`: the few scenarios that must always work. At most three per feature.
- `@signed-out`: a website scenario that starts without the login.
- `@known-bug`: the product is wrong, and the scenario shows how it should be.

# Scenarios

- The title says what is true, not what is clicked: "A task needs a title", not "Test create task 2".
- One behaviour per scenario. Usually at most eight steps.
- `Given` is the situation, `When` the one action that matters, `Then` what can be seen afterwards.
- Check the result and not only the status: an error has a code, a new object has the values that were sent.
- Use `Scenario Outline` when only values differ, and `Background` only for steps that every scenario needs.
- Each scenario works alone and in any order. It creates its own data.
- Never wait for a fixed time.

# Example

```gherkin
@api
Feature: Orders

  Background:
    Given I am authenticated to "orders-api"

  @smoke
  Scenario: A new order can be read again
    When I send a POST request to "/v1/orders" with JSON body:
      """
      { "sku": "ABC-1", "quantity": 2 }
      """
    Then the response status should be 201
    When I save the response field "id" as "orderId"
    And I send a GET request to "/v1/orders/{orderId}"
    Then the response status should be 200
    And the response field "items[0].quantity" should equal 2
```
