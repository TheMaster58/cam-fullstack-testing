Feature: Trial

  Scenario: Page shows a heading
    Given a page with the heading "Hello"
    Then I see the heading "Hello"

  Scenario: Failing on purpose
    Given a page with the heading "Hello"
    Then I see the heading "Goodbye"

  Scenario: Test code looks for secrets
    When test code reads every process environment and the worktree's Git data
