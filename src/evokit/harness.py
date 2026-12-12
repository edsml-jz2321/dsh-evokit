"""Durable workflow driver. Only the trusted workflow can choose a successor."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .storage import file_lock, safe_name


class Journal(Protocol):
    """Minimal chronological journal shared by the file and HB record stores."""

    def history(self) -> list[dict[str, Any]]:
        """Return verified events in commit order."""
        ...

    def append(self, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        """Commit an event and return it with its unique hash."""
        ...


@dataclass(frozen=True)
class Step:
    """A workflow checkpoint with JSON data and an optional external input port.

    Args:
        phase: Workflow-defined phase.
        data: State needed to continue, including references to retained evidence.
        waiting_for: Input port to await. An empty name means controller work.
        terminal: True when no further transitions are permitted.
        step_id: Assigned from the journal at commit. Use as the operation id on replay.
    """

    phase: str
    data: dict[str, Any] = field(default_factory=dict)
    waiting_for: str = ""
    terminal: bool = False
    step_id: str = ""


class Harness:
    """Run a trusted transition function until it needs an agent or operator.

    Args:
        journal: Append-only store shared by all drivers of this workflow.
        directory: Shared lock directory for this journal.
        name: Unique stream name within the journal.
        advance: Trusted function of (checkpoint, reply). Controller steps receive
            None. An interrupted step may execute again with the same step_id, so
            external operations must reconcile that identity before retrying.
    """

    def __init__(
        self,
        journal: Journal,
        directory: Path,
        name: str,
        advance: Callable[[Step, Any], Step],
    ) -> None:
        self._journal = journal
        self._lock = directory / f"workflow-{safe_name(name)}.lock"
        self._start = f"{name}_started"
        self._next = f"{name}_step"
        self._advance = advance

    def _latest(self) -> Step | None:
        for event in reversed(self._journal.history()):
            if event["kind"] in (self._start, self._next):
                return Step(**deepcopy(event["data"]), step_id=event["hash"])
        return None

    def _commit(self, kind: str, step: Step) -> Step:
        if not step.phase or (step.terminal and step.waiting_for):
            raise ValueError("Invalid workflow checkpoint")
        data = {
            "phase": step.phase,
            "data": step.data,
            "waiting_for": step.waiting_for,
            "terminal": step.terminal,
        }
        event = self._journal.append(kind, deepcopy(data))
        return Step(**data, step_id=event["hash"])

    def start(self, initial: Step) -> Step:
        """Claim a fresh stream exactly once.

        Args:
            initial (Step): Initial checkpoint from the trusted host.

        Returns:
            Step: Committed checkpoint, before any execution.
        """
        with file_lock(self._lock, timeout=0):
            if self._latest() is not None:
                raise ValueError("Workflow already started; resume the existing run")
            return self._commit(self._start, initial)

    def status(self) -> Step:
        """Read the last durable checkpoint without running the workflow.

        Args:
            None.

        Returns:
            Step: Current checkpoint for a trusted host.

        Raises:
            ValueError: No workflow has been started.
        """
        checkpoint = self._latest()
        if checkpoint is None:
            raise ValueError("Workflow has not started")
        return checkpoint

    def submit(self, step_id: str, port: str, reply: Any) -> Step:
        """Consume one reply without driving subsequent controller actions.

        Args:
            step_id (str): Checkpoint observed by the worker.
            port (str): Input port authorized by the host, never selected by the reply.
            reply (Any): Domain-specific input for validation by the workflow.

        Returns:
            Step: Committed successor.

        Raises:
            ValueError: The reply is stale, unsolicited or for another port.
        """
        with file_lock(self._lock, timeout=0):
            current = self.status()
            if current.step_id != step_id or not port or current.waiting_for != port:
                raise ValueError("Stale step or unexpected workflow input")
            return self._commit(self._next, self._advance(current, reply))

    def resume(self, *, until: str | None = None) -> Step:
        """Drive automatic actions, preserving progress after each transition.

        Args:
            until: Optional checkpoint before which to pause, without executing it.

        Returns:
            Step: The next request for input or the terminal checkpoint.
        """
        with file_lock(self._lock, timeout=0):
            current = self.status()
            while not current.waiting_for and not current.terminal and current.phase != until:
                current = self._commit(self._next, self._advance(current, None))
            return current

    def reconcile(self, step_id: str, action: Callable[[Step], None]) -> None:
        """Inspect or repair an interrupted external call without advancing the workflow.

        Args:
            step_id: Outstanding checkpoint. Terminal or stale steps are refused.
            action: Trusted host operation on a detached checkpoint under the writer lock.

        Returns:
            None. The workflow still needs to validate the reply on resume.
        """
        with file_lock(self._lock, timeout=0):
            current = self.status()
            if current.step_id != step_id or current.terminal:
                raise ValueError("Stale recovery request")
            action(current)

    def work(self, port: str, worker: Callable[[Step], Any]) -> Step:
        """Run one trusted host adapter outside the writer lock and submit its reply.

        Args:
            port (str): Named input the adapter owns.
            worker (Callable): Adapter for a human, agent or deterministic program.
                Share only the permitted projection of the checkpoint with its client.

        Returns:
            Step: Next checkpoint. A concurrent transition invalidates stale replies.
        """
        current = self.status()
        if not port or current.waiting_for != port:
            raise ValueError("Worker does not own the current workflow input")
        return self.submit(current.step_id, port, worker(current))
