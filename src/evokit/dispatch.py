"""Journal external calls before sending work and reuse durable replies after restart."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .agents import Agent
from .storage import atomic_json, canonical, digest, file_lock, safe_name


def _record(path: Path, identity: str, reply: dict) -> dict:
    if not isinstance(reply, dict) or len(canonical(reply)) > 4 * 1024 * 1024:
        raise ValueError("Expected a JSON object no larger than 4 MiB")
    atomic_json(path, {"request": identity, "reply": reply})
    return reply


def dispatch(directory: Path, step_id: str, agent: Agent | None, request: dict) -> dict:
    """Send one request per checkpoint, returning a retained response on replay.

    Args:
        directory: Private directory for the owning run.
        step_id: Committed workflow checkpoint.
        agent: Worker selected by the trusted host. Omit to replay an existing reply.
        request: Public task and response contract.

    Returns:
        dict: Untrusted worker reply for domain validation.
    """
    path = directory / (safe_name(step_id) + ".json")
    identity = digest(request)
    with file_lock(path.with_suffix(".lock"), timeout=0):
        if path.exists():
            receipt = json.loads(path.read_bytes())
            if receipt["request"] != identity:
                raise ValueError("Request differs from the original dispatch")
            if "reply" not in receipt:
                raise ValueError(
                    f"Unresolved call at {step_id}. Reconcile it with evokit resolve before resuming."
                )
            return receipt["reply"]
        if agent is None:
            raise ValueError(f"Provide a {request.get('role', 'worker')} adapter to resume")
        atomic_json(path, {"request": identity})
        # A Python callback must not mutate the live checkpoint through borrowed references.
        reply = agent(json.loads(canonical(request)))
        return _record(path, identity, reply)


def resolve(directory: Path, step_id: str, reply: dict[str, Any]) -> None:
    """Attach a recovered response to an existing call without executing it again.

    Args:
        directory: Private dispatch directory.
        step_id: Current unresolved checkpoint, verified by the workflow host.
        reply: Operator-reconciled result. Normal validation still runs on resume.

    Returns:
        None. Any previous invalid response is retained alongside the correction.
    """
    path = directory / (safe_name(step_id) + ".json")
    with file_lock(path.with_suffix(".lock"), timeout=0):
        if not path.is_file():
            raise ValueError("No call exists for that step")
        receipt = json.loads(path.read_bytes())
        atomic_json(directory / f"{step_id}.{digest(receipt)}.original", receipt)
        _record(path, receipt["request"], reply)
