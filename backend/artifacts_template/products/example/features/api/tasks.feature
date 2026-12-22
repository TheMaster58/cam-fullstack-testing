@api @smoke
Feature: Tasks API

  Scenario: A new task can be read again
    When I send a POST request to "/tasks" with JSON body:
      """
      { "title": "Write a test" }
      """
    Then the response status should be 201
    And the response body should contain fields:
      | id | title | done |
    When I save the response field "id" as "taskId"
    And I send a GET request to "/tasks/{taskId}"
    Then the response status should be 200
    And the response field "title" should equal "Write a test"
    And the response field "done" should equal false

  Scenario: A task needs a title
    When I send a POST request to "/tasks" with JSON body:
      """
      { "title": "" }
      """
    Then the response status should be 400
    And the response field "error.code" should equal "TITLE_MISSING"
