"""Exercise blind label checks, manual handoff and retained case design replies."""

import json
from pathlib import Path

import pytest

from evokit.case_design import design_cases, design_request
from evokit.dispatch import resolve
from evokit.project_eval import parse_dataset

GOAL = "Return a normalized JSON value"
ROWS = [{"input": n, "expected": {"value": n > 0}} for n in (-1, 0, 1)]


def design(request):
    assert request == design_request(GOAL, "exact")
    return {"cases": ROWS}


def test_blind_answers_and_replay(tmp_path):
    calls = []

    def reviewer(request):
        calls.append(request)
        assert request["inputs"] == [-1, 0, 1]
        assert set(request) == {
            "goal",
            "metric",
            "inputs",
            "role",
            "instruction",
            "step_id",
            "response_schema",
        }
        assert str(tmp_path) not in json.dumps(request)
        return {"approved": True, "answers": [{"value": n > 0} for n in request["inputs"]]}

    result = design_cases(tmp_path, GOAL, "exact", design, reviewer)
    assert result["status"] == "agreed"
    assert result["agreed"] == result["count"] == 3
    assert [task["payload"] for task in parse_dataset(Path(result["path"]))] == ROWS
    assert design_cases(tmp_path, GOAL, "exact", None, None) == result
    assert design_cases(tmp_path, GOAL, "exact", design, reviewer) == result
    assert len(calls) == 1
    with pytest.raises(ValueError, match="goal or metric"):
        design_cases(tmp_path, "changed", "exact", design, reviewer)
    Path(result["path"]).write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        design_cases(tmp_path, GOAL, "exact", design, reviewer)


def test_manual_case_handoff_is_only_a_draft(tmp_path):
    result = design_cases(tmp_path, GOAL, "exact", None, None)
    assert result["status"] == "needs_designer"
    assert result["request"] == design_request(GOAL, "exact")
    path = Path(result["path"])
    assert not path.exists()
    path.write_text(json.dumps(ROWS), encoding="utf-8")
    draft = design_cases(tmp_path, GOAL, "exact", None, None)
    assert draft["status"] == "draft" and draft["agreed"] == 0
    assert draft["request"]["inputs"] == [-1, 0, 1]
    assert "cases" not in draft["request"]
    receipt = {
        "request_id": "wrong",
        "reply": {"approved": True, "answers": [row["expected"] for row in ROWS]},
    }
    with pytest.raises(ValueError, match="another request"):
        design_cases(tmp_path, GOAL, "exact", None, None, review_receipt=receipt)
    receipt["request_id"] = draft["request_id"]
    approved = design_cases(tmp_path, GOAL, "exact", None, None, review_receipt=receipt)
    assert approved["status"] == "agreed"
    path.write_text(json.dumps(ROWS[::-1]), encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        design_cases(tmp_path, GOAL, "exact", None, None)


def test_design_defer_and_existing_files(tmp_path):
    result = design_cases(tmp_path, GOAL, "exact", lambda _: {"needs": "label rule"}, None)
    assert result["status"] == "needs_designer" and result["needs"] == "label rule"
    path = tmp_path / "other" / "cases.json"
    path.parent.mkdir()
    path.write_text("untouched", encoding="utf-8")
    with pytest.raises(ValueError, match="existing"):
        design_cases(path.parent, GOAL, "exact", design, None)
    assert path.read_text(encoding="utf-8") == "untouched"


@pytest.mark.parametrize(
    ("reply", "matches"),
    [
        ({"approved": False}, 0),
        ({"approved": True, "answers": [{"value": False}, {"value": 0}, {"value": True}]}, 2),
    ],
)
def test_disagreement_never_promotes_or_returns_answers(tmp_path, reply, matches):
    result = design_cases(tmp_path, GOAL, "exact", design, lambda _: reply)
    assert result["status"] == "disputed" and result["agreed"] == matches
    assert set(result) == {"status", "agreed", "count", "path"}


def test_hit_requires_same_relevant_set_not_just_one_hit(tmp_path):
    rows = [{"input": n, "expected_ids": [n, "A"]} for n in range(3)]

    def propose(_):
        return {"cases": rows}

    for i, last in enumerate((["A", 2], ["A"])):
        result = design_cases(
            tmp_path / str(i),
            GOAL,
            "hit@5",
            propose,
            lambda _: {"approved": True, "answers": [["A", 0], ["A", 1], last]},
        )
        assert result["status"] == ("agreed" if i == 0 else "disputed")


@pytest.mark.parametrize(
    "rows",
    [ROWS[:2], [ROWS[0]] * 3, [*ROWS, {"input": 2, "expected": False, "command": "anything"}]],
)
def test_bad_cases_do_not_reach_review(tmp_path, rows):
    with pytest.raises(ValueError):
        design_cases(tmp_path, GOAL, "exact", lambda _: {"cases": rows}, pytest.fail)
    assert not (tmp_path / "cases.json").exists()


def test_review_must_be_independent_and_explicit(tmp_path):
    with pytest.raises(ValueError, match="independent"):
        design_cases(tmp_path, GOAL, "exact", design, design)
    with pytest.raises(ValueError, match="case_reviewer"):
        design_cases(tmp_path, GOAL, "exact", design, lambda _: {"approved": True})


def test_review_cannot_replace_staged_cases(tmp_path):
    def reviewer(_):
        (tmp_path / "cases.json").write_text(json.dumps(ROWS[::-1]), encoding="utf-8")
        return {"approved": True, "answers": [row["expected"] for row in ROWS]}

    with pytest.raises(ValueError, match="changed during review"):
        design_cases(tmp_path, GOAL, "exact", design, reviewer)


def test_uncertain_review_is_not_repeated(tmp_path):
    def interrupted(_):
        raise TimeoutError

    with pytest.raises(TimeoutError):
        design_cases(tmp_path, GOAL, "exact", design, interrupted)
    with pytest.raises(ValueError, match="Unresolved call"):
        design_cases(tmp_path, GOAL, "exact", design, pytest.fail)
    resolve(tmp_path / "dispatch", "review", {"approved": False})
    assert design_cases(tmp_path, GOAL, "exact", None, None)["status"] == "disputed"
