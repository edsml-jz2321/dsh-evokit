"""Durability and family boundaries for private strategy learning."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from evokit.library import StrategyLibrary
from evokit.storage import Ledger, digest

NEUTRAL = {"version": digest(""), "instructions": ""}


def evidence(text, trial="trial-1"):
    return {
        "trial_id": trial,
        "verdict": "confirmed",
        "selection_net": 2.5,
        "confirmation_net": 1,
        "reviewed": True,
        "candidate": digest(text),
    }


def test_episodes_preserve_order_and_decisions_without_entering_active_strategy(tmp_path):
    library = StrategyLibrary(tmp_path, "letters")
    assert library.family == "letters" and library.directory == tmp_path.resolve() / "letters"
    assert library.current() == NEUTRAL and library.experiences() == []
    sample = {"decision": "human", "phase": "accepted", "files": {"one": "private draft"}}
    library.record("first", sample)
    path = library.directory / "experiences.jsonl"
    original = path.read_bytes()
    sample["files"]["one"] = "changed"
    with pytest.raises(ValueError, match="Conflicting") as error:
        library.record("first", sample)
    assert "private draft" not in str(error.value)
    sample["files"]["one"] = "private draft"
    library.record("first", dict(reversed(list(sample.items()))))
    assert path.read_bytes() == original
    second = {"decision": "automated", "phase": "rejected"}
    library.record("second", second)
    assert path.read_bytes().startswith(original)
    rows = library.experiences()
    assert rows == [{"job_id": "first", **sample}, {"job_id": "second", **second}]
    rows[0]["files"]["one"] = "edited copy"
    reopened = StrategyLibrary(tmp_path, "letters")
    assert reopened.experiences()[0]["files"]["one"] == "private draft"
    assert reopened.current() == NEUTRAL
    other = StrategyLibrary(tmp_path, "reports")
    assert other.experiences() == []
    other.record("first", second)
    assert len(other.experiences()) == 1


def test_publication_replay_never_rolls_back_later_trials(tmp_path):
    library = StrategyLibrary(tmp_path, "reports")
    a, b = "Sort lines", "Sort and deduplicate lines"
    first = library.publish(NEUTRAL["version"], a, evidence=evidence(a))
    assert first == {"version": digest(a), "instructions": a}
    path = library.directory / "strategies.jsonl"
    prefix = path.read_bytes()
    with pytest.raises(ValueError, match="unchanged"):
        library.publish(first["version"], a, evidence=evidence(a, "no-change"))
    with pytest.raises(ValueError, match="Stale"):
        library.publish(NEUTRAL["version"], b, evidence=evidence(b, "stale"))
    with pytest.raises(ValueError, match="trial_id"):
        library.publish(first["version"], b, evidence=evidence(b))
    assert path.read_bytes() == prefix
    second = library.publish(first["version"], b, evidence=evidence(b, "trial-2"))
    committed = path.read_bytes()
    assert committed.startswith(prefix)
    reopened = StrategyLibrary(tmp_path, "reports")
    assert reopened.publish(NEUTRAL["version"], a, evidence=evidence(a)) == first
    assert path.read_bytes() == committed
    assert reopened.current() == second == {"version": digest(b), "instructions": b}
    assert StrategyLibrary(tmp_path, "letters").current() == NEUTRAL


@pytest.mark.parametrize(
    "changes",
    [
        {"trial_id": "../trial"},
        {"trial_id": ""},
        {"verdict": "approved"},
        {"candidate": digest("other")},
        {"reviewed": 1},
        {"reviewed": False},
        {"selection_net": True},
        {"selection_net": 0},
        {"selection_net": float("inf")},
        {"confirmation_net": -1},
        {"confirmation_net": float("nan")},
        {"confirmation_net": "1"},
        {"extra": "private material"},
    ],
)
def test_only_reviewed_confirmed_positive_evidence_is_accepted(tmp_path, changes):
    library = StrategyLibrary(tmp_path, "letters")
    proof = evidence("proofread")
    with pytest.raises(ValueError):
        library.publish(NEUTRAL["version"], "proofread", evidence={**proof, **changes})
    assert library.current() == NEUTRAL


@pytest.mark.parametrize("text", ["", "   \n", "bad\0rule", "x" * 4097])
def test_reject_invalid_instructions(tmp_path, text):
    library = StrategyLibrary(tmp_path, "letters")
    with pytest.raises(ValueError):
        library.publish(NEUTRAL["version"], text, evidence=evidence(text))


def test_incomplete_evidence_and_invalid_experience_fail_before_writes(tmp_path):
    library = StrategyLibrary(tmp_path, "letters")
    proof = evidence("proofread")
    for key in proof:
        with pytest.raises(ValueError):
            incomplete = {k: v for k, v in proof.items() if k != key}
            library.publish(NEUTRAL["version"], "proofread", evidence=incomplete)
    for value in ({"job_id": "override"}, {"score": float("nan")}, {1: 2}, []):
        with pytest.raises(ValueError):
            library.record("first", value)
    with pytest.raises(ValueError):
        library.record("bad/job", {})
    assert not list(library.directory.glob("*.jsonl"))


def test_only_one_writer_can_publish_from_a_shared_baseline(tmp_path):
    barrier = Barrier(2)

    def publish(name):
        library = StrategyLibrary(tmp_path, "reports")
        library.record("same-job", {"decision": "human"})
        parent = library.current()["version"]
        barrier.wait(timeout=10)
        try:
            return library.publish(parent, name, evidence=evidence(name, name))
        except ValueError as error:
            assert "Stale" in str(error)
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(publish, ["sort", "count"]))
    library = StrategyLibrary(tmp_path, "reports")
    assert results.count(None) == 1 and library.current() in results
    assert library.experiences() == [{"job_id": "same-job", "decision": "human"}]


def test_strategy_lookup_is_independent_of_the_private_archive(tmp_path):
    library = StrategyLibrary(tmp_path, "reports")
    library.record("one", {"feedback": "private notes"})
    active = library.publish(NEUTRAL["version"], "sort", evidence=evidence("sort"))
    path = library.directory / "experiences.jsonl"
    path.write_bytes(path.read_bytes().replace(b"private notes", b"other content"))
    assert StrategyLibrary(tmp_path, "reports").current() == active
    with pytest.raises(ValueError, match="integrity"):
        library.experiences()
    with pytest.raises(ValueError, match="integrity"):
        library.record("two", {})


def test_incomplete_or_semantically_duplicate_publications_are_refused(tmp_path):
    library = StrategyLibrary(tmp_path, "reports")
    library.publish(NEUTRAL["version"], "sort", evidence=evidence("sort"))
    path = library.directory / "strategies.jsonl"
    first = path.read_bytes()
    library.publish(digest("sort"), "count", evidence=evidence("count", "trial-2"))
    full = path.read_bytes()
    for damaged in (first, full[:-1], full.replace(b"count", b"edited")):
        path.write_bytes(damaged)
        with pytest.raises(ValueError, match="integrity"):
            library.current()
    path.write_bytes(full)
    data = json.loads(first)["data"]
    data["parent"] = digest("count")
    Ledger(path).append("published", data)
    with pytest.raises(ValueError, match="Duplicate"):
        library.current()


def test_recovery_between_strategy_append_and_tip_update(tmp_path, monkeypatch):
    library = StrategyLibrary(tmp_path, "reports")
    library.publish(NEUTRAL["version"], "sort", evidence=evidence("sort"))

    def interrupted(*args):
        raise OSError("interrupted")

    proof = evidence("count", "trial-2")
    with monkeypatch.context() as patch:
        patch.setattr("evokit.library.atomic_json", interrupted)
        with pytest.raises(OSError):
            library.publish(digest("sort"), "count", evidence=proof)
    resumed = StrategyLibrary(tmp_path, "reports")
    assert resumed.publish(digest("sort"), "count", evidence=proof) == resumed.current()
    path = library.directory / "strategies.jsonl"
    assert len(Ledger(path).history()) == 2
    path.write_bytes(path.read_bytes().splitlines(keepends=True)[0])
    with pytest.raises(ValueError, match="integrity"):
        resumed.current()


@pytest.mark.parametrize("family", ["", "../family", "a/b", "A B", "NUL", None])
def test_strict_family_scope(tmp_path, family):
    with pytest.raises(ValueError):
        StrategyLibrary(tmp_path, family)


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory permissions and symlinks")
def test_private_storage_refuses_linked_or_shared_family(tmp_path):
    library = StrategyLibrary(tmp_path / "pool", "reports")
    assert library.directory.stat().st_mode & 0o077 == 0
    (tmp_path / "pool" / "other").symlink_to(library.directory, target_is_directory=True)
    with pytest.raises(ValueError):
        StrategyLibrary(tmp_path / "pool", "other")
    library.directory.chmod(0o755)
    with pytest.raises(ValueError, match="private"):
        StrategyLibrary(tmp_path / "pool", "reports")
