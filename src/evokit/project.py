"""Prepare and operate a measured campaign from a trusted local project."""

from __future__ import annotations

import fnmatch
import json
import math
import re
import shutil
import sys
import tempfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from . import project_eval
from .agents import Agent
from .analysis import split_tasks
from .campaign import Campaign
from .case_design import design_request
from .coordinator import CONTRACT_SCHEMA
from .meta import Meta
from .onboarding import doctor
from .project_scan import inspect_project
from .scenario import Task
from .storage import atomic_json, digest, file_lock, public_path
from .workspace import Workspace

_RUNNER = "_evokit_eval.py"
_FUNCTION = "_evokit_function.py"
_CONFIG = "_evokit.yaml"


def _runtime(root: Path) -> str:
    for name in (".venv/bin/python", ".venv/Scripts/python.exe"):
        if (root / name).is_file():
            return str(root / name)
    return sys.executable


def _prediction(inventory: dict, python: str, function: str | None) -> list[str] | None:
    if function is None and inventory["predictors"]:
        if len(inventory["predictors"]) != 1:
            return None
        path = inventory["predictors"][0]
        return [python if path.endswith(".py") else "node", path]
    functions = inventory["functions"]
    if function is None:
        if len(functions) != 1:
            return None
        function = functions[0]
    if function not in functions:
        raise ValueError("Choose a discovered single-input Python function")
    return [python, "-I", _FUNCTION, function]


def _examples(root: Path, paths: list[str]) -> tuple[dict[str, list[dict]], dict[str, str]]:
    found = {}
    invalid = {}
    for name in paths:
        try:
            found[name] = project_eval.parse_dataset(root / name)
        except ValueError as exc:
            # Ordinary JSON can be project support. Keep malformed labels out of the checkout.
            text = (root / name).read_text(encoding="utf-8-sig")
            if re.search(r'"expected(?:_ids)?"\s*:', text):
                invalid[name] = f"{name} — {exc}"
    return found, invalid


def _split(rows: list[dict]) -> dict[str, list[str]]:
    tasks = [Task(**row) for row in rows]
    return split_tasks(tasks, seed=41, stratified=False)


@dataclass
class Project:
    """A staged experiment plan. Inspect it before running trusted project code.

    Build with Project.inspect(). The source checkout is never the campaign checkout.
    """

    root: Path
    goal: str
    inventory: dict[str, list[str]]
    editable: list[str]
    metric: str
    tasks: list[dict]
    predict: list[str] | None
    python: str
    missing: list[str]
    dataset: Path | None
    design: dict | None = None

    @classmethod
    def inspect(
        cls,
        root: Path,
        goal: str,
        *,
        editable: list[str] | None = None,
        dataset: Path | None = None,
        metric: str | None = None,
        predict: list[str] | None = None,
        function: str | None = None,
        python: str | None = None,
        generate: bool = False,
    ) -> Project:
        """Select a score source without executing the target or sending model requests.

        Args:
            root (Path): Local project directory.
            goal (str): Public objective for the improver.
            editable (list[str] | None): Narrow eligible files by relative glob.
            dataset (Path | None): Explicit labelled JSON or JSONL file.
            metric (str | None): pytest, exact or hit@k. Omit for discovery.
            predict (list[str] | None): JSON stdin/stdout command in the checkout.
            function (str | None): A discovered Python file.py:function taking one input.
            python (str | None): Interpreter for tests and the frozen scorer.
            generate (bool): Request a fresh set of reviewed examples.

        Returns:
            Project: Proposal, including any missing evidence or decisions.
        """
        if not goal.strip() or len(goal) > 8192:
            raise ValueError("Provide a public objective of 1 to 8192 characters")
        if predict is not None and (
            not isinstance(predict, list)
            or not predict
            or not all(isinstance(v, str) and v for v in predict)
        ):
            raise ValueError("Use a nonempty JSON array of predictor arguments")
        if dataset is not None and generate:
            raise ValueError("Choose existing data or generate new cases")
        if metric is None:
            match = re.search(r"(?i)(?<![a-z0-9_])hit\s*@\s*([1-9]\d*)", goal)
            if match:
                metric = "hit@" + match[1]
        if metric is not None and not re.fullmatch(r"pytest|exact|hit@[1-9]\d*", metric):
            raise ValueError("Choose a metric of pytest, exact or hit@k with a positive integer k")
        if function is not None and predict is not None:
            raise ValueError("Choose a Python function or a JSON prediction command")
        if metric == "pytest" and (dataset or predict or function or generate):
            raise ValueError("pytest uses existing tests, without a dataset or predictor")
        inventory = inspect_project(root, goal)
        root = root.resolve()
        python = python or _runtime(root)
        if "/" in python or "\\" in python:
            python = str(Path(python).absolute())
        if predict:
            predict = list(predict)
            for index, arg in enumerate(predict):
                path = Path(arg)
                if not path.is_absolute():
                    if ".." in path.parts:
                        raise ValueError("Use predictor paths inside the staged checkout")
                    continue
                if index == 0 and not path.is_relative_to(root):
                    continue
                resolved = path.resolve()
                relative = (
                    resolved.relative_to(root).as_posix() if resolved.is_relative_to(root) else None
                )
                if relative not in inventory["files"]:
                    if index == 0 and path.parent.name in {"bin", "Scripts"}:
                        continue
                    raise ValueError("Use a predictor script inside the staged project")
                predict[index] = relative
        scope = inventory["editable"]
        if editable is not None:
            scope = []
            for pattern in editable:
                matches = fnmatch.filter(inventory["candidates"], pattern)
                if not matches:
                    raise ValueError(f"No eligible editable files match {pattern!r}")
                scope.extend(name for name in matches if name not in scope)
        missing = []
        if not scope:
            missing.append("Identify the public source or prompt that may change.")
        if any(name.casefold() in {_RUNNER, _CONFIG, _FUNCTION} for name in inventory["files"]):
            raise ValueError("Project contains a reserved EvoKit support file")
        nodes = inventory["tests"]
        data, invalid = _examples(root, inventory["datasets"])
        inventory["warnings"].extend(invalid.values())
        if dataset:
            dataset = dataset.resolve(strict=True)
            if dataset.stat().st_size > 16 * 1024 * 1024:
                raise ValueError("Select a dataset of at most 16 MiB")
            rows = project_eval.parse_dataset(dataset)
        elif metric == "pytest" or (
            metric is None
            and not generate
            and predict is None
            and function is None
            and len(nodes) >= 3
        ):
            metric = "pytest"
            rows = [{"id": "test-" + digest(n)[:16], "payload": {"nodeid": n}} for n in nodes]
        elif not generate and len(data) == 1:
            name, rows = next(iter(data.items()))
            dataset = root / name
        else:
            rows = []
            if not generate and len(data) > 1:
                missing.append("Select one labelled file with --dataset.")
            elif not generate and invalid:
                missing.append(
                    "Fix the labelled data listed in discovery warnings, specify --dataset "
                    "or use --design for new cases."
                )
        if rows and metric != "pytest":
            ranked = "expected_ids" in rows[0]["payload"]
            if metric is not None and ranked != metric.startswith("hit@"):
                raise ValueError("Dataset label type does not match the requested metric")
            if ranked and metric is None:
                missing.append("Choose the ranking cutoff, e.g. --metric hit@5.")
                metric = "hit@k"
        metric = metric or "exact"
        if metric != "pytest":
            predict = predict or _prediction(inventory, python, function)
            if not predict:
                missing.append(
                    "Choose --function file.py:name or a JSON stdin/stdout --predict command."
                )
        if len(rows) < 3:
            missing.append(
                "Supply at least three distinct cases to separate diagnosis, selection "
                "and confirmation. Use existing pytest tests, --dataset or --design."
            )
        return cls(root, goal, inventory, scope, metric, rows, predict, python, missing, dataset)

    def preview(self) -> dict[str, Any]:
        """Report scope, evidence and missing decisions without publishing any labels.

        Args:
            None.

        Returns:
            dict[str, Any]: Operator-facing plan with no executable authority.
        """
        result = {
            "phase": "needs_input" if self.missing else "planned",
            "goal": self.goal,
            "editable": self.editable,
            "metric": self.metric,
            "predict": self.predict,
            "python": self.python,
            "cases": len(self.tasks),
            "discovery": {
                k: self.inventory[k]
                for k in (
                    "languages",
                    "datasets",
                    "commands",
                    "scenarios",
                    "warnings",
                    "predictors",
                    "functions",
                )
            },
            "tests": len(self.inventory["tests"]),
            "missing": self.missing,
            "next": "Resolve missing evidence."
            if self.missing
            else ("Check the metric, scope and runner. Use --execute only for a trusted project."),
        }
        if not self.tasks and self.metric != "pytest" and len(self.missing) == 1:
            result["request"] = design_request(self.goal, self.metric)
        if not self.missing:
            result.update(self._estimate())
        return result

    def _stage(self, directory: Path, latency: float) -> Path:
        scenario = directory / "scenario"
        scenario.mkdir()
        valid, invalid = _examples(self.root, self.inventory["datasets"])
        excluded = valid.keys() | invalid.keys()
        for name in self.inventory["files"]:
            source = self.root / public_path(name)
            if source.resolve(strict=True) != source or not source.is_file():
                raise ValueError("Source tree changed during discovery. Inspect it again.")
            if name in excluded or source == self.dataset:
                continue
            target = scenario / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        shutil.copyfile(project_eval.__file__, scenario / _RUNNER)
        if self.predict and _FUNCTION in self.predict:
            shutil.copyfile(Path(__file__).with_name("project_function.py"), scenario / _FUNCTION)
        atomic_json(directory / "tasks.json", self.tasks)
        command = [self.python, "-I", _RUNNER, self.metric]
        if self.predict:
            command += ["--", *self.predict]
        config = {
            "editable": self.editable,
            "command": command,
            "tasks": "../tasks.json",
            "seed": 41,
            "stratified": False,
            "scorer_version": "project-1",
            "budgets": {"latency_ratio": latency, "cost_ratio": {"runs": 1}},
        }
        path = scenario / _CONFIG
        path.write_text(yaml.safe_dump(config, sort_keys=True), encoding="utf-8")
        return path

    def _estimate(self) -> dict:
        split = _split(self.tasks)
        d, s, c = (len(split[key]) for key in ("diagnosis", "selection", "confirmation"))
        return {
            "counts": {"diagnosis": d, "selection": s, "confirmation": c},
            "calibration_runs": 2 * min(2, d),
            "runs_per_generation": min(2, d) + d + 4 * s + min(2, s) + 2 * c,
        }

    def run(
        self,
        directory: Path,
        *,
        agent: Agent | None = None,
        reviewer: Agent | None = None,
        max_generations: int = 1,
        latency_ratio: float = 1.2,
        budget: int | None = None,
    ) -> dict:
        """Calibrate a trusted project and advance a fresh META campaign.

        Args:
            directory (Path): New host-private destination for the experiment.
            agent (Agent | None): Optional improver. Omit to request a proposal in chat.
            reviewer (Agent | None): Optional independent operator review adapter.
            max_generations (int): Positive limit on proposal rounds.
            latency_ratio (float): Maximum measured candidate to incumbent latency ratio.
            budget (int | None): Cap on project invocations including calibration.
                Defaults to enough for one approved candidate per generation.
                Agent calls and synthetic scorer controls are separate.

        Returns:
            dict: Pending request, final result or evidence that prevented startup.
        """
        if self.missing:
            return self.preview()
        if type(max_generations) is not int or max_generations < 1:
            raise ValueError("Use a positive generation limit")
        if not math.isfinite(latency_ratio) or latency_ratio <= 0:
            raise ValueError("Use a positive finite latency ratio")
        if agent is not None and agent is reviewer:
            raise ValueError("Choose an independent reviewer")
        estimate = self._estimate()
        calibration = estimate["calibration_runs"]
        per_generation = estimate["runs_per_generation"]
        if budget is None:
            budget = calibration + max_generations * per_generation
        if type(budget) is not int or budget < calibration + per_generation:
            raise ValueError(f"Reserve at least {calibration + per_generation} project runs")
        contract = {
            "objective": self.goal,
            "require_improvement": True,
            "max_proposals": 1,
            "guards": {"latency_ratio": latency_ratio, "cost_ratio": {"runs": 1}},
            "confirmation_rule": {"min_net": 0},
            "noise_plan": {"repeats": 2, "method": "paired flip rate and net spread"},
            "budget": {
                "unit": "runs",
                "total": budget - calibration,
                "per_generation": min(budget - calibration, per_generation),
            },
            "stagnation_window": 2,
        }
        jsonschema.validate(contract, CONTRACT_SCHEMA)
        directory = directory.resolve()
        directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        (directory / ".evokit-project").touch(exist_ok=False)
        config = self._stage(directory, latency_ratio)
        atomic_json(directory / "contract.json", contract)
        # Calibration uses its own epoch. A managed campaign must start before any arm.
        controls = project_eval.check_controls(self.metric, self.tasks, python=self.python)
        calibration_root = directory / "calibration"
        shutil.copytree(config.parent, calibration_root)
        report = doctor(calibration_root / _CONFIG, run=True)
        checks = report["checks"]
        verdict = {
            "controls": controls,
            "checks": {k: v for k, v in checks.items() if k != "scorer_sanity"},
            "repeat_agreement": report.get("outcome_agreement"),
            "metric": self.metric,
            "counts": estimate["counts"],
            "evidence": "existing_tests" if self.metric == "pytest" else "label_controls",
        }
        if self.design is not None:
            verdict.update(evidence="reviewed_synthetic", design=self.design)
        atomic_json(directory / "calibration.json", verdict)
        if (
            any(c["status"] != "pass" for c in verdict["checks"].values())
            or report.get("outcome_agreement") != 1
            or (report.get("cost_per_task") or {}).get("runs") != 1
        ):
            return {
                "phase": "calibration_failed",
                "state": str(directory),
                "calibration": verdict,
                "next": "Check dependencies, the predictor protocol and repeatability. "
                "Inspect local calibration results before preparing a new run.",
            }
        with closing(Workspace.open(config)) as ws:
            if ws.current() != report["version"]:
                raise ValueError("Editable inputs changed during calibration")
            ws.version_files(ws.current())
            atomic_json(
                directory / "project.json",
                {
                    "epoch": ws._epoch()["id"],
                    "initial": ws.current(),
                    "generations": max_generations,
                    "config": digest(config.read_text(encoding="utf-8")),
                    "contract": digest(contract),
                    "calibration": digest(verdict),
                },
            )
        return self.resume(directory, agent=agent, reviewer=reviewer, execute=True)

    @staticmethod
    def resume(
        directory: Path,
        *,
        agent: Agent | None = None,
        reviewer: Agent | None = None,
        execute: bool = False,
        step_id: str | None = None,
        reply: dict | None = None,
    ) -> dict:
        """Inspect a trusted checkpoint or continue its existing run with frozen settings.

        Args:
            directory (Path): Trusted operator directory returned by run.
            agent (Agent | None): Improver for pending and future steps.
            reviewer (Agent | None): Independent reviewer for upcoming changes.
            execute (bool): Permit project execution and configured agent calls.
            step_id (str | None): Current step for a manual response.
            reply (dict | None): Proposal or authorized operator decision matching the schema.

        Returns:
            dict: Current state, measured changes and any outstanding role request.
        """
        directory = directory.resolve(strict=True)
        if (reply is None) != (step_id is None) or (reply is not None and not execute):
            raise ValueError("Respond with --execute, --step-id and --reply together")
        with file_lock(directory / "project.lock", timeout=0):
            plan = json.loads((directory / "project.json").read_bytes())
            config = directory / "scenario" / _CONFIG
            contract = json.loads((directory / "contract.json").read_bytes())
            calibration = json.loads((directory / "calibration.json").read_bytes())
            if (
                digest(config.read_text(encoding="utf-8")) != plan["config"]
                or digest(contract) != plan["contract"]
                or digest(calibration) != plan["calibration"]
            ):
                raise ValueError("Prepared project settings changed")
            with closing(Workspace.open(config)) as ws:
                if ws._epoch()["initial"] != plan["initial"] or ws._epoch()["id"] != plan["epoch"]:
                    raise ValueError("Prepared base changed")
                goal = contract["objective"]
                campaign = Campaign(ws, agent, reviewer)
                meta = Meta(ws)
                started = ws._is_managed()
                if started:
                    saved = json.loads((ws.state / "operator" / "campaign.json").read_bytes())
                    if saved != {
                        "epoch": plan["epoch"],
                        "goal": digest(goal),
                        "contract": digest(contract),
                    }:
                        raise ValueError("Campaign binding changed")
                state = meta.status() if started else {"phase": "prepared"}
                if reply is not None:
                    if not started or step_id != state["step_id"]:
                        raise ValueError("Stale project response")
                    if (ws.state / "operator" / "dispatch" / f"{step_id}.json").exists():
                        raise ValueError("Reconcile the previous dispatch with evokit resolve")
                    request = campaign.request(goal, state)
                    jsonschema.validate(reply, request["response_schema"])
                    if state["phase"] == "propose":
                        meta.submit(step_id, reply["candidates"])
                    else:
                        meta.review(step_id, reply["approvals"])
                if execute:
                    state = campaign.run(
                        goal,
                        contract=contract,
                        resume=started,
                        max_generations=plan["generations"],
                        min_proposals=1,
                    )
                change = ws.diff(plan["initial"], ws.current())
                result = {
                    **state,
                    "state": str(directory),
                    "config": str(config),
                    "goal": goal,
                    "calibration": calibration,
                    "metrics": {**ws.metrics(), "comparisons": meta.comparisons()},
                    "current": ws.current(),
                    "changed": change["changed"],
                    "patch": change["diff"],
                }
                if state["phase"] in {"propose", "review"}:
                    result["request"] = campaign.request(goal, state)
                if change["changed"]:
                    destination = directory / ("accepted-" + ws.current())
                    if execute and not destination.exists():
                        with tempfile.TemporaryDirectory(dir=directory) as staging:
                            files = Path(staging) / "files"
                            for name, text in ws.version_files(ws.current()).items():
                                path = files / public_path(name)
                                path.parent.mkdir(parents=True, exist_ok=True)
                                path.write_bytes(text.encode())
                            files.rename(destination)
                    if destination.exists():
                        result["artifacts"] = str(destination)
                return result
