---
description: All common steps for testing APIs, with their exact wording. Use it before you write or review a scenario for an API, and before you add a step of your own.
---
The wording must match exactly. These steps are in `common/steps/api.steps.ts`, which you cannot change.

# Who is asking

```gherkin
Given I am authenticated to "orders-api"
Given I am not authenticated
Given I am not authenticated to "orders-api"
```

The name is a service of the product. The token is added for you. If the product has only one API, requests without one of these steps go there, without a token.

# Requests

```gherkin
When I send a GET request to "/v1/orders"
When I send a POST request to "/v1/orders" with JSON body:
  """
  { "sku": "ABC-1" }
  """
When I send a GET request to "/v1/orders" with query:
  | status | NEW |
  | limit  | 10  |
When I send a GET request to "/v1/orders" with headers:
  | X-Tenant | acme |
```

GET, POST, PUT, PATCH, DELETE, HEAD and OPTIONS are possible. The path is added to the service's address. Tables have no header row.

# Checks

```gherkin
Then the response status should be 201
Then the response body should contain fields:
  | id | items[0].sku |
Then the response field "status" should equal "NEW"
Then the response field "id" should match "^ord-\d+$"
```

`"12"` is a text and `12` a number; `true`, `false` and `null` are possible too.

# Using an answer later

```gherkin
When I save the response field "id" as "orderId"
When I send a GET request to "/v1/orders/{orderId}"
```

In a JSON body, `{orderId}` keeps the type of the saved value and `"{orderId}"` is always a text.
