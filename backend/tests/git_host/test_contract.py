"""What the rest of the app may expect from every GitHost."""

import pytest

from app.git_host.base import GitHostError, MRState
from tests.git_host.conftest import Remote


async def test_open_and_merge(remote: Remote) -> None:
    host = remote.host
    branch, sha = await remote.push({"a file.txt": "hello\n", "README.md": "one\n2\nthree\n"})
    labels = ["cam-fullstack-testing", "product::orders"]
    mr = await host.open_mr(branch, remote.target, "Add a file", "Some *text*", labels)
    assert (mr.state, mr.source_branch, mr.target_branch, mr.title) == (
        MRState.opened,
        branch,
        remote.target,
        "Add a file",
    )
    assert mr.sha == sha and not mr.draft and mr.merge_sha is None and str(mr.iid) in mr.web_url

    diff = {d.path: d for d in await host.mr_diff(mr.iid)}
    assert (diff["a file.txt"].change, diff["README.md"].change) == ("added", "modified")
    assert "+hello" in diff["a file.txt"].text
    assert "-two\n+2\n" in diff["README.md"].text

    merged = await host.merge(mr.iid, "Merge it\n\nReviewed-by: rita", sha)
    assert merged.state == MRState.merged and merged.merge_sha
    assert (await host.get_mr(mr.iid)).merge_sha == merged.merge_sha
    await remote.repo.fetch()
    assert await remote.repo.resolve(remote.target) == merged.merge_sha
    assert await remote.repo.read(merged.merge_sha, "a file.txt") == b"hello\n"
    assert await remote.repo.message(merged.merge_sha) == "Merge it\n\nReviewed-by: rita"
    with pytest.raises(GitHostError):  # the source branch is gone
        await remote.repo.resolve(branch)
    with pytest.raises(GitHostError):
        await host.merge(mr.iid, "Again", sha)


async def test_only_what_the_reviewer_saw_is_merged(remote: Remote) -> None:
    branch, seen = await remote.push({"a.txt": "1\n"})
    mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
    _, newer = await remote.push({"a.txt": "2\n"}, branch=branch, start=branch)
    with pytest.raises(GitHostError) as caught:
        await remote.host.merge(mr.iid, "M", seen)
    assert (caught.value.status, caught.value.code) == (409, "branch_moved")
    assert (await remote.host.get_mr(mr.iid)).state == MRState.opened
    assert (await remote.host.merge(mr.iid, "M", newer)).state == MRState.merged


async def test_find_the_open_one_of_a_branch(remote: Remote) -> None:
    branch, _ = await remote.push({"a.txt": "1\n"})
    assert await remote.host.find_mr(branch) is None
    mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
    found = await remote.host.find_mr(branch)
    assert found and found.iid == mr.iid
    await remote.host.close(mr.iid)
    assert await remote.host.find_mr(branch) is None


async def test_ask_a_reviewer(remote: Remote) -> None:
    branch, _ = await remote.push({"a.txt": "1\n"})
    mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
    assert await remote.host.ask_reviewer(mr.iid, "rita.reviewer")
    assert not await remote.host.ask_reviewer(mr.iid, "nobody-with-this-name")
    assert await remote.reviewer.asked(mr.iid) == ["rita.reviewer"]


async def test_drafts_cannot_be_merged(remote: Remote) -> None:
    branch, sha = await remote.push({"a.txt": "1\n"})
    mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
    for _ in range(2):  # repeating it changes nothing
        await remote.host.set_draft(mr.iid, True)
    draft = await remote.host.get_mr(mr.iid)
    assert draft.draft and draft.title == "A"
    with pytest.raises(GitHostError) as caught:
        await remote.host.merge(mr.iid, "M", sha)
    assert caught.value.status == 409
    await remote.host.set_draft(mr.iid, False)
    assert (await remote.host.merge(mr.iid, "M", sha)).state == MRState.merged


async def test_close(remote: Remote) -> None:
    branch, _ = await remote.push({"a.txt": "1\n"})
    mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
    await remote.host.close(mr.iid)
    assert (await remote.host.get_mr(mr.iid)).state == MRState.closed
    await remote.host.close(mr.iid)
    await remote.host.delete_branch(branch)
    await remote.host.delete_branch(branch)
    await remote.repo.fetch()
    with pytest.raises(GitHostError):
        await remote.repo.resolve(branch)


async def test_comments_of_reviewers(remote: Remote) -> None:
    branch, _ = await remote.push({"README.md": "one\n2\nthree\n"})
    mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
    await remote.host.comment(mr.iid, "Run 7 finished")  # our own: not feedback
    await remote.reviewer.comment(mr.iid, "Please add a test")
    await remote.reviewer.thread(mr.iid, "Why 2?", "README.md", 2)
    await remote.reviewer.thread(mr.iid, "Solved", "README.md", 2, resolved=True)
    notes = await remote.host.mr_discussions(mr.iid)
    assert [(n.body, n.path, n.line) for n in notes] == [
        ("Please add a test", None, None),
        ("Why 2?", "README.md", 2),
    ]
    assert notes[0].author and notes[0].author == notes[1].author


async def test_conflict_and_rebase(remote: Remote) -> None:
    host = remote.host
    old = await remote.repo.resolve(remote.target)
    first, first_sha = await remote.push({"README.md": "one\nA\nthree\n"}, start=old)
    conflicting, conflicting_sha = await remote.push({"README.md": "one\nB\nthree\n"}, start=old)
    harmless, harmless_sha = await remote.push({"b.txt": "b\n"}, start=old)
    mrs = [await host.open_mr(b, remote.target, b, "", []) for b in (first, conflicting, harmless)]
    await host.merge(mrs[0].iid, "M", first_sha)

    assert (await host.get_mr(mrs[1].iid)).has_conflicts
    with pytest.raises(GitHostError) as caught:
        await host.merge(mrs[1].iid, "M", conflicting_sha)
    assert caught.value.code == "not_mergeable" and "conflict" in caught.value.message
    with pytest.raises(GitHostError) as caught:
        await host.rebase(mrs[1].iid)
    assert caught.value.status == 409

    assert not (await host.get_mr(mrs[2].iid)).has_conflicts
    await host.rebase(mrs[2].iid)
    rebased = await host.get_mr(mrs[2].iid)
    assert rebased.sha != harmless_sha
    await remote.repo.fetch()
    assert await remote.repo.read(rebased.sha, "README.md") == b"one\nA\nthree\n"
    assert (await host.merge(mrs[2].iid, "M", rebased.sha)).state == MRState.merged


async def test_mistakes(remote: Remote) -> None:
    with pytest.raises(GitHostError) as caught:
        await remote.host.get_mr(999_999)
    assert caught.value.status == 404
    branch, _ = await remote.push({"a.txt": "1\n"})
    await remote.host.open_mr(branch, remote.target, "A", "", [])
    with pytest.raises(GitHostError) as caught:
        await remote.host.open_mr(branch, remote.target, "Again", "", [])
    assert caught.value.status == 409


async def test_who_decided(remote: Remote) -> None:
    for decide in ("merge", "close"):
        branch, sha = await remote.push({f"{decide}.txt": "1\n"})
        mr = await remote.host.open_mr(branch, remote.target, decide, "", [])
        assert mr.decided_by is None
        await (remote.host.merge(mr.iid, "M", sha) if decide == "merge" else remote.host.close(mr.iid))
        assert (await remote.host.get_mr(mr.iid)).decided_by


async def test_the_diff_stays_after_a_merge(remote: Remote) -> None:
    branch, sha = await remote.push({"kept.txt": "1\n"})
    mr = await remote.host.open_mr(branch, remote.target, "A", "", [])
    before = await remote.host.mr_diff(mr.iid)
    await remote.host.merge(mr.iid, "M", sha)
    assert [d.path for d in before] == ["kept.txt"]
    assert await remote.host.mr_diff(mr.iid) == before


async def test_when_the_token_expires(remote: Remote) -> None:
    expires = await remote.host.token_expires()
    assert expires is None or expires.year > 2000
