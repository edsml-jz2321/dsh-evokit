"""Loopback Studio protocol and durable workflow delegation."""

import http.client
import json
import os
import time
from contextlib import contextmanager
from threading import Event, Thread

import pytest
from test_auto import GOAL, POEM, respond

from evokit import AutoRun
from evokit.storage import Ledger, atomic_json
from evokit.studio import _Studio, _studio, serve


class _Run:
    def __init__(self, directory):
        # Use the same locked, append-only checkpoints as AutoRun. On Windows a
        # browser poll can prevent replacement of an open status.json snapshot.
        self.ledger = Ledger(directory / "history.jsonl")

    def run(self, goal, *, inputs):
        self.ledger.append(
            "started",
            {"goal": goal, "phase": "draft", "step_id": "first", "actions": ["resume"]},
        )
        if "notes.txt" in inputs:
            atomic_json(self.ledger.path.with_name("inputs.json"), inputs)
        return self.status()

    def status(self, *, detail=False):
        data = self.ledger.history()[-1]["data"]
        if detail:
            data.update(files={"report.txt": "draft"}, checks=["spellcheck"])
        return data

    def resume(self):
        status = self.status()
        status.update(phase="review", step_id="second", actions=["accept", "reject"])
        self.ledger.append("resumed", status)
        return status

    def decide(self, step_id, *, passed, feedback):
        status = self.status()
        assert step_id == status["step_id"]
        status.update(
            phase="accepted" if passed else "rejected",
            step_id="last",
            actions=[],
            feedback=feedback,
        )
        self.ledger.append("decided", status)
        return status


@contextmanager
def online(root, factory=_Run):
    with _studio(root, factory) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


def request(server, path="/api/jobs", body=None, *, headers=None, method=None):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        default = {
            "X-EvoKit": "studio",
            "X-EvoKit-Token": server.token,
            "Content-Type": "application/json",
        }
        if body is not None:
            default["Origin"] = f"http://{server.host}"
            if isinstance(body, dict):
                body = json.dumps(body)
        connection.request(
            method or ("GET" if body is None else "POST"),
            path,
            body,
            headers={**default, **(headers or {})},
        )
        response = connection.getresponse()
        assert not response.getheader("Access-Control-Allow-Origin")
        assert response.getheader("Cache-Control") == "no-store"
        data = response.read()
        if response.getheader("Content-Type").startswith("application/json"):
            data = json.loads(data)
        return response.status, data
    finally:
        connection.close()


def idle(server, path):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        code, data = request(server, path)
        assert code == 200
        if not data["running"]:
            return data
        time.sleep(0.01)
    pytest.fail("Job did not finish")


def test_serve_prints_ephemeral_session_url_before_accepting_work(tmp_path, monkeypatch, capsys):
    def observe(server):
        assert capsys.readouterr().out.strip() == f"http://{server.host}/#token={server.token}"
        assert server.server_port and server.token

    monkeypatch.setattr(_Studio, "serve_forever", observe)
    serve(tmp_path / "jobs", _Run)


@pytest.mark.parametrize("action", ["accept", "reject"])
def test_studio_resumes_persistent_job_and_accepts_only_current_actions(tmp_path, action):
    root = tmp_path / "jobs"
    with online(root) as server:
        token = server.token
        inputs = {"notes.txt": "First draft ✎"}
        code, data = request(server, body={"goal": "Edit notes", "inputs": inputs})
        assert code == 202
        path = f"/api/jobs/{data['id']}"
        status = idle(server, path)
        assert status["actions"] == ["resume"]
        assert json.loads((root / data["id"] / "inputs.json").read_bytes()) == inputs
        _, listing = request(server)
        assert listing["jobs"] == [{k: status[k] for k in ("id", "goal", "phase", "updated_at")}]
    with online(root) as server:
        assert server.token != token
        assert request(server, path, headers={"X-EvoKit-Token": token})[0] == 403
        assert request(server, path + "/accept", {"step_id": "first"})[0] == 409
        assert request(server, path + "/resume", {"step_id": "old"})[0] == 409
        for bad in ({"step_id": "../x"}, {"step_id": "first", "command": ["execute"]}):
            assert request(server, path + "/resume", bad)[0] == 400
        assert request(server, path + "/resume", {"step_id": "first"})[0] == 202
        review = idle(server, path)
        assert review["phase"] == "review" and "error" not in review
        assert review["files"] == {"report.txt": "draft"} and review["checks"] == ["spellcheck"]
        assert request(server, path + "/resume", {"step_id": "first"})[0] == 409
        reply = {"step_id": review["step_id"], "feedback": "Reviewed the draft"}
        assert request(server, path + "/" + action, reply)[0] == 202
        final = idle(server, path)
        assert "error" not in final
        assert final["phase"] == action + "ed" and final["feedback"] == reply["feedback"]
        assert request(server, path + "/" + action, reply)[0] == 409


def test_studio_exposes_recorded_meta_stages_only_in_task_detail(tmp_path):
    root = tmp_path / "jobs"
    root.mkdir(mode=0o700)
    job_id = "a" * 32
    AutoRun(root / job_id, respond).run(GOAL)
    with online(root, AutoRun) as server:
        _, listing = request(server)
        assert "meta_history" not in listing["jobs"][0]
        code, job = request(server, f"/api/jobs/{job_id}")
        assert code == 200 and job["mode"] == "meta"
        assert job["evidence"]["level"] == "split" and job["evidence"]["checks"] == 12
        phases = [event["phase"] for event in job["meta_history"] if event["generation"] == 1]
        assert phases.index("diagnosis") < phases.index("evaluate") < phases.index("confirm")
        assert job["progress"][0]["passed"] < job["progress"][-1]["passed"]


@pytest.mark.parametrize("action", ["accept", "reject"])
def test_studio_can_poll_and_reopen_real_automatic_decisions(tmp_path, action):
    root = tmp_path / "jobs"

    def factory(directory):
        return AutoRun(directory, respond)

    with online(root, factory) as server:
        code, data = request(server, body={"goal": POEM})
        assert code == 202
        path = f"/api/jobs/{data['id']}"
        review = idle(server, path)
        assert review["phase"] == "review" and "error" not in review
        assert review["evidence"]["level"] == "unscored" and review["evidence"]["reason"]
        assert not review.get("meta_history")
        reply = {"step_id": review["step_id"], "feedback": "Reader decision"}
        assert request(server, path + "/" + action, reply)[0] == 202
        final = idle(server, path)
        assert "error" not in final and final["phase"] == action + "ed"
        assert final["decision"] == "human" and final["feedback"] == "Reader decision"
        assert final["files"] == review["files"]
    with online(root, factory) as server:
        assert idle(server, path)["step_id"] == final["step_id"]
        assert request(server, path + "/" + action, reply)[0] == 409


def test_background_job_cannot_be_started_twice_and_errors_are_redacted(tmp_path):
    released = Event()

    class Interrupted(_Run):
        def run(self, goal, *, inputs):
            released.wait(5)
            raise ValueError("private provider details")

    with online(tmp_path / "jobs", Interrupted) as server:
        try:
            _, data = request(server, body={"goal": "Draft"})
            path = f"/api/jobs/{data['id']}"
            _, status = request(server, path)
            assert status["running"] and status["phase"] == "starting"
            assert status["actions"] == []
            assert request(server, path + "/resume", {"step_id": "first"})[0] == 409
        finally:
            released.set()
        failed = idle(server, path)
        assert failed["phase"] == "blocked" and "private" not in failed["error"]


def test_assets_and_local_session_boundary(tmp_path):
    with online(tmp_path / "jobs") as server:
        assert server.server_address[0] == "127.0.0.1"
        for path in ("/", "/style.css", "/app.js"):
            code, data = request(server, path, headers={"X-EvoKit-Token": ""})
            assert code == 200 and server.token.encode() not in data
        for header in (
            {"X-EvoKit": ""},
            {"X-EvoKit-Token": ""},
            {"Origin": "https://unrelated.example"},
            {"Host": "unrelated.example"},
        ):
            assert request(server, headers=header)[0] == 403
            assert request(server, body={"goal": "Edit notes"}, headers=header)[0] == 403
        assert request(server, method="POST")[0] == 403  # Missing Origin
        assert request(server, method="OPTIONS")[0] >= 400
        assert request(server, "/api/jobs/../../outside")[0] == 404
        assert request(server, "/api/jobs/" + "f" * 32)[0] == 404
        assert request(server, "/__init__.py")[0] == 404
        assert request(server)[1]["jobs"] == []


def test_only_goals_and_bounded_public_text_inputs_are_accepted(tmp_path):
    with online(tmp_path / "jobs") as server:
        for invalid in (
            {"goal": " "},
            {"goal": "a" * 8193},
            {"goal": "Draft", "command": ["custom"]},
            {"goal": "Draft", "agent": "custom"},
            {"goal": "Draft", "inputs": {".env": "text"}},
            {"goal": "Draft", "inputs": {"../private": "text"}},
            {"goal": "Draft", "inputs": {"x": "a" * 1048577}},
            '{"goal":"Draft","goal":"Other"}',
            "[]",
        ):
            code, response = request(server, body=invalid)
            assert code == 400 and set(response) == {"error"}
        assert request(server, body="{}", headers={"Content-Type": "text/plain"})[0] == 415
        assert request(server, body="{}", headers={"Content-Length": "3145728"})[0] == 413
        assert request(server)[1] == {"jobs": []}


@pytest.mark.skipif(os.name != "posix", reason="POSIX private directory policy")
def test_private_directory_lock_and_link_refusal(tmp_path):
    root = tmp_path / "jobs"
    root.mkdir()
    root.chmod(0o755)
    with pytest.raises(ValueError, match="private"), _studio(root, _Run):
        pytest.fail("Shared directory accepted")
    root.chmod(0o700)
    job = "a" * 32
    (root / job).symlink_to(tmp_path, target_is_directory=True)
    with online(root) as server:
        with pytest.raises(ValueError, match="already active"), _studio(root, _Run):
            pytest.fail("Concurrent Studio accepted")
        assert request(server, "/api/jobs/" + job)[0] == 404
        assert request(server)[1] == {"jobs": []}
