"""Operator-owned experience and promoted strategies, scoped to one task family."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from .storage import Ledger, atomic_json, canonical, digest, file_lock, safe_name, safe_path

_EVIDENCE = {"trial_id", "verdict", "selection_net", "confirmation_net", "reviewed", "candidate"}


def _identifier(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid identifier")
    return safe_name(value)


def _snapshot(value: dict) -> dict:
    # Detach nested values from caller-owned dictionaries before validation.
    try:
        if isinstance(value, dict):
            copy = json.loads(canonical(value))
            if copy == value:
                json.dumps(copy, ensure_ascii=False).encode()
                return copy
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    raise ValueError("Expected a UTF-8 JSON object with finite values")


def _positive(value: Any) -> bool:
    if type(value) is int:
        return value > 0
    return type(value) is float and value > 0 and math.isfinite(value)


def _version(instructions: str, evidence: dict) -> str:
    if (
        not isinstance(instructions, str)
        or not instructions.strip()
        or "\0" in instructions
        or len(instructions) > 4096
    ):
        raise ValueError("Expected 1 to 4096 characters of nonblank strategy instructions")
    try:
        instructions.encode()
    except UnicodeEncodeError:
        raise ValueError("Strategy instructions must be UTF-8") from None
    version = digest(instructions)
    if (
        not isinstance(evidence, dict)
        or evidence.keys() != _EVIDENCE
        or evidence["candidate"] != version
        or evidence["verdict"] != "confirmed"
        or evidence["reviewed"] is not True
        or not _positive(evidence["selection_net"])
        or not _positive(evidence["confirmation_net"])
    ):
        raise ValueError("Expected confirmed, reviewed evidence with positive gains")
    _identifier(evidence["trial_id"])
    return version


class StrategyLibrary:
    """Keep private operator history separate from the active strategy.

    Args:
        root: Host-selected storage directory shared by related families.
        family: Explicit portable task family identifier.

    The trusted host supplies the trial evidence. The library validates its
    shape, linkage and gains. Only current() is intended for worker context.
    """

    def __init__(self, root: Path, family: str) -> None:
        self.family = safe_path(_identifier(family))
        root = root.resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.directory = root / self.family
        self.directory.mkdir(mode=0o700, exist_ok=True)
        if self.directory.is_symlink() or self.directory.resolve() != self.directory:
            raise ValueError("Expected a private family directory without links")
        if os.name == "posix":
            info = self.directory.stat()
            if root.stat().st_mode & 0o022 or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Use a private family directory under a trusted library root")
        self._episodes = Ledger(self.directory / "experiences.jsonl")
        self._strategies = Ledger(self.directory / "strategies.jsonl")

    def _read(self, ledger: Ledger, kind: str) -> list[dict]:
        # Ledger checks every link. A separate tip detects a lost complete suffix.
        # A crash after append can leave the tip pointing to a verified prefix.
        tip = ledger.path.with_suffix(".tip")
        try:
            if ledger.path.is_symlink() or tip.is_symlink():
                raise ValueError
            events = ledger.history()
            if events:
                with ledger.path.open("rb") as stream:
                    stream.seek(-1, os.SEEK_END)
                    if stream.read(1) != b"\n":
                        raise ValueError
            if tip.exists():
                saved = json.loads(tip.read_bytes())
                count = saved["count"]
                if not 1 <= count <= len(events) or saved["hash"] != events[count - 1]["hash"]:
                    raise ValueError
            for event in events:
                if event["kind"] != kind or event["data"]["family"] != self.family:
                    raise ValueError
            return [event["data"] for event in events]
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
            raise ValueError("Strategy library ledger integrity failure") from None

    @staticmethod
    def _checkpoint(ledger: Ledger, count: int, event: dict | None = None) -> None:
        tip = ledger.path.with_suffix(".tip")
        if event is None:
            # A replay after a failed tip write must protect the recovered suffix too.
            if tip.exists() and json.loads(tip.read_bytes())["count"] == count:
                return
            event = ledger.history()[-1]
        atomic_json(tip, {"count": count, "hash": event["hash"]})

    def _append(self, ledger: Ledger, kind: str, data: dict, count: int) -> None:
        if not ledger.path.exists():
            ledger.path.touch(mode=0o600, exist_ok=False)
        event = ledger.append(kind, {"family": self.family, **data})
        self._checkpoint(ledger, count + 1, event)

    def _records(self) -> dict[str, dict]:
        records = {}
        for row in self._read(self._episodes, "experience"):
            if row.keys() != {"family", "job_id", "experience"}:
                raise ValueError("Malformed experience record")
            job_id = _identifier(row["job_id"])
            experience = row["experience"]
            if job_id in records or not isinstance(experience, dict) or "job_id" in experience:
                raise ValueError("Duplicate or malformed experience record")
            records[job_id] = experience
        return records

    def record(self, job_id: str, experience: dict) -> None:
        """Append a private episode once, preserving the original decision.

        Args:
            job_id: Stable job identifier within this family.
            experience: Operator-owned JSON data. The library adds job_id on read.

        Raises:
            ValueError: Invalid data, a conflicting job ID or damaged history.
        """
        job_id = _identifier(job_id)
        experience = _snapshot(experience)
        if "job_id" in experience:
            raise ValueError("Pass job_id separately from the experience")
        with file_lock(self.directory / "record.lock"):
            records = self._records()
            if job_id in records:
                if digest(records[job_id]) != digest(experience):
                    raise ValueError("Conflicting experience for an existing job_id")
                self._checkpoint(self._episodes, len(records))
                return
            data = {"job_id": job_id, "experience": experience}
            self._append(self._episodes, "experience", data, len(records))

    def experiences(self) -> list[dict]:
        """Read the operator's private episodes, oldest first, with their job IDs."""
        with file_lock(self.directory / "record.lock"):
            return [{**data, "job_id": job_id} for job_id, data in self._records().items()]

    def _versions(self) -> tuple[dict, dict[str, dict]]:
        current = {"version": digest(""), "instructions": ""}
        trials = {}
        for row in self._read(self._strategies, "published"):
            if row.keys() != {"family", "parent", "instructions", "evidence"}:
                raise ValueError("Malformed strategy record")
            version = _version(row["instructions"], row["evidence"])
            trial_id = row["evidence"]["trial_id"]
            if (
                trial_id in trials
                or row["parent"] != current["version"]
                or version == row["parent"]
            ):
                raise ValueError("Duplicate trial or inconsistent strategy lineage")
            trials[trial_id] = row
            current = {"version": version, "instructions": row["instructions"]}
        return current, trials

    def current(self) -> dict:
        """Read only the active version and instructions. New families start with empty text."""
        with file_lock(self.directory / "publish.lock"):
            return self._versions()[0]

    def publish(self, parent: str, instructions: str, *, evidence: dict) -> dict:
        """Publish a reviewed strategy against the exact evaluated parent.

        Args:
            parent: Content digest of the strategy used as the baseline.
            instructions: New reusable text for this family.
            evidence: Trusted trial ID, candidate digest, review, verdict and net gains.

        Returns:
            dict: The committed version and instructions. An exact replay returns
            the original trial result without rolling back subsequent publications.

        Raises:
            ValueError: Invalid evidence, stale baseline, conflicting trial ID,
                unchanged instructions or damaged history.
        """
        if not isinstance(parent, str):
            raise ValueError("Expected a strategy parent version")
        evidence = _snapshot(evidence)
        version = _version(instructions, evidence)
        trial_id = evidence["trial_id"]
        data = {"parent": parent, "instructions": instructions, "evidence": evidence}
        with file_lock(self.directory / "publish.lock"):
            current, trials = self._versions()
            if trial_id in trials:
                if digest(trials[trial_id]) != digest({"family": self.family, **data}):
                    raise ValueError("Conflicting publication for an existing trial_id")
                self._checkpoint(self._strategies, len(trials))
            else:
                if current["version"] != parent:
                    raise ValueError("Stale strategy parent")
                if version == parent:
                    raise ValueError("Strategy instructions are unchanged")
                self._append(self._strategies, "published", data, len(trials))
        return {"version": version, "instructions": instructions}
