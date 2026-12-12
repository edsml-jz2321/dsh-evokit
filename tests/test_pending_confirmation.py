"""Managed confirmation publishes the winner only after a durable private decision."""

import json

import pytest
from conftest import evidence
from test_meta import contract


def selection(workspace, content="1\n", **overrides):
    workspace.contract_record(contract(confirmation_wear_budget=1, **overrides))
    item, before, after, noise = evidence(workspace, content)
    gate = workspace.gate(item["id"], before, after, noise, "mean", generic=True)
    assert gate["verdict"] == "promote"
    return item, {
        "verdict_id": gate["id"],
        "decision_id": "private-decision-one",
        "workers": 1,
        "rationale": "Paired public improvement",
    }


def records(workspace, kind):
    return [e["data"] for e in workspace.ledger.history() if e["kind"] == kind]


def test_confirmation_precedes_publication_and_replays_one_adoption(workspace, monkeypatch):
    item, request = selection(workspace)
    checks = []

    def check_budget():
        assert workspace.current() == item["parent"]
        assert not records(workspace, "adoption")
        checks.append(len(workspace.store.items("run", private=True)))

    result = workspace._confirm_candidate(**request, check_budget=check_budget)
    assert checks == [1, 2]
    assert result["verdict"] == "confirmed"
    assert workspace.current() == item["version"]
    (opening,) = records(workspace, "confirmation_started")
    (receipt,) = records(workspace, "confirmation")
    (adoption,) = records(workspace, "adoption")
    assert opening["adoption"] == receipt["adoption"] == adoption["confirmation_id"]
    assert adoption["verdict_id"] != request["verdict_id"]
    assert workspace.metrics()["confirmation"] == {"decisions": 1, "rate": 1.0}
    public = json.dumps(workspace.history())
    assert request["decision_id"] not in public
    assert "private_literal_match" not in public
    assert "confirmation_started" not in public
    before = workspace.ledger.history()
    monkeypatch.setattr(workspace, "execute", lambda *_: pytest.fail("repeat execution"))
    assert workspace._confirm_candidate(**request, check_budget=check_budget) == result
    assert workspace.confirm_adoption(item["version"]) == result
    assert workspace.ledger.history() == before
    reverted = workspace.ledger_revert("operator rollback")
    assert not reverted["not_confirmed"]
    assert workspace.current() == item["parent"]
    assert workspace._confirm_candidate(**request) == result
    assert workspace.current() == item["parent"]
    assert len(records(workspace, "adoption")) == 1


@pytest.mark.parametrize("private_match", [True, False])
def test_private_rejection_never_moves_current(workspace, private_match):
    if private_match:
        secret = workspace._split_ids("confirmation")[0]
        item, request = selection(workspace, f"1 {secret}\n")
    else:
        item, request = selection(workspace, guards={"latency_ratio": 0.5, "cost_ratio": {}})
    result = workspace._confirm_candidate(**request)
    assert result["verdict"] == "not_confirmed"
    assert workspace.current() == item["parent"]
    assert workspace.proposals()[0]["not_confirmed"]
    assert not records(workspace, "adoption")
    assert not records(workspace, "revert")
    (receipt,) = records(workspace, "confirmation")
    assert receipt["private_literal_match"] is private_match
    assert "private_literal_match" not in json.dumps(workspace.history())
    before = workspace.ledger.history()
    assert workspace._confirm_candidate(**request) == result
    with pytest.raises(ValueError, match="different inputs"):
        workspace._confirm_candidate(**{**request, "rationale": "changed"})
    with pytest.raises(ValueError, match="wear budget exhausted"):
        workspace._confirm_candidate(**{**request, "decision_id": "another"})
    assert workspace.ledger.history() == before


@pytest.mark.parametrize("stop_after", [1, 2])
def test_resume_after_budget_interruption_reuses_opening_and_completed_arms(
    workspace, monkeypatch, stop_after
):
    item, request = selection(workspace)
    executed = []
    execute = workspace.execute

    def track(run_id):
        assert run_id not in executed
        executed.append(run_id)
        return execute(run_id)

    def interrupt():
        if len(executed) == stop_after:
            raise RuntimeError("interrupted")

    monkeypatch.setattr(workspace, "execute", track)
    with pytest.raises(RuntimeError, match="interrupted"):
        workspace._confirm_candidate(**request, check_budget=interrupt)
    assert len(executed) == stop_after
    assert workspace.current() == item["parent"]
    assert len(records(workspace, "confirmation")) == stop_after - 1
    assert not records(workspace, "adoption")
    result = workspace._confirm_candidate(**request)
    assert result["verdict"] == "confirmed"
    assert len(executed) == 2
    assert workspace.current() == item["version"]
    for kind in ("confirmation_started", "confirmation", "adoption"):
        assert len(records(workspace, kind)) == 1


def test_rejected_or_stale_public_verdict_cannot_open_confirmation(workspace):
    item, request = selection(workspace)
    with pytest.raises(ValueError, match="passing public verdict"):
        workspace._confirm_candidate(**{**request, "verdict_id": "missing"})
    workspace.adopt(request["verdict_id"], "independent manual selection")
    with pytest.raises(ValueError, match="current proposal parent"):
        workspace._confirm_candidate(**request)
    assert workspace.current() == item["version"]
    assert not records(workspace, "confirmation_started")
