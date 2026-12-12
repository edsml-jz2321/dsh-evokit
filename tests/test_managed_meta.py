"""Control flow, intervention points and accounting on a deterministic scenario."""

from contextlib import closing

import jsonschema
import pytest
from conftest import Minimal
from test_meta import contract, final_workspace

from evokit import Meta, Workspace


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "rule.txt").write_text("0\n", newline="\n")
    with closing(Workspace(tmp_path, Minimal())) as workspace:
        workspace.initialize(seed=17)
        yield workspace


def plan(total=1000, per_generation=500, unit="calls", **overrides):
    return contract(
        budget={"total": total, "per_generation": per_generation, "unit": unit}, **overrides
    )


def change(value="1", mechanism="general fix"):
    return {
        "patch": f"--- a/rule.txt\n+++ b/rule.txt\n@@ -1 +1 @@\n-0\n+{value}\n",
        "proposal": {
            "targets": ["rule.txt"],
            "mechanism": mechanism,
            "predicted_effect": 10,
            "falsification": "no paired improvement",
            "prior": {"attempt": None, "difference": "first"},
        },
    }


def approve(review):
    return [
        {"proposal_id": p["id"], "rationale": "Generic rule across groups"}
        for p in review["proposals"]
    ]


def events(ws, kind):
    return [e["data"] for e in ws.ledger.history() if e["kind"] == kind]


def test_inputs_are_bound_to_checkpoint_and_reviewed_snapshots(ws):
    meta = Meta(ws)
    ask = meta.start(plan(), min_proposals=2)
    with pytest.raises(ValueError):
        meta.start(plan())
    with pytest.raises(ValueError):
        meta.review(ask["step_id"], [])
    with pytest.raises(jsonschema.ValidationError):
        meta.submit(ask["step_id"], [{**change(), "verdict": "promote"}])
    for invalid in (
        [change()],
        [change(), change("2", "General   fix")],
        [change(), change("1", "distinct claim")],
    ):
        with pytest.raises(ValueError):
            meta.submit(ask["step_id"], invalid)
    assert meta.resume() == ask
    assert not ws.proposals()
    candidates = [change("2", "conservative"), change()]
    review = meta.submit(ask["step_id"], candidates)
    with pytest.raises(ValueError):
        meta.submit(ask["step_id"], candidates)
    for invalid in (approve(review) * 2, [{"proposal_id": "unknown", "rationale": "ok"}]):
        with pytest.raises(ValueError):
            meta.review(review["step_id"], invalid)
    assert len(events(ws, "run")) == 3
    assert meta.resume() == review
    state = meta.review(review["step_id"], approve(review))
    assert state["phase"] == "stopped"
    assert ws.current() == review["proposals"][1]["version"] == state["base"]
    assert ws.history()["runner_ups"][0]["proposal_id"] == review["proposals"][0]["id"]
    assert len(events(ws, "confirmation_started")) == len(events(ws, "adoption")) == 1
    assert not any(e["kind"].startswith("meta_") for e in ws.history()["events"])
    with pytest.raises(ValueError):
        meta.final(state["step_id"])  # No reserved final split.


def test_manual_run_cannot_be_retrofitted(ws):
    ws.launch(ws.current(), smoke=True, wait=True)
    with pytest.raises(ValueError, match="fresh epoch"):
        Meta(ws).start(plan())
    assert not events(ws, "meta_started")


def test_two_generations_reset_per_generation_cost_and_stop_without_adoption(ws):
    meta = Meta(ws)
    state = meta.start(plan(per_generation=70), max_generations=3, min_proposals=1)
    previous = None
    for generation in (1, 2):
        assert state["phase"] == "propose" and state["generation"] == generation
        assert state["control_run"] != previous
        previous = state["control_run"]
        review = meta.submit(state["step_id"], [change()])
        state = meta.review(review["step_id"], [])
    assert state["reason"] == "stagnation"
    assert not events(ws, "confirmation_started")
    assert not events(ws, "adoption")


def test_confirmation_wear_and_failed_decision_preserve_base(ws):
    meta = Meta(ws)
    start = meta.start(
        plan(confirmation_wear_budget=1, guards={"latency_ratio": 0.5, "cost_ratio": {}}),
        max_generations=5,
        min_proposals=1,
    )
    review = meta.submit(start["step_id"], [change()])
    state = meta.review(review["step_id"], approve(review))
    assert state["reason"] == "confirmation_wear"
    assert ws.current() == start["base"]
    assert ws.proposals()[0]["not_confirmed"]
    assert not events(ws, "adoption")


@pytest.mark.parametrize(
    ("budget", "maximum", "expected", "runs"),
    [
        (plan(total=1), 1, "stopped", 0),
        (plan(per_generation=2), 1, "stopped", 1),
        (plan(unit="unknown"), 1, "blocked", 1),
        (plan(), 0.5, "blocked", 1),
    ],
)
def test_budget_blocks_unfunded_or_unaccounted_work(ws, budget, maximum, expected, runs):
    state = Meta(ws).start(budget, max_task_cost=maximum)
    assert state["phase"] == expected
    assert Meta(ws).resume() == state
    assert len(events(ws, "run")) == runs


def test_budget_includes_smokes_controls_and_both_private_arms(ws):
    counts = ws.describe()["counts"]
    public_cost = 4 + counts["diagnosis"] + 4 * counts["selection"]
    meta = Meta(ws)
    state = meta.start(plan(total=public_cost + 2 * counts["confirmation"] - 1), min_proposals=1)
    review = meta.submit(state["step_id"], [change()])
    result = meta.review(review["step_id"], approve(review))
    assert result["reason"] == "budget"
    assert ws.metrics()["experiment_cost"]["calls"] == public_cost
    assert not events(ws, "confirmation_started")
    assert ws.current() == state["base"]


def test_review_cannot_spend_on_a_partial_batch(ws):
    counts = ws.describe()["counts"]
    selection = counts["selection"]
    one = 4 + counts["diagnosis"] + 4 * selection + 2 * counts["confirmation"]
    meta = Meta(ws)
    state = meta.start(plan(total=one), min_proposals=2)
    review = meta.submit(state["step_id"], [change(), change("2", "alternative")])
    before = events(ws, "run")
    with pytest.raises(ValueError, match="exceeds budget"):
        meta.review(review["step_id"], approve(review))
    assert meta.status() == review
    assert events(ws, "run") == before
    result = meta.review(review["step_id"], approve(review)[:1])
    assert result["base"] == review["proposals"][0]["version"]


def test_generation_uses_confirmed_base_and_fresh_control(ws):
    meta = Meta(ws)
    state = meta.start(plan(), max_generations=2, min_proposals=1)
    review = meta.submit(state["step_id"], [change()])
    next_step = meta.review(review["step_id"], approve(review))
    assert next_step["generation"] == 2
    assert next_step["base"] == review["proposals"][0]["version"]
    assert next_step["waiting_for"] == "improver"
    assert next_step["control_run"] != state["control_run"]
    assert ws._run_meta(next_step["control_run"])["version"] == next_step["base"]
    with pytest.raises(ValueError, match="Stale"):
        meta.submit(state["step_id"], [change()])


@pytest.mark.parametrize("last_row", [False, True])
def test_crash_during_arm_never_silently_replays_a_paid_slot(ws, monkeypatch, last_row):
    original = ws.store.add_result
    calls = []

    def interrupt(run_id, row, *, private=False):
        original(run_id, row, private=private)
        calls.append(run_id)
        if len(calls) == (2 if last_row else 1):
            raise RuntimeError("lost connection")

    monkeypatch.setattr(ws.store, "add_result", interrupt)
    with pytest.raises(RuntimeError):
        Meta(ws).start(plan())
    assert Meta(ws).status()["phase"] == "base_smoke"
    state = Meta(ws).resume()
    if last_row:
        assert state["phase"] == "propose"
        assert ws.status(calls[0])["state"] == "completed"
        assert calls.count(calls[0]) == 2
    else:
        assert state["phase"] == "blocked" and state["reason"] == "unreconciled_run"
        assert len(calls) == 1


def test_recover_after_publication_before_checkpoint(ws, monkeypatch):
    meta = Meta(ws)
    state = meta.start(plan(), min_proposals=1)
    review = meta.submit(state["step_id"], [change()])
    original = ws.ledger.append

    def interrupt(kind, data):
        if kind == "meta_step" and data["phase"] == "check_stop":
            raise RuntimeError("lost checkpoint")
        return original(kind, data)

    with monkeypatch.context() as patch:
        patch.setattr(ws.ledger, "append", interrupt)
        with pytest.raises(RuntimeError):
            meta.review(review["step_id"], approve(review))
    assert meta.status()["phase"] == "confirm"
    assert ws.current() == review["proposals"][0]["version"]
    runs = events(ws, "run")
    assert Meta(ws).resume()["base"] == ws.current()
    assert events(ws, "run") == runs
    assert len(events(ws, "adoption")) == len(events(ws, "confirmation_started")) == 1


@pytest.mark.parametrize("lost_after", ["final_open", "final_measurement"])
def test_recovery_never_opens_final_twice(tmp_path, monkeypatch, lost_after):
    workspace, config = final_workspace(tmp_path, {"backend": "files"})
    with closing(workspace):
        meta = Meta(workspace)
        # Enough room for one final arm, too little for a full generation.
        count = workspace.describe()["counts"]["final"]
        state = meta.start(plan(total=2 + count))
        assert state["phase"] == "stopped" and state["waiting_for"] == "final"
        append = workspace.ledger.append

        def interrupt(kind, data):
            event = append(kind, data)
            if kind == lost_after:
                raise RuntimeError("lost response")
            return event

        monkeypatch.setattr(workspace.ledger, "append", interrupt)
        with pytest.raises(RuntimeError, match="lost response"):
            meta.final(state["step_id"])
    with closing(Workspace.open(config)) as reopened:
        restored = Meta(reopened)
        runs = events(reopened, "run")
        result = restored.resume()
        if lost_after == "final_measurement":
            assert result["phase"] == "finalized" and result["measurement"]["net"] == 0
        else:
            assert result["phase"] == "blocked" and result["reason"] == "final_already_open"
        assert "measurement" not in restored.status()
        assert restored.resume() == result
        assert len(events(reopened, "final_open")) == 1
        assert events(reopened, "run") == runs
