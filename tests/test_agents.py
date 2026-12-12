"""Offline adapter checks. No vendor client or real model is invoked."""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from evokit import agents
from evokit.agents import make_agent

REQUEST = {
    "instruction": "Choose a title",
    "response_schema": {"type": "object"},
    "text": "Résumé\nDeuxième ligne",
}


def test_command_receives_exact_request_in_fresh_directory(monkeypatch):
    monkeypatch.setenv("EVOKIT_API_KEY", "fixture")
    script = """
import json, os, sys
from pathlib import Path
assert 'EVOKIT_API_KEY' not in os.environ
assert not Path('marker').exists()
Path('marker').touch()
print(json.dumps(json.load(sys.stdin)))
"""
    command = [sys.executable, "-c", script]
    worker = make_agent("command", command=command, sandbox="trusted")
    command.clear()
    assert worker(REQUEST) == worker(REQUEST) == REQUEST


@pytest.mark.parametrize("name", ["codex", "claude"])
def test_vendor_request_uses_stdin_and_minimal_credentials(name, monkeypatch):
    monkeypatch.setenv("CODEX_API_KEY", "codex-fixture")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-fixture")
    monkeypatch.setenv("EVOKIT_API_KEY", "not-for-cli")
    calls = []

    def client(argv, *, stdin, files, timeout, sandbox, env):
        calls.append(argv)
        assert argv[0] == name
        assert argv[argv.index("--model") + 1] == "chosen"
        assert files == {} and timeout == 13 and sandbox == "trusted"
        assert json.loads(stdin.split("\n", 1)[1]) == REQUEST
        assert "fixture" not in str(argv) + stdin
        assert REQUEST["instruction"] not in str(argv)
        if name == "codex":
            assert env == {"CODEX_API_KEY": "codex-fixture"}
            assert argv[1] == "exec" and argv[-1] == "-"
            assert "--ignore-user-config" in argv and "--ephemeral" in argv
            assert argv[argv.index("--sandbox") + 1] == "read-only"
            assert "features.shell_tool=false" in argv
            assert "mcp_servers={}" in argv
        else:
            assert env == {"ANTHROPIC_API_KEY": "anthropic-fixture"}
            assert "--bare" in argv and "--strict-mcp-config" in argv
            assert argv[argv.index("--tools") + 1] == ""
            assert "--no-session-persistence" in argv
        return '{"title":"ok"}\n'

    monkeypatch.setattr(agents, "run_process", client)
    monkeypatch.setattr(agents, "validate_command", lambda *_: None)
    worker = make_agent(name, model="chosen", timeout=13)
    assert not calls
    assert worker(REQUEST) == {"title": "ok"}
    assert len(calls) == 1


def test_codex_uses_trusted_operator_home_for_installed_login(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))

    def client(argv, **kwargs):
        assert kwargs["env"] == {"CODEX_HOME": str(tmp_path.resolve())}
        return "{}"

    monkeypatch.setattr(agents, "run_process", client)
    monkeypatch.setattr(agents, "validate_command", lambda *_: None)
    assert make_agent("codex")(REQUEST) == {}


@pytest.mark.parametrize(
    "bad",
    [
        "[]",
        '{"score":1,"score":2}',
        '{"score":NaN}',
        '{"score":1e999}',
        'Markdown text\n{"title":"ok"}\n',
        '{"title":"ok"} {}',
        '{"title":"fixture',
    ],
)
def test_bad_replies_are_rejected_without_logging_content(monkeypatch, bad):
    monkeypatch.setattr(agents, "validate_command", lambda *_: None)
    monkeypatch.setattr(agents, "run_process", lambda *args, **kwargs: bad)
    with pytest.raises(ValueError, match="JSON object") as error:
        make_agent("command", command=["fixture"], sandbox="bwrap")(REQUEST)
    assert "fixture" not in str(error.value)


@pytest.mark.parametrize(
    "name,kwargs",
    [
        ("unknown", {}),
        ("command", {"command": "python", "sandbox": "trusted"}),
        ("command", {"command": ["program"]}),
        ("command", {"command": ["program"], "sandbox": "unknown"}),
        ("openai", {"model": "test"}),
        ("openai", {"model": "test", "endpoint": "http://example.com/v1/chat/completions"}),
        ("openai", {"model": "test", "endpoint": "https://user@example.com/chat/completions"}),
        ("openai", {"model": "test", "endpoint": "https://example.com/chat/completions?k=v"}),
        ("claude", {"sandbox": "docker:local"}),
        ("codex", {"command": ["override"]}),
        ("codex", {"model": "--option"}),
        ("codex", {"timeout": 0}),
    ],
)
def test_invalid_adapters_fail_before_dispatch(name, kwargs, monkeypatch):
    monkeypatch.setenv("EVOKIT_API_KEY", "fixture")
    with pytest.raises(ValueError):
        make_agent(name, **kwargs)


def test_chat_completions_one_call_per_request_no_redirects_or_retries(monkeypatch):
    key = "fake-http-key"
    monkeypatch.setenv("EVOKIT_API_KEY", key)
    requests = []
    reply = {"content": '{"title":"El título"}'}
    responses = [
        (200, {"choices": [{"message": reply, "finish_reason": "stop"}]}),
        (200, {"choices": [{"message": reply, "finish_reason": "length"}]}),
        (200, {"choices": []}),
        (200, {"choices": [{"message": {"content": "[]"}, "finish_reason": "stop"}]}),
        (302, {"error": key}),
        (429, {"error": key}),
    ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, self.headers["Authorization"], json.loads(data)))
            status, body = responses[len(requests) - 1]
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/redirected")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
            worker = make_agent("openai", endpoint=url, model="chosen")
            with pytest.raises(ValueError, match="instruction"):
                worker({})
            assert not requests
            assert worker(REQUEST) == {"title": "El título"}
            for status, _ in responses[1:]:
                with pytest.raises(RuntimeError if status != 200 else ValueError) as error:
                    worker(REQUEST)
                assert key not in str(error.value)
        finally:
            server.shutdown()
            thread.join()

    assert len(requests) == len(responses)
    for path, auth, data in requests:
        assert path == "/v1/chat/completions" and auth == f"Bearer {key}"
        assert data["model"] == "chosen"
        assert data["response_format"] == {"type": "json_object"}
        assert json.loads(data["messages"][-1]["content"]) == REQUEST
        assert key not in str(data)
