"""The driver also works without a scenario, model, evaluator or evolution loop."""

import pytest

from evokit import Harness, Step
from evokit.storage import Ledger


def test_custom_workflow_ports_and_recovery(tmp_path):
    published = {}

    def advance(step, reply):
        if step.phase == "write":
            if not isinstance(reply, str) or len(reply) > step.data["limit"]:
                raise ValueError("Invalid title")
            return Step("publish", {"title": reply})
        assert step.phase == "publish" and reply is None
        if step.step_id not in published:
            published[step.step_id] = step.data["title"]
            raise RuntimeError("Response lost")
        return Step("done", step.data, terminal=True)

    def host():
        return Harness(Ledger(tmp_path / "titles.jsonl"), tmp_path, "titles", advance)

    first = host().start(Step("write", {"limit": 10}, waiting_for="author"))
    with pytest.raises(ValueError, match="already started"):
        host().start(first)
    with pytest.raises(ValueError, match="unexpected"):
        host().submit(first.step_id, "editor", "Hello")
    with pytest.raises(ValueError, match="Invalid title"):
        host().work("author", lambda _: {"phase": "done"})
    assert host().resume() == first
    second = host().work("author", lambda step: "Hello"[: step.data["limit"]])
    with pytest.raises(ValueError, match="Stale"):
        host().submit(first.step_id, "author", "Other")
    with pytest.raises(RuntimeError, match="lost"):
        host().resume()
    assert host().status() == second
    assert host().resume().terminal
    assert host().resume().phase == "done"
    assert published == {second.step_id: "Hello"}


def test_concurrent_reply_is_checked_after_worker_returns(tmp_path):
    def advance(step, reply):
        return Step("accepted", {"result": reply}, terminal=True)

    flow = Harness(Ledger(tmp_path / "events.jsonl"), tmp_path, "intake", advance)
    flow.start(Step("collect", waiting_for="writer"))

    def delayed(step):
        flow.submit(step.step_id, "writer", "first")
        return "late"

    with pytest.raises(ValueError, match="Stale"):
        flow.work("writer", delayed)
    assert flow.status().data == {"result": "first"}
