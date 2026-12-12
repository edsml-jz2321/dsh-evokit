"""Conversation jobs use the public turn contract and the same automatic controller."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jsonschema
import pytest
from test_auto import POEM, respond

from evokit import StrategyLibrary
from evokit.tools import available_tools, call_tool


@pytest.fixture
def chat(tmp_path, monkeypatch):
    root = tmp_path / "private" / "chat"
    monkeypatch.setenv("EVOKIT_CHAT_ROOT", str(root))
    monkeypatch.delenv("EVOKIT_CHAT_FAMILY", raising=False)

    def invoke(name, **kwargs):
        return call_tool("task_" + name, kwargs, profile="chat")

    return invoke


def test_codex_marketplace_uses_the_verified_portable_bundle():
    repo = Path(__file__).resolve().parents[1]
    index = json.loads((repo / ".agents/plugins/marketplace.json").read_bytes())
    (entry,) = index["plugins"]
    bundle = repo / entry["source"]["path"]
    assert entry["source"]["source"] == "local" and bundle == repo / "integrations/dsh"
    assert entry["name"] == json.loads((bundle / "plugin.json").read_bytes())["name"]
    config = json.loads((bundle / "mcp.json").read_bytes())
    assert config["mcpServers"] == {
        "evokit": {"command": "evokit", "type": "stdio", "args": ["mcp", "--profile", "chat"]}
    }
    assert (bundle / "skills/evokit/SKILL.md").is_file()


def test_chat_scope_is_separate_and_inputs_are_literal_text(chat, tmp_path):
    assert not any(t.name.startswith("task_") for t in available_tools(profile="operator"))
    with pytest.raises(ValueError):
        available_tools("other.yaml", profile="chat")
    for name in ("meta_submit", "task_review", "ledger_adopt", "meta_start"):
        with pytest.raises(ValueError):
            call_tool(name, {}, profile="chat")
    for params in ({"state": "other"}, {"command": ["echo"]}, {"family": "other"}):
        with pytest.raises(jsonschema.ValidationError):
            chat("start", goal=POEM, **params)
    with pytest.raises(ValueError):
        chat("start", goal=POEM, inputs={"../outside": "text"})
    with pytest.raises(jsonschema.ValidationError):
        chat("status", job_id="../outside")
    assert not (tmp_path / "private").exists()
    job = chat("start", goal=POEM, inputs={"intro.txt": "source.txt"}, required=["poem.txt"])
    assert job["request"]["inputs"] == {"intro.txt": "source.txt"}
    current = {"job_id": job["job_id"], "step_id": job["step_id"]}
    for path in ("../outside", "wrong.txt"):
        with pytest.raises(ValueError):
            chat("reply", **current, reply={"deliverables": [path], "criteria": ["Complete"]})
        assert chat("status", job_id=job["job_id"]) == job
    assert chat("reply", **current, reply=respond(job["request"]))["request"]["role"] == "designer"


def test_only_one_concurrent_reply_advances_the_request(chat):
    job = chat("start", goal=POEM)

    def send():
        try:
            return chat(
                "reply", job_id=job["job_id"], step_id=job["step_id"], reply=respond(job["request"])
            )
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(send) for _ in range(2)]
    assert sorted(f.result() is None for f in outcomes) == [False, True]
    assert chat("status", job_id=job["job_id"])["request"]["role"] == "designer"


def test_long_result_pages_check_staged_bytes_and_use_character_offsets(chat):
    state = chat("start", goal=POEM)
    job = state["job_id"]
    poem = "Poem ✎\n" * 5000
    while "request" in state:
        request = state["request"]
        reply = respond(request)
        if request["role"] == "worker":
            reply = {"files": {"poem.txt": poem}}
        state = chat("reply", job_id=job, step_id=state["step_id"], reply=reply)
    result = chat("result", job_id=job)
    assert "files" not in result and result["artifacts"] == {"poem.txt": len(poem)}
    first = chat("result", job_id=job, file="poem.txt")
    second = chat("result", job_id=job, file="poem.txt", offset=first["next_offset"])
    assert first["files"]["poem.txt"] + second["files"]["poem.txt"] == poem
    assert second["next_offset"] is None
    with pytest.raises(ValueError):
        chat("result", job_id=job, file="../auto.jsonl")
    (Path(result["output"]) / "poem.txt").write_text("changed")
    with pytest.raises(ValueError, match="changed"):
        chat("result", job_id=job)


def test_only_host_selects_family_and_worker_receives_verified_advice(chat, tmp_path, monkeypatch):
    from evokit.storage import digest

    library = StrategyLibrary(tmp_path / "private/experience", "writing")
    text = "Read the poem aloud to check rhythm."
    policy = library.publish(
        library.current()["version"],
        text,
        evidence={
            "trial_id": "trial-1",
            "candidate": digest(text),
            "reviewed": True,
            "verdict": "confirmed",
            "selection_net": 1,
            "confirmation_net": 1,
        },
    )
    monkeypatch.setenv("EVOKIT_CHAT_FAMILY", "writing")
    state = chat("start", goal=POEM)
    while state.get("request", {}).get("role") in ("planner", "designer"):
        assert "strategy" not in state["request"]
        state = chat(
            "reply",
            job_id=state["job_id"],
            step_id=state["step_id"],
            reply=respond(state["request"]),
        )
    assert state["request"]["strategy"] == policy
    assert state["strategy_version"] == policy["version"]
    monkeypatch.setenv("EVOKIT_CHAT_FAMILY", "different")
    with pytest.raises(ValueError, match="original"):
        chat("status", job_id=state["job_id"])
