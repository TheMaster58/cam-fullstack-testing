import pytest

from app.rules import Change, check_changes, check_links, find_secrets

STEP = "products/orders/runs/2026-12-22_r7_smoke/02-writer"


@pytest.mark.parametrize(
    "path",
    [
        "products/orders/features/api/a.feature",
        "products/orders/README.md",
        "products/orders/login.ts",
        f"{STEP}/test-plan.md",
    ],
)
def test_allowed(path: str) -> None:
    assert check_changes({path: "added"}, "orders", STEP) == []


@pytest.mark.parametrize(
    "path",
    [
        "package.json",
        "common/login.ts",
        ".gitlab-ci.yml",
        "products/billing/features/a.feature",
        "products/orders",
        "products/orders-2/a.feature",
        "Products/orders/a.feature",
        "products/orders/runs/2026-12-22_r7_smoke/run.yaml",
        "products/orders/runs/2026-12-22_r7_smoke/01-planner/test-plan.md",
        "products/orders/runs/2026-12-22_r7_smoke/02-writer-2/x.md",
        "products/orders/runs/x.md",
    ],
)
@pytest.mark.parametrize("change", ["added", "modified", "deleted"])
def test_refused(path: str, change: str) -> None:
    [problem] = check_changes({path: change, "products/orders/a.md": "added"}, "orders", STEP)
    assert path in problem and "products/orders/" in problem


def test_links() -> None:
    def problems(path: str, target: str | None) -> list[str]:
        return check_links([Change(path, "added", target)], "orders", STEP)

    here = "products/orders/test-data/a.json"
    assert problems(here, None) == []
    assert problems(here, "b.json") == [] and problems(here, "../README.md") == []
    for target in ("/etc/passwd", "../../../common/login.ts", "../../billing/x", "C:\\x", "..\\..\\x", ""):
        [problem] = problems(here, target)
        assert here in problem


DIFF = """diff --git a/products/orders/a.ts b/products/orders/a.ts
--- a/products/orders/a.ts
+++ b/products/orders/a.ts
@@ -3 +3,2 @@ context
-old pa55word!
+fine
+const p = "pa55word!";
@@ -10,0 +12 @@
+++ counter; "pa55word!"
diff --git a/b.json b/b.json
--- /dev/null
+++ b/b.json
@@ -0,0 +1 @@
+{"t": "TOKEN"}
\\ No newline at end of file
"""


def test_known_secrets() -> None:
    problems = find_secrets(DIFF, ["pa55word!", ""])
    assert len(problems) == 2
    assert "line 4" in problems[0] and "line 12" in problems[1]
    assert all("products/orders/a.ts" in p and "pa55word!" not in p for p in problems)


@pytest.mark.parametrize(
    "token",
    [
        "ghp_0123456789abcdefghij",
        "github_pat_0123456789abcdefghij",
        "glpat-0123456789abcdefghij",
        "AKIAIOSFODNN7EXAMPLE",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc",
        "-----BEGIN RSA PRIVATE KEY-----",
    ],
)
def test_what_looks_like_a_token(token: str) -> None:
    [problem] = find_secrets(DIFF.replace("TOKEN", token), [])
    assert "b.json" in problem and "line 1" in problem and token not in problem


def test_what_tests_usually_contain_is_fine() -> None:
    usual = 'Authorization: Bearer not-a-real-token and "password": "wrong" for task-management-flow'
    assert find_secrets(DIFF.replace("TOKEN", usual), []) == []
