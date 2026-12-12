"""Full-file improver replies must survive the real META patch path byte for byte."""

from contextlib import closing

import jsonschema
import pytest
from conftest import Minimal

from evokit import Workspace
from evokit.meta import CANDIDATES
from evokit.revisions import candidate, revision_request


class Reports(Minimal):
    editable = ("*.txt",)


def reply(files):
    return {
        "files": files,
        "mechanism": "Keep only the latest entry for each item.",
        "predicted_effect": 1.5,
        "falsification": "The selection score fails to increase.",
    }


def test_request_detaches_public_context_and_fixes_scope():
    plan = {"deliverables": ["rule.txt"], "criteria": ["Unique items"]}
    inputs = {"data.csv": "one,one"}
    files = {"rule.txt": "draft"}
    failures = [{"notes": ["Duplicates"]}]
    request = revision_request("Report", plan, inputs, files, failures, 2, feedback="Try again")
    assert request["role"] == "improver"
    assert request["generation"] == 2
    assert request["feedback"] == "Try again"
    assert request["failures"] == failures
    assert request["plan"] == plan
    assert request["inputs"] == inputs
    jsonschema.validate(reply(files), request["response_schema"])

    request["files"]["scorer.py"] = "extra"
    request["plan"]["deliverables"].clear()
    request["inputs"].clear()
    request["failures"][0]["notes"].clear()
    request["response_schema"]["additionalProperties"] = True
    assert files == {"rule.txt": "draft"}
    assert plan["deliverables"] == ["rule.txt"]
    assert inputs and failures[0]["notes"]
    with pytest.raises(jsonschema.ValidationError):
        candidate(files, {**reply(files), "tools": ["shell"]})
    with pytest.raises(ValueError, match="plan"):
        revision_request("Report", plan, inputs, request["files"], failures, 2)


def test_full_revisions_round_trip_through_workspace(tmp_path):
    before = {
        "rule.txt": "unchanged\n",
        "notes/first pass.txt": "before\r\ncommon\r\nold",
        "notes/Δ chart.txt": "header\nα\u2028β\nend\n",
        "context.txt": "before\nsame tail",
        "final.txt": "no newline",
    }
    after = {
        "rule.txt": "unchanged\n",
        "notes/first pass.txt": "after\r\ncommon\r\nnew",
        "notes/Δ chart.txt": "header\nβ\u2028γ\nend",
        "context.txt": "after\nsame tail",
        "final.txt": "diff --git a/scorer.py b/scorer.py\n--- a/scorer.py\n+++ b/scorer.py\n",
    }
    for name, text in before.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(text.encode())
    (tmp_path / "scorer.py").write_bytes(b"frozen\n")
    with closing(Workspace(tmp_path, Reports())) as ws:
        ws.initialize(seed=17)
        parent = ws.current()
        item = candidate(ws.version_files(parent), reply(after))
        jsonschema.validate([item], CANDIDATES)
        assert "\\ No newline at end of file\n" in item["patch"]
        child = ws.create_version(patch=item["patch"], parent=parent)
        changed = sorted(set(before) - {"rule.txt"})
        assert item["proposal"]["targets"] == child["changed"] == changed
        ws.propose(child["version"], item["proposal"])
        assert ws.version_files(child["version"]) == after
        assert ws.current() == parent
        assert ws.version_files(parent) == before
        assert (tmp_path / "scorer.py").read_bytes() == b"frozen\n"
        for name, text in before.items():
            assert (tmp_path / name).read_bytes() == text.encode()


def test_unchanged_files_have_no_candidate():
    files = {"rule.txt": "same\r\n"}
    assert candidate(files, reply(files.copy())) is None


@pytest.mark.parametrize(
    "change",
    [
        {"files": {}},
        {"files": {"rule.txt": "ok", "scorer.py": "change"}},
        {"files": {"rule.txt": "ok", "../new.txt": "outside"}},
        {"files": {"Rule.txt": "renamed"}},
        {"files": {"rule.txt": "  \t\n"}},
        {"mechanism": " "},
        {"falsification": ""},
        {"predicted_effect": True},
        {"patch": "raw diff"},
        {"targets": ["scorer.py"]},
        {"tools": ["shell"]},
        {"scorer": "other"},
    ],
)
def test_reject_invalid_replies_in_schema_and_host(change):
    files = {"rule.txt": "base"}
    plan = {"deliverables": list(files), "criteria": ["Unique items"]}
    request = revision_request("Report", plan, {}, files, [], 1)
    invalid = {**reply({"rule.txt": "next"}), **change}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid, request["response_schema"])
    with pytest.raises(jsonschema.ValidationError):
        candidate(files, invalid)


@pytest.mark.parametrize("effect", [float("inf"), float("nan"), 10**400])
def test_reject_non_finite_prediction(effect):
    with pytest.raises(ValueError, match="finite"):
        candidate({"r": "old"}, {**reply({"r": "new"}), "predicted_effect": effect})


@pytest.mark.parametrize("name", ["../x", ".git/x", "a\nb", "a*b", "NUL.txt", "x\\y", 'a"b'])
def test_reject_unsafe_base_path(name):
    with pytest.raises(ValueError):
        candidate({name: "old"}, reply({name: "new"}))


@pytest.mark.parametrize(
    "text",
    ["embedded\0null", "\ud800", "x" * (512 * 1024 + 1)],
    ids=["nul", "surrogate", "oversized"],
)
def test_reject_unreadable_snapshots(text):
    with pytest.raises(ValueError):
        candidate({"r": "old"}, reply({"r": text}))
