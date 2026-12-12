"""Tool mediation, failure handling and process isolation across controller turns."""

import json

import pytest
from test_isolation import available_sandbox

from evokit import controlled
from evokit.agents import make_agent
from evokit.controlled import ControlledAgent
from evokit.dispatch import dispatch
from evokit.storage import Ledger

REQUEST = {
    "step_id": "step42",
    "instruction": "Count the words in the goal.",
    "role": "worker",
    "goal": "one two",
    "response_schema": {"type": "object", "required": ["answer"]},
}
ACTION = {"action": {"name": "words", "arguments": {"text": "one two"}}}
FINAL = {"answer": "2"}


def policy(sandbox="bwrap"):
    return {
        "max_actions": 1,
        "tools": {
            "words": {
                "description": "Count words in supplied text.",
                "command": [
                    "python3",
                    "-c",
                    "import json, sys\n"
                    "arg = json.load(sys.stdin)\n"
                    "print(json.dumps({'result': str(len(arg['text'].split()))}))",
                ],
                "sandbox": sandbox,
                "arguments": {"text": "string"},
                "timeout": 5,
                "max_output_bytes": 24,
            },
        },
    }


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(controlled, "validate_command", lambda *_: None)
    calls = []

    def tool(argv, **kwargs):
        calls.append((argv, kwargs))
        return '{"result":"2"}'

    monkeypatch.setattr(controlled, "run_process", tool)
    return calls


def test_named_action_uses_frozen_policy_and_replays_without_work(tmp_path, offline):
    messages = []

    def worker(message):
        messages.append(message)
        assert "python3" not in json.dumps(message)
        assert "private-data" not in json.dumps(message)
        assert "bwrap" not in json.dumps(message)
        assert str(tmp_path) not in json.dumps(message)
        if not message["action_results"]:
            return ACTION
        assert message["action_results"] == [{**ACTION["action"], "result": "2"}]
        assert message["response_schema"] == REQUEST["response_schema"]
        return FINAL

    original = policy()
    wrapper = ControlledAgent(worker, tmp_path, original)
    original["tools"]["words"]["command"] = ["replaced"]
    request = {**REQUEST, "api_key": "private-data", "directory": str(tmp_path)}
    assert wrapper(request) == FINAL
    session = tmp_path / REQUEST["step_id"]
    log = session / "activity.jsonl"
    before = log.read_bytes()
    assert ControlledAgent(worker, tmp_path, policy())(request) == FINAL
    assert log.read_bytes() == before
    assert [m["actions_remaining"] for m in messages] == [1, 0]
    (call,) = offline
    assert call[0] == policy()["tools"]["words"]["command"]
    assert call[1] == {"stdin": '{"text":"one two"}', "files": {}, "sandbox": "bwrap", "timeout": 5}
    assert Ledger(log).history()[-1]["kind"] == "completed"
    with pytest.raises(ValueError, match="changed"):
        wrapper({**request, "goal": "other"})
    with pytest.raises(ValueError, match="changed"):
        ControlledAgent(worker, tmp_path, {**policy(), "max_actions": 2})(request)
    (session / "tool-0.json").unlink()
    with pytest.raises(ValueError, match="Missing"):
        wrapper(request)
    assert len(offline) == 1


def test_file_loader_and_no_tool_reply(tmp_path, offline):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy()))
    wrapper = ControlledAgent.from_file(lambda _: FINAL, tmp_path / "control", path)
    assert not (tmp_path / "control").exists()
    assert wrapper(REQUEST) == FINAL
    assert not offline
    path.write_text('{"tools":{},"tools":{}}')
    with pytest.raises(ValueError):
        ControlledAgent.from_file(lambda _: FINAL, tmp_path / "control", path)


@pytest.mark.parametrize(
    "invalid",
    [
        {"sandbox": "trusted"},
        {"sandbox": None},
        {"sandbox": "external"},
        {"timeout": 0},
        {"max_output_bytes": 65537},
        {"env": {"KEY": "private"}},
        {"arguments": {"text": {"$ref": "file:///ignored"}}},
        {"arguments": {"path": "string"}},
    ],
)
def test_invalid_policy_refused_before_dispatch(tmp_path, offline, invalid):
    settings = policy()
    settings["tools"]["words"].update(invalid)
    with pytest.raises(ValueError):
        ControlledAgent(lambda _: FINAL, tmp_path, settings)
    assert not offline


@pytest.mark.parametrize(
    "bad",
    [
        {"action": {"name": "other", "arguments": {}}},
        {"action": {"name": "words", "arguments": {"text": 1}}},
        {"action": {"name": "words", "arguments": {"text": "ok", "argv": ["other"]}}},
        {"action": {"name": "words", "arguments": {"text": "ok"}, "env": {}}},
        {"action": ["words"]},
        {**ACTION, **FINAL},
    ],
)
def test_no_unknown_actions_mixed_replies_or_command_overrides(tmp_path, offline, bad):
    wrapper = ControlledAgent(lambda _: bad, tmp_path, policy())
    with pytest.raises(ValueError, match="invalid controlled action"):
        wrapper(REQUEST)
    assert not offline
    log = Ledger(tmp_path / REQUEST["step_id"] / "activity.jsonl")
    assert log.history()[-1]["kind"] == "denied"


def test_action_limit_persists_across_reopen(tmp_path, offline):
    for _ in range(2):
        with pytest.raises(ValueError, match="limit exhausted"):
            ControlledAgent(lambda _: ACTION, tmp_path, policy())(REQUEST)
    assert len(offline) == 1


def test_interrupted_worker_recovery_uses_original_request(tmp_path, offline):
    calls = []

    def interrupted(message):
        calls.append(message)
        raise TimeoutError("private diagnostics")

    worker = ControlledAgent(interrupted, tmp_path, policy())
    with pytest.raises(RuntimeError, match="call_id=agent-0"):
        worker(REQUEST)
    with pytest.raises(ValueError):
        worker.resolve("other-step", "agent-0", FINAL)
    assert not (tmp_path / "other-step").exists()
    worker.resolve(REQUEST["step_id"], "agent-0", FINAL)
    with pytest.raises(ValueError, match="changed"):
        worker({**REQUEST, "goal": "changed"})
    assert worker(REQUEST) == FINAL
    assert len(calls) == 1
    assert not offline


def test_interruption_before_receipt_reservation_does_not_resend(tmp_path, monkeypatch, offline):
    def interrupted(*args, **kwargs):
        raise OSError("disk unavailable")

    worker = ControlledAgent(lambda _: pytest.fail("unexpected retry"), tmp_path, policy())
    with monkeypatch.context() as unavailable:
        unavailable.setattr(controlled, "dispatch", interrupted)
        with pytest.raises(RuntimeError, match="call_id=agent-0"):
            worker(REQUEST)
    with pytest.raises(ValueError, match="Missing controlled receipt"):
        worker(REQUEST)
    worker.resolve(REQUEST["step_id"], "agent-0", FINAL)
    assert worker(REQUEST) == FINAL
    assert not offline


@pytest.mark.parametrize("response", [{"result": "x" * 25}, {"result": "2", "env": "private"}])
def test_invalid_tool_output_is_never_forwarded(tmp_path, monkeypatch, offline, response):
    monkeypatch.setattr(controlled, "run_process", lambda *a, **kw: json.dumps(response))
    messages = []
    wrapper = ControlledAgent(lambda msg: messages.append(msg) or ACTION, tmp_path, policy())
    with pytest.raises(ValueError, match="tool result"):
        wrapper(REQUEST)
    assert len(messages) == 1


def test_nested_dispatch_reconciles_an_uncertain_tool_only_once(tmp_path, monkeypatch, offline):
    calls = []
    messages = []

    def interrupted(*args, **kwargs):
        calls.append(1)
        raise TimeoutError("private diagnostics")

    def worker(message):
        messages.append(message)
        return FINAL if message["action_results"] else ACTION

    monkeypatch.setattr(controlled, "run_process", interrupted)
    root, outer = tmp_path / "control", tmp_path / "outer"
    key = REQUEST["step_id"]
    for _ in range(2):
        wrapper = ControlledAgent(worker, root, policy())
        with pytest.raises(RuntimeError, match="call_id=tool-0") as error:
            dispatch(outer, key, wrapper, REQUEST)
        assert "private diagnostics" not in str(error.value)
    with pytest.raises(ValueError, match="Unresolved"):
        dispatch(outer, key, ControlledAgent(worker, tmp_path / "new", policy()), REQUEST)
    with pytest.raises(ValueError):
        wrapper.resolve(key, "agent-0", FINAL)
    ControlledAgent.reconcile(root, key, "tool-0", {"result": "2"})
    with pytest.raises(ValueError):
        wrapper.resolve(key, "tool-0", {"result": "9"})
    assert dispatch(outer, key, wrapper, REQUEST) == FINAL
    assert dispatch(outer, key, None, REQUEST) == FINAL
    assert calls == [1]
    assert len(messages) == 2


@pytest.mark.parametrize("mode", ["bwrap", "docker"])
def test_real_offline_worker_and_action(tmp_path, mode):
    sandbox = available_sandbox(mode)
    program = (
        "import json, sys\n"
        "message = json.load(sys.stdin)\n"
        "results = message['action_results']\n"
        f"print(json.dumps({{'answer': results[0]['result']}} if results else {ACTION!r}))"
    )
    agent = make_agent("command", command=["python3", "-c", program], sandbox=sandbox)
    assert ControlledAgent(agent, tmp_path, policy(sandbox))(REQUEST) == FINAL
