"""Agent scheduling on real managed workspaces with a deterministic local scorer."""

import json
import shutil
from contextlib import closing
from pathlib import Path

import jsonschema
import pytest
from conftest import Minimal
from test_managed_meta import approve, change, events, plan

from evokit import Campaign, Meta, Workspace

GOAL = "Improve the shared rule for both groups"


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "rule.txt").write_text("0\n", newline="\n")
    (tmp_path / "support.txt").write_text("fixed-scorer-marker")
    with closing(Workspace(tmp_path, Minimal())) as workspace:
        workspace.initialize(seed=17)
        yield workspace


def propose(request):
    return {"candidates": [change()]}


def review(request):
    return {"approvals": approve(request)}


def test_automated_campaign_scopes_evidence_and_rechecks_actual_diffs(ws):
    requests = []

    def improver(request):
        requests.append(request)
        assert request["files"] == {"rule.txt": "0\n"}
        assert request["min_proposals"] == 1
        assert request["failures"]
        for item in request["failures"]:
            assert set(item) == {"task_id", "group", "reason", "outcome"}
            assert item["task_id"] in ws._split_ids("diagnosis")
        return propose(request)

    def reviewer(request):
        requests.append(request)
        assert "failures" not in request and "files" not in request
        proposal = request["proposals"][0]
        assert proposal["diff"] == ws.diff(request["base"], proposal["version"])["diff"]
        assert proposal["changes"] == [{"path": "rule.txt", "before": "0\n", "after": "1\n"}]
        return {"approvals": []} if request["generation"] == 1 else review(request)

    result = Campaign(ws, improver, reviewer).run(
        GOAL, contract=plan(), min_proposals=1, max_generations=2
    )
    assert result["phase"] == "stopped" and result["generation"] == 2
    assert result["base"] == ws.current() != requests[0]["base"]
    assert [r["role"] for r in requests] == ["improver", "reviewer"] * 2
    assert len({r["step_id"] for r in requests}) == 4
    for request in requests:
        assert request["goal"] == GOAL and request["instruction"]
        assert request["response_schema"]["additionalProperties"] is False
    public = json.dumps(requests)
    for hidden in ("trace", "fixed-scorer-marker", *ws._split_ids("confirmation")):
        assert hidden not in public
    assert json.dumps(str(ws.root))[1:-1] not in public
    assert len(events(ws, "confirmation_started")) == len(events(ws, "adoption")) == 1
    assert not events(ws, "final_open")


def test_manual_handoffs_and_resume_binding(ws):
    with pytest.raises(ValueError, match="independent"):
        Campaign(ws, propose, propose)
    campaign = Campaign(ws)
    with pytest.raises(ValueError):
        campaign.run(GOAL, contract=plan(), min_proposals=0)
    first = campaign.run(GOAL, contract=plan(), min_proposals=1, max_generations=2)
    assert first["phase"] == "propose"
    meta = Meta(ws)
    review_step = meta.submit(first["step_id"], [change()])
    assert Campaign(ws, propose).run(GOAL, resume=True) == review_step
    with pytest.raises(ValueError, match="goal"):
        campaign.run("different", resume=True)
    with pytest.raises(ValueError, match="contract"):
        campaign.run(GOAL, contract=plan(total=9999), resume=True)
    with pytest.raises(ValueError, match="already started"):
        campaign.run("different", contract=plan())
    second = meta.review(review_step["step_id"], [])
    assert second["phase"] == "propose" and second["generation"] == 2
    assert Campaign(ws, propose).run(GOAL, resume=True)["phase"] == "review"
    result = Campaign(ws, reviewer=review).run(GOAL, resume=True)
    assert result["phase"] == "stopped" and result["base"] != first["base"]
    assert campaign.run(GOAL, resume=True) == result


def test_recovered_reply_is_not_reissued(ws, monkeypatch):
    requests = []

    def worker(request):
        requests.append(request)
        return propose(request)

    def interrupt(*args):
        raise RuntimeError("lost after dispatch")

    with monkeypatch.context() as patch:
        patch.setattr(Meta, "submit", interrupt)
        with pytest.raises(RuntimeError, match="lost after dispatch"):
            Campaign(ws, worker).run(GOAL, contract=plan(), min_proposals=1)
    assert Meta(ws).status()["phase"] == "propose"
    with closing(Workspace(ws.root, Minimal())) as reopened:
        assert Campaign(reopened, worker).run(GOAL, resume=True)["phase"] == "review"
    assert len(requests) == 1


def test_unresolved_agent_call_is_not_repeated(ws):
    calls = []

    def worker(request):
        calls.append(request["step_id"])
        raise TimeoutError("lost reply")

    with pytest.raises(TimeoutError):
        Campaign(ws, worker).run(GOAL, contract=plan(), min_proposals=1)
    with pytest.raises(ValueError, match="Unresolved call"):
        Campaign(ws, worker).run(GOAL, resume=True)
    assert calls == [Meta(ws).status()["step_id"]]
    campaign = Campaign(ws, worker)
    campaign.resolve(calls[0], propose({}))
    assert campaign.run(GOAL, resume=True)["phase"] == "review"
    assert len(calls) == 1
    with pytest.raises(ValueError):
        campaign.resolve(calls[0], propose({}))


@pytest.mark.parametrize("pattern", ["*.json", "*.md"])
def test_bad_scope_cannot_publish_task_source_or_playbook(tmp_path, pattern):
    root = shutil.copytree(
        Path(__file__).resolve().parents[1] / "examples/command-echo",
        tmp_path / "echo",
        ignore=shutil.ignore_patterns(".evokit"),
    )
    (root / "notes.md").write_text("private review notes")
    config = root / "scenario.yaml"
    settings = config.read_text().replace("[prefix.txt]", f"[prefix.txt, '{pattern}']")
    config.write_text(settings + "\nplaybook: notes.md\n")
    with pytest.raises(ValueError, match="cannot be editable"):
        Workspace.open(config)


@pytest.mark.parametrize("invalid_role", ["improver", "reviewer"])
def test_agent_cannot_choose_next_phase_or_supply_evidence(ws, invalid_role):
    def invalid(request):
        request["response_schema"]["additionalProperties"] = True
        expected = propose(request) if invalid_role == "improver" else review(request)
        return {**expected, "verdict": "promote", "phase": "finalized"}

    agent = invalid if invalid_role == "improver" else propose
    reviewer = invalid if invalid_role == "reviewer" else review
    with pytest.raises(jsonschema.ValidationError):
        Campaign(ws, agent, reviewer).run(GOAL, contract=plan(), min_proposals=1)
    assert Meta(ws).status()["phase"] == ("propose" if invalid_role == "improver" else "review")
    assert len(events(ws, "run")) == 3
    assert not events(ws, "confirmation_started")
    assert not events(ws, "final_open")


def test_manual_final_is_never_exposed_or_reopened_by_campaign(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("splits: {diagnosis: 0.3, selection: 0.3, confirmation: 0.2, final: 0.2}\n")
    (tmp_path / "rule.txt").write_text("0\n", newline="\n")
    with closing(Workspace(tmp_path, Minimal(), config=config)) as workspace:
        workspace.initialize(seed=17)
        campaign = Campaign(workspace, propose, review)
        stopped = campaign.run(GOAL, contract=plan(), min_proposals=1)
        assert stopped["waiting_for"] == "final"
        assert campaign.run(GOAL, resume=True) == stopped
        assert not events(workspace, "final_open")
        result = Meta(workspace).final(stopped["step_id"])
        assert "measurement" in result
        public = campaign.run(GOAL, resume=True)
        assert public["phase"] == "finalized" and "measurement" not in public
        assert len(events(workspace, "final_open")) == 1
