"""Exercise a replaceable worker and independent operator review against the Node runner."""

import runpy
import shutil
from contextlib import closing
from pathlib import Path

import pytest

from evokit import Meta, Workspace

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_scripted_worker_requires_matching_evidence():
    demo = runpy.run_path(str(EXAMPLES / "managed_meta.py"))
    with pytest.raises(ValueError, match="global prefix"):
        demo["scripted_worker"]([])


@pytest.mark.parametrize("replacement", ["", "QUIET:"], ids=["remove", "replace"])
def test_managed_echo_callable(tmp_path, backend_config, replacement):
    demo = runpy.run_path(str(EXAMPLES / "managed_meta.py"))
    root = shutil.copytree(
        EXAMPLES / "command-echo",
        tmp_path / "scenario",
        ignore=shutil.ignore_patterns(".evokit", "__pycache__"),
    )
    config = root / "scenario.yaml"
    backend_config(config)
    requests = []

    def worker(cards):
        requests.append(cards)
        candidate = demo["scripted_worker"](cards)
        # Keep the same claims even when the actual patch introduces another prefix.
        candidate["patch"] = candidate["patch"].removesuffix("+\n") + f"+{replacement}\n"
        return candidate

    with closing(Workspace.open(config)) as workspace:
        initial = workspace.current()
        state = demo["run"](workspace, worker)
        assert len(requests) == 1 and requests[0]
        assert state["phase"] == "stopped"
        assert state["base"] == workspace.current()
        assert Meta(workspace).status()["base"] == state["base"]
        metrics = workspace.metrics()
        if replacement:
            assert workspace.current() == initial
            assert metrics["adoptions"] == metrics["confirmation"]["decisions"] == 0
        else:
            assert workspace.current() != initial
            assert metrics["adoptions"] == 1
            assert metrics["confirmation"] == {"decisions": 1, "rate": 1.0}
            checkout = workspace.materialize(workspace.current(), tmp_path / "confirmed")
            assert (checkout / "prefix.txt").read_bytes() == b"\n"
        assert (root / "prefix.txt").read_bytes() == b"LOUD:\n"
