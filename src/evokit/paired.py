"""Bounded META comparisons for goals without a clean three-way evaluation split."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .analysis import compare, estimate_noise
from .evaluation import EvaluationScenario
from .harness import Step
from .revisions import validated_revision
from .storage import atomic_json, digest


class PairedTrial:
    """Compare staged drafts on identical public checks, retaining only verified gains.

    Args:
        directory: Private snapshot storage for this goal.
        scenario: Audited and frozen checks shared by every candidate.
    """

    def __init__(self, directory: Path, scenario: EvaluationScenario) -> None:
        self._directory = directory
        self._scenario = scenario

    def save(self, files: dict[str, str]) -> str:
        """Keep a candidate outside the journal and bind it to the exact reviewed bytes."""
        version = digest(files)
        path = self._directory / f"{version}.json"
        if not path.exists():
            atomic_json(path, files)
        self.load(version)
        return version

    def load(self, version: str) -> dict[str, str]:
        """Read and verify the file map before every review, comparison and delivery."""
        files = json.loads((self._directory / f"{version}.json").read_bytes())
        if digest(files) != version:
            raise ValueError("Paired META snapshot changed")
        return files

    def measure(self, version: str) -> dict[str, Any]:
        """Repeat each frozen check and report any inconsistent outcome as unresolved."""
        files = self.load(version)
        reports = [self._scenario.summary(files) for _ in range(2)]
        tasks = self._scenario.tasks()
        rows = [
            {
                "task_id": task.id,
                "repeat": index,
                "outcome": check["passed"],
                "group": task.group,
                "seconds": 1,
                "cost": {"checks": 1},
            }
            for index, report in enumerate(reports)
            for task, check in zip(tasks, report["checks"], strict=True)
        ]
        summary = reports[0]
        for item, repeat in zip(summary["checks"], reports[1]["checks"], strict=True):
            if item["passed"] != repeat["passed"]:
                item["passed"] = False
                summary["limitations"].append("A repeated check was inconsistent.")
        summary["passed"] = sum(check["passed"] for check in summary["checks"])
        return {"rows": rows, "summary": summary}

    @staticmethod
    def compare(incumbent: dict, candidate: dict) -> dict:
        """Require a gain above measured noise and forbid any per-check regression."""
        paired = compare(incumbent["rows"], candidate["rows"], "mean")
        threshold = max(estimate_noise(arm["rows"])["threshold"] for arm in (incumbent, candidate))
        return {
            "net": paired["net"],
            "threshold": threshold,
            "fixes": len(paired["fixes"]),
            "breaks": len(paired["breaks"]),
            "adopted": paired["net"] > threshold and not paired["breaks"],
        }

    def advance(
        self,
        step: Step,
        propose: Callable[[Step, dict, list[dict], str], dict],
        review: Callable[[Step, dict, dict, str], dict],
    ) -> Step:
        """Run one durable experiment phase with the host's proposal and review adapters.

        Args:
            step: Current goal checkpoint with private snapshot and measurement references.
            propose: Ask for a revision using public failure feedback.
            review: Inspect the actual before and after snapshots before scoring.

        Returns:
            Step: Next recorded META phase. The goal controller stages a stopped trial.
        """
        data = step.data
        phase = data["meta_phase"]
        metrics = data["metrics"]
        if phase == "baseline":
            data["incumbent"] = self.measure(data["base"])
            metrics["experiment_cost"]["checks"] += len(data["incumbent"]["rows"])
            return self._check_stop(data)
        current = self.load(data["base"])
        if phase == "propose":
            feedback = self._scenario.feedback(data["incumbent"]["summary"])
            reply = propose(step, current, [], feedback)
            files = validated_revision(current, reply, task_run=True)
            if files is None:
                return self._stop(data, "unchanged")
            data["revision"] = {
                "version": self.save(files),
                "mechanism": reply["mechanism"],
                "falsification": reply["falsification"],
                "predicted_effect": reply["predicted_effect"],
            }
            metrics["proposals"] += 1
            return Step("evolve", {**data, "meta_phase": "review"})
        revision = data["revision"]
        if phase == "review":
            verdict = review(step, current, self.load(revision["version"]), revision["mechanism"])
            if not verdict["passed"]:
                return self._check_stop(data)
            return Step("evolve", {**data, "meta_phase": "evaluate"})
        if phase == "evaluate":
            result = self.measure(revision["version"])
            metrics["experiment_cost"]["checks"] += len(result["rows"])
            comparison = self.compare(data["incumbent"], result)
            metrics["comparisons"].append(
                {
                    "generation": data["generation"],
                    "predicted_effect": revision["predicted_effect"],
                    **comparison,
                }
            )
            if comparison["adopted"]:
                metrics["adoptions"] += 1
                data.update(base=revision["version"], incumbent=result)
            else:
                data["feedback"] = (
                    "The last change failed the paired comparison. Improve a failed criterion "
                    "without losing any passing criterion."
                )
            return self._check_stop(data)
        raise ValueError("Unknown paired META phase")

    @staticmethod
    def _stop(data: dict, reason: str) -> Step:
        return Step("evolve", {**data, "meta_phase": "stopped", "stop_reason": reason})

    def _check_stop(self, data: dict) -> Step:
        data.pop("revision", None)
        summary = data["incumbent"]["summary"]
        data.setdefault("progress", []).append(
            {
                "generation": data["generation"],
                "passed": summary["passed"],
                "total": summary["total"],
            }
        )
        if summary["passed"] == summary["total"]:
            return self._stop(data, "checks_passed")
        if data["generation"] >= data["max_generations"]:
            return self._stop(data, "max_generations")
        return Step(
            "evolve", {**data, "meta_phase": "propose", "generation": data["generation"] + 1}
        )
