from pathlib import Path
from typing import Any

from app.redact import Redactor
from app.report import collect, parse_report

OUTPUT = Path("/data/run/output").absolute()


def result(status: str = "passed", **values: Any) -> dict[str, Any]:
    return {"status": status, "duration": 10, "errors": [], "steps": [], "attachments": []} | values


def spec(title: str, outcome: str, *results: dict[str, Any], tags: tuple[str, ...] = ()) -> dict[str, Any]:
    test = {"projectName": "api", "status": outcome, "results": list(results)}
    return {"title": title, "tags": list(tags), "tests": [test]}


def report(*specs: dict[str, Any], inner: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    file = "products/orders/features/api/create.feature.spec.js"
    feature = {"title": "Create orders", "file": file, "specs": list(specs), "suites": inner or []}
    return {"suites": [{"title": file, "file": file, "specs": [], "suites": [feature]}]}


FAILED = result(
    "failed",
    errors=[{"message": "\x1b[31mexpected 201\x1b[39m, got 500"}, {"message": "second"}],
    steps=[{"title": "When I send"}, {"title": "Then the status is 201", "error": {"message": "x"}}],
    attachments=[
        {"name": "screenshot", "contentType": "image/png", "path": str(OUTPUT / "attachments/a b/x.png")},
        {"name": "requests", "contentType": "text/plain", "body": "R0VU"},
        {"name": "evil", "contentType": "text/plain", "path": str(OUTPUT / "../../secret")},
    ],
)


def test_statuses() -> None:
    found = parse_report(
        report(
            spec("good", "expected", result(), tags=("smoke", "api")),
            spec("bad", "unexpected", FAILED, FAILED),
            spec("shaky", "flaky", FAILED, result()),
            spec("left out", "skipped", result("skipped")),
            spec("stopped", "skipped", result("interrupted")),
            spec("never started", "skipped"),
        ),
        OUTPUT,
    )
    statuses = {r.scenario_name: str(r.status) for r in found}
    assert statuses == {
        "good": "passed",
        "bad": "failed",
        "shaky": "flaky",
        "left out": "skipped",
        "stopped": "not_run",
        "never started": "not_run",
    }
    good, bad, shaky = found[:3]
    assert (good.project, good.feature_name, good.feature_path) == (
        "api",
        "Create orders",
        "products/orders/features/api/create.feature",
    )
    assert good.tags == ["@smoke", "@api"]
    assert (good.failed_step, good.error_message, good.attachments, good.retries) == (None, None, [], 0)
    assert (bad.failed_step, bad.retries, bad.duration_ms) == ("Then the status is 201", 1, 20)
    assert bad.error_message == "expected 201, got 500\n\nsecond"
    assert (
        bad.attachments
        == [{"name": "screenshot", "content_type": "image/png", "path": "attachments/a b/x.png"}] * 1
    )
    assert shaky.failed_step == "Then the status is 201"  # why it is flaky


def test_outlines_and_rules() -> None:
    inner = [
        {"title": "numbers <n>", "specs": [spec("numbers 200", "expected", result())]},
        {"title": "Totals", "specs": [spec("Example #1", "expected", result())]},
    ]
    names = [r.scenario_name for r in parse_report(report(inner=inner), OUTPUT)]
    assert names == ["numbers 200", "Totals > Example #1"]


def test_a_report_without_tests() -> None:
    assert parse_report({"suites": [], "errors": [{"message": "No tests found"}]}, OUTPUT) == []


def test_long_messages_are_cut() -> None:
    long = result("failed", errors=[{"message": "x" * 100_000}])
    [found] = parse_report(report(spec("bad", "unexpected", long)), OUTPUT)
    assert found.error_message and len(found.error_message) < 11_000


def test_redaction() -> None:
    redact = Redactor(['pa"ss<1>', "abcd", "abcdef", "", "x", "first line of a key\nsecond line of a key"])
    assert redact('say pa"ss<1>!') == "say ***!"
    assert redact('{"a": "pa\\"ss<1>"}') == '{"a": "***"}'
    assert redact("<a>pa&quot;ss&lt;1&gt;</a>") == "<a>***</a>"
    assert redact("abcdef") == "***"
    assert redact("x-ray") == "x-ray"  # a value of one letter would make everything unreadable
    assert redact("second line of a key") == "***"  # logs come line by line
    redact.add("later")
    assert redact("see you later") == "see you ***"


def test_only_plain_files_are_collected(tmp_path: Path) -> None:
    source, target = tmp_path / "output", tmp_path / "kept" / "7"
    (source / "html/data").mkdir(parents=True)
    (source / "html/index.html").write_text("<html>")
    (source / "html/data/shot.png").write_bytes(b"\x89PNG secret-1")
    (source / "report.json").write_text('{"env": "secret-1"}')
    (tmp_path / "private").write_text("worker's settings")
    (tmp_path / "folder").mkdir()
    (tmp_path / "folder/inside").write_text("private too")
    links = 0
    for name, to in (("link.txt", "private"), ("linked", "folder")):
        try:
            (source / name).symlink_to(tmp_path / to, target_is_directory=to == "folder")
            links += 1
        except OSError:
            pass  # Windows needs extra rights; CI covers it
    try:
        (source / "hard.txt").hardlink_to(tmp_path / "private")
    except OSError:
        links -= 1
    collect(source, target, Redactor(["secret-1"]))
    kept = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
    assert kept == {"html/index.html", "html/data/shot.png", "report.json"}
    assert (target / "report.json").read_text() == '{"env": "***"}'
    assert (target / "html/data/shot.png").read_bytes() == b"\x89PNG secret-1"  # not text
