"""Measure changes to worker instructions by replaying frozen task cases."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from types import CodeType

import jsonschema

from .agents import Agent, _decode
from .analysis import compare
from .anchors import code_fingerprint
from .dispatch import dispatch
from .evaluation import EvaluationScenario
from .scenario import Result, Scenario, StageCache, Task
from .storage import canonical, digest
from .task_run import _PLAN, _validate_files, _validate_targets, worker_request

Evaluator = Callable[[dict, dict[str, str]], bool]


def _strategy(version_dir: Path) -> dict | None:
    path = version_dir / "strategy.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
        raise ValueError("Expected one small strategy.json file")
    strategy = _decode(path.read_text(encoding="utf-8"))
    text = strategy.get("instructions")
    if (
        set(strategy) != {"instructions"}
        or not isinstance(text, str)
        or len(text) > 4096
        or "\0" in text
        or (text and not text.strip())
    ):
        raise ValueError("Expected strategy instructions of at most 4096 characters")
    return {"version": digest(text), "instructions": text} if text else None


def _case(value: dict) -> dict:
    required = {"goal", "plan", "inputs"}
    if not isinstance(value, dict) or not required <= value.keys() <= required | {
        "suite",
        "draft_options",
    }:
        raise ValueError("A practice case needs a goal, inputs, plan and optional suite")
    goal = value["goal"]
    if not isinstance(goal, str) or not goal.strip() or "\0" in goal or len(goal) > 8192:
        raise ValueError("Invalid practice goal")
    try:
        jsonschema.validate(value["plan"], _PLAN)
        if "draft_options" in value:
            options = value["draft_options"]
            if (
                not isinstance(options, dict)
                or options.keys() != {"required", "instructions"}
                or not isinstance(options["instructions"], str)
                or len(options["instructions"]) > 4096
                or options["required"] is not None
                and (
                    not isinstance(options["required"], list)
                    or sorted(options["required"]) != sorted(value["plan"]["deliverables"])
                )
            ):
                raise ValueError("Invalid draft options")
        _validate_targets(value["plan"]["deliverables"])
        _validate_files(value["inputs"])
        return _decode(canonical(value))
    except (jsonschema.ValidationError, ValueError, TypeError, RecursionError):
        raise ValueError("Invalid practice case") from None


def _evaluator_code(evaluator: Evaluator) -> str | None:
    code = getattr(evaluator, "__code__", None)
    if code is None:
        code = getattr(evaluator.__call__, "__code__", None)
    return code_fingerprint(code) if isinstance(code, CodeType) else None


class PracticeScenario(Scenario):
    """Replay a fixed worker with only its strategy instructions editable.

    Args:
        cases: Distinct goals and input maps with a frozen plan and optional suite.
        worker: The production draft worker. Use a fresh context for every call.
        directory: Private dispatch receipts dedicated to this practice epoch.
        evaluator: Optional trusted Python scorer receiving a detached case and
            actual worker files. Without one, each case needs a declarative suite.
        evaluator_version: Change when evaluator behavior or dependencies change.
        worker_version: Change when worker identity, model or configuration changes.

    Raises:
        ValueError: Invalid archive, duplicate cases or unsupported evaluator.
    """

    editable = ("strategy.json",)
    scorer_version = "practice-1"

    def __init__(
        self,
        cases: list[dict],
        worker: Agent,
        directory: Path,
        *,
        evaluator: Evaluator | None = None,
        evaluator_version: str = "generated-1",
        worker_version: str = "worker-1",
    ) -> None:
        if not isinstance(cases, list) or not cases:
            raise ValueError("Practice requires a nonempty list of cases")
        if not callable(worker) or (evaluator is not None and not callable(evaluator)):
            raise ValueError("Expected callable worker and evaluator")
        versions = (worker_version, evaluator_version)
        if any(not isinstance(v, str) or not v.strip() for v in versions):
            raise ValueError("Worker and evaluator versions must be nonempty")
        self._directory = directory.absolute()
        self._worker = worker
        self._evaluator = evaluator
        self._cases: dict[str, dict] = {}
        self._scorers: dict[str, EvaluationScenario] = {}
        for value in cases:
            case = _case(value)
            key = "case_" + digest([case["goal"], case["inputs"]])
            if key in self._cases:
                raise ValueError("Practice requires distinct goal and input pairs")
            self._cases[key] = case
            if "suite" in case:
                # No execution mode is available for archived program checks, even
                # when a separate trusted evaluator would supersede their scores.
                self._scorers[key] = EvaluationScenario(case["plan"], case["inputs"], case["suite"])
            elif evaluator is None:
                raise ValueError("A practice case requires a suite or a trusted evaluator")

        self.execution_config = {
            "cases": digest(list(self._cases.values())),
            "worker_version": worker_version,
            "worker_request": code_fingerprint(worker_request.__code__),
            "evaluator_version": evaluator_version,
            "custom_evaluator": evaluator is not None,
            "evaluator_code": _evaluator_code(evaluator) if evaluator is not None else None,
            "suites": digest([s.execution_config for s in self._scorers.values()]),
        }

    def tasks(self) -> list[Task]:
        """Return opaque task identities in archive order, without the private cases."""
        return [Task(key, {}) for key in self._cases]

    def run_and_score(self, version_dir: Path, task: Task) -> Result:
        """Produce and score the first draft for one archived case.

        Args:
            version_dir: Checkout containing the strategy to test.
            task: Opaque task from this scenario.

        Returns:
            Result: Binary score with no case details or worker output.
        """
        return self._run(version_dir, task, 0)

    def run_replay(self, version_dir: Path, task: Task, cache: StageCache, repeat: int) -> Result:
        """Replay a retained call only for its original arm and repeat.

        Args:
            version_dir: Checkout for this task slot.
            task: Opaque task from this scenario.
            cache: Shared stage cache, unused for independent worker samples.
            repeat: Zero-based repeat within the current arm.

        Returns:
            Result: One scored worker invocation.
        """
        return self._run(version_dir, task, repeat)

    def _run(self, version_dir: Path, task: Task, repeat: int) -> Result:
        case = self._cases[task.id]
        strategy = _strategy(version_dir)
        # Workspace stages runs/<run_id>/arms/<slot>. Smoke, selection and later
        # generations can all have a repeat zero for the same task and strategy.
        arm = version_dir.parent.parent.name if version_dir.parent.name == "arms" else None
        step_id = digest([self.execution_config, task.id, strategy, arm, repeat])
        request = worker_request(
            step_id,
            case["goal"],
            case["plan"],
            case["inputs"],
            strategy=strategy,
            **case.get("draft_options", {}),
        )
        try:
            reply = dispatch(self._directory, step_id, self._worker, request)
            jsonschema.validate(reply, request["response_schema"])
            files = _decode(canonical(reply["files"]))
            _validate_files(files)
            if self._evaluator is not None:
                passed = self._evaluator(deepcopy(case), files)
                if type(passed) is not bool:
                    raise ValueError("Expected a boolean judgment")
            else:
                report = self._scorers[task.id].summary(files)
                passed = report["passed"] == report["total"] > 0 and not report["limitations"]
        except Exception:
            # Workspace records exceptions as errored rows. Invalid or uncertain
            # calls must block promotion without copying private data into a card.
            raise ValueError("Practice call or evaluation failed") from None
        return Result(passed, "Passed" if passed else "Failed", {"calls": 1}, seconds=1)

    def secondary_guards(self, parent: list[dict], child: list[dict], noise: list[dict]) -> dict:
        """Require a strict gain and no per-case regressions on each paired split.

        Args:
            parent: Complete incumbent observations.
            child: Candidate observations on the same cases and repeats.
            noise: Incumbent noise evidence handled separately by META.

        Returns:
            dict: Verdict and aggregate counts with all case identities withheld.
        """
        paired = compare(parent, child, "mean")
        return {
            "passed": paired["net"] > 0 and not paired["breaks"],
            "metrics": {"net": paired["net"], "regressions": len(paired["breaks"])},
        }
