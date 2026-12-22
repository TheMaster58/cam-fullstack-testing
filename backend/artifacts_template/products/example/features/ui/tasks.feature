@ui @smoke
Feature: Task list

  Scenario: Add a task
    Given I open "/"
    When I fill in "New task" with "Buy milk"
    And I click the button "Add"
    Then the list should contain "Buy milk"
