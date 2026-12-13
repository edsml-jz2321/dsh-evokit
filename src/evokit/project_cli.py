"""Trusted operator entry point for project discovery and managed evolution."""

from __future__ import annotations

import argparse
import json
import math
import secrets
import sys
from pathlib import Path

from .agents import _decode
from .case_design import design_cases
from .jobs_cli import _agent, _roles
from .project import Project


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evokit evolve",
        allow_abbrev=False,
        description="Preview a goal in the current project. --execute runs trusted project "
        "code in a copy with host permissions. Configured agents may incur charges.",
    )
    parser.add_argument("goal", nargs="?", help="Public improvement objective")
    parser.add_argument("--project", type=Path, help="Project root (default current directory)")
    parser.add_argument("--state", type=Path, help="New private experiment directory")
    parser.add_argument("--resume", type=Path, help="Read an existing trusted experiment")
    parser.add_argument("--execute", action="store_true", help="Allow execution and agent calls")
    parser.add_argument("--step-id", help="Active proposal or operator review step")
    parser.add_argument("--reply", type=Path, help="UTF-8 JSON response file for the current step")
    parser.add_argument("--editable", action="append", help="Restrict suggested editable files")
    parser.add_argument("--metric", help="pytest, exact or hit@k (default discover)")
    parser.add_argument("--dataset", type=Path, help="Labelled JSON array or JSONL file")
    parser.add_argument("--design", action="store_true", help="Design fresh cases from the goal")
    parser.add_argument(
        "--case-review", type=Path, help="Independent answers for a staged case draft"
    )
    parser.add_argument("--predict", type=json.loads, help="JSON argv, reads input and prints JSON")
    parser.add_argument("--function", help="Single-input Python function, e.g. src/model.py:rank")
    parser.add_argument("--python", help="Python interpreter for the project")
    parser.add_argument("--max-generations", type=int, help="Maximum generations (default 3)")
    parser.add_argument("--budget", type=int, help="Project run cap including calibration")
    parser.add_argument("--latency-ratio", type=float, help="Maximum latency ratio (default 1.2)")
    _roles(parser, project=True)
    return parser


def run_cli(arguments: list[str]) -> dict:
    """Preview, start or resume a goal without hand-authoring a scenario.

    Args:
        arguments (list[str]): Command name and subsequent arguments.

    Returns:
        dict: Operator-facing next action or measured outcome.
    """
    if arguments[0] == "demo":
        from .project_demo import demo

        argparse.ArgumentParser(prog="evokit demo", allow_abbrev=False).parse_args(arguments[1:])
        return demo()
    opts = _parser().parse_args(arguments[1:])
    if opts.case_review and (not opts.execute or not opts.state or opts.reviewer):
        raise ValueError("--case-review requires --state and --execute without --reviewer")
    agent = reviewer = None
    if opts.execute:
        if opts.agent == opts.reviewer and all(
            getattr(opts, key) == getattr(opts, "review_" + key)
            for key in ("model", "endpoint", "command")
        ):
            raise ValueError(
                "Choose distinct agent and reviewer configurations or use operator review"
            )
        agent = _agent(opts)
        reviewer = _agent(opts, reviewer=True)
    if opts.resume is not None:
        if opts.design or any(
            getattr(opts, key) is not None
            for key in (
                "goal",
                "project",
                "state",
                "editable",
                "metric",
                "dataset",
                "predict",
                "python",
                "function",
                "max_generations",
                "budget",
                "latency_ratio",
            )
        ):
            raise ValueError("Resume uses the frozen project. Omit new inputs and limits.")
        return Project.resume(
            opts.resume,
            agent=agent,
            reviewer=reviewer,
            execute=opts.execute,
            step_id=opts.step_id,
            reply=_decode(opts.reply.read_bytes()) if opts.reply else None,
        )
    if opts.step_id is not None or opts.reply is not None or not opts.goal:
        raise ValueError("Give a goal for a new project, or --resume DIR to reply")
    root = opts.project or Path.cwd()
    scope = {
        "editable": opts.editable,
        "predict": opts.predict,
        "python": opts.python,
        "function": opts.function,
    }
    plan = Project.inspect(
        root, opts.goal, dataset=opts.dataset, metric=opts.metric, generate=opts.design, **scope
    )
    preview = plan.preview()
    generations = 3 if opts.max_generations is None else opts.max_generations
    latency = 1.2 if opts.latency_ratio is None else opts.latency_ratio
    if (
        generations < 1
        or not math.isfinite(latency)
        or latency <= 0
        or (opts.budget is not None and opts.budget < 1)
    ):
        raise ValueError("Generation, budget and latency limits must be positive")
    preview.update(max_generations=generations, latency_ratio=latency, budget=opts.budget)
    if not plan.missing:
        minimum = preview["calibration_runs"] + preview["runs_per_generation"]
        if opts.budget is None:
            preview["budget"] = (
                preview["calibration_runs"] + generations * preview["runs_per_generation"]
            )
        elif opts.budget < minimum:
            raise ValueError(f"Reserve at least {minimum} project runs")
    if not opts.execute:
        return preview
    if plan.missing and "request" not in preview:
        return preview
    if not plan.tasks and opts.budget is not None and opts.budget < 11:
        raise ValueError("Reserve at least 11 runs for the smallest three-case campaign")
    state = opts.state or Path.home() / ".evokit" / "projects" / secrets.token_hex(12)
    if state.exists() or state.is_symlink():
        raise ValueError("Experiment directory exists. Use --resume with that path.")
    design = None
    if opts.case_review and plan.tasks:
        raise ValueError("Case review requires a pending design, not an existing dataset")
    print(f"EvoKit project state: {state.absolute()}", file=sys.stderr, flush=True)
    if not plan.tasks:
        design_dir = state.with_name("." + state.name + "-design")
        if opts.case_review and not (design_dir / "design.json").is_file():
            raise ValueError("No previous case design for this --state")
        design = design_cases(
            design_dir,
            opts.goal,
            plan.metric,
            agent,
            reviewer,
            review_receipt=_decode(opts.case_review.read_bytes()) if opts.case_review else None,
        )
        if design["status"] != "agreed":
            return {
                "phase": design["status"],
                "design": design,
                "state": str(state),
                "next": "Review the proposed cases. Keep the same --state for independent review "
                "or supply a human-verified --dataset. No campaign has started.",
            }
        plan = Project.inspect(
            root, opts.goal, dataset=Path(design["path"]), metric=plan.metric, **scope
        )
        plan.design = {key: design[key] for key in ("status", "count", "agreed")}
    result = plan.run(
        state,
        agent=agent,
        reviewer=reviewer,
        max_generations=generations,
        latency_ratio=latency,
        budget=opts.budget,
    )
    if design:
        result["design"] = design
    return result
