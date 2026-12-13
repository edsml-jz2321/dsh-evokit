"""Trusted host entry points for general jobs and scored campaigns."""

from __future__ import annotations

import argparse
import json
import secrets
from contextlib import closing
from pathlib import Path
from typing import Any

from .agents import Agent, _decode, _object, make_agent
from .auto import MetaRun
from .campaign import Campaign
from .controlled import ControlledAgent
from .library import StrategyLibrary
from .meta import Meta
from .storage import digest, public_path
from .task_run import TaskRun
from .training import StrategyTrainer
from .workspace import Workspace

_DEFAULT_STATE = Path(".evokit/task")
_JOBS = Path(".evokit/jobs")
_LIBRARY = Path(".evokit/experience")
_ADAPTERS = ("codex", "claude", "openai", "command")


def _agent(options: argparse.Namespace, reviewer: bool = False) -> Agent | None:
    name = options.reviewer if reviewer else options.agent
    prefix = "review_" if reviewer else ""
    fields = {k: getattr(options, prefix + k) for k in ("command", "sandbox", "model", "endpoint")}
    if name in (None, "mcp"):
        if any(value is not None for value in fields.values()):
            raise ValueError("Adapter settings require a local agent or reviewer")
        return None
    return make_agent(name, **fields, timeout=options.timeout)


def _inputs(names: list[str]) -> dict[str, str]:
    result = {}
    if len(names) > 64:
        raise ValueError("Choose at most 64 inputs")
    for name in names:
        path = Path(public_path(name))
        if any(
            p.is_symlink() or getattr(p, "is_junction", lambda: False)()
            for p in (path, *path.parents)
        ):
            raise ValueError("Input must not follow links")
        if name in result or not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise ValueError("Expected unique regular input files of at most 1 MiB")
        result[name] = path.read_bytes().decode("utf-8")
    return result


def _library(options: argparse.Namespace) -> StrategyLibrary | None:
    if options.family is None:
        if options.library is not None:
            raise ValueError("--library requires --family")
        return None
    return StrategyLibrary(options.library or _LIBRARY, options.family)


def _run(options: argparse.Namespace) -> dict:
    if options.config and (options.family is not None or options.library is not None):
        raise ValueError("Scored campaigns with --config cannot use --family or --library")
    library = _library(options)
    agent = _agent(options)
    reviewer = _agent(options, reviewer=True)
    if options.config:
        if any(
            (
                options.state,
                options.input,
                options.require,
                options.check is not None,
                options.check_sandbox,
            )
        ):
            raise ValueError("A scored campaign takes its data and checks from the scenario")
        if options.resume and any(getattr(options, k) is not None for k in _LIMITS):
            raise ValueError("Omit generation, worker and cost limits on resume")
        if options.max_attempts is not None:
            raise ValueError("Use --max-generations for scored campaigns")
        contract = None
        if options.contract:
            contract = json.loads(options.contract.read_text(encoding="utf-8-sig"))
        with closing(Workspace.open(options.config)) as workspace:
            campaign = Campaign(workspace, agent, reviewer)
            return campaign.run(
                options.goal,
                contract=contract,
                resume=options.resume,
                **{k: v for k, v in vars(options).items() if k in _LIMITS and v is not None},
            )

    if options.contract or any(getattr(options, k) is not None for k in _LIMITS):
        raise ValueError("A contract and scenario parameters require --config")
    if agent is None:
        raise ValueError("MCP handoff requires a scored campaign with --config")
    run = TaskRun(options.state or _DEFAULT_STATE, agent, reviewer, library=library)
    if options.resume:
        saved = run.status()
        if saved["goal"] != options.goal:
            raise ValueError("Goal differs from the recorded task")
        if options.max_attempts is not None and options.max_attempts != saved["max_attempts"]:
            raise ValueError("Resume cannot change the attempt limit")
        if reviewer is not None and not saved["reviewer"]:
            raise ValueError("Resume cannot add automated review to an existing task")
        if (
            saved["reviewer"]
            and reviewer is None
            and saved["phase"] not in {"accepted", "rejected"}
        ):
            raise ValueError("Resume requires the configured reviewer")
        if options.input or options.require or options.check is not None or options.check_sandbox:
            raise ValueError("Resume uses saved inputs, outputs and checks. Omit these options.")
        return run.resume()
    return run.run(
        options.goal,
        inputs=_inputs(options.input),
        required=options.require,
        check=options.check,
        sandbox=options.check_sandbox,
        timeout=options.timeout,
        max_attempts=3 if options.max_attempts is None else options.max_attempts,
    )


_LIMITS = ("max_generations", "min_proposals", "workers", "max_task_cost")


def _resolve(options: argparse.Namespace) -> dict:
    reply = _decode(options.reply.read_bytes())
    state = options.state or _DEFAULT_STATE
    automatic = not options.config and (state / "auto.jsonl").is_file()
    if options.call_id and not automatic:
        raise ValueError("--call-id requires a controlled automatic job")
    if options.config:
        with closing(Workspace.open(options.config)) as ws:
            Campaign(ws).resolve(options.step_id, reply)
    elif automatic:
        Meta.for_goal(state).resolve(options.step_id, reply, call_id=options.call_id)
    else:
        TaskRun(state).resolve(options.step_id, reply)
    return {"step_id": options.step_id, "resolved": True}


def _clients(parser: argparse.ArgumentParser, *, automatic: bool, training: bool = False) -> None:
    parser.add_argument(
        "--family", metavar="NAME", help="Use and record experience in this task family"
    )
    parser.add_argument(
        "--library", type=Path, help="Private family storage root (default .evokit/experience)"
    )
    _roles(parser, automatic=automatic)
    if automatic:
        parser.add_argument("--tools", type=Path, help="Fixed JSON policy for mediated tool calls")
        parser.add_argument(
            "--strict", action="store_true", help="Require isolated command agents for every role"
        )
        if not training:
            parser.add_argument(
                "--max-generations", type=int, help="Generation cap for new jobs (default 3)"
            )
            parser.add_argument(
                "--program-sandbox",
                help="Opt in to running generated JSON programs in bwrap or docker:<image>",
            )
            parser.add_argument(
                "--learn",
                action="store_true",
                help="Try one strategy trial after completion. Requires --family and --reviewer",
            )


def _roles(
    parser: argparse.ArgumentParser, *, automatic: bool = False, project: bool = False
) -> None:
    parser.add_argument(
        "--timeout", type=float, default=180, help="Seconds per external invocation"
    )
    if automatic:
        parser.add_argument(
            "--agent", choices=_ADAPTERS, default="codex", help="Worker (default codex)"
        )
    else:
        parser.add_argument(
            "--agent",
            choices=(*_ADAPTERS, "mcp"),
            required=not project,
            default="mcp" if project else None,
        )
    parser.add_argument("--reviewer", choices=_ADAPTERS, help="Separate trusted review client")
    for prefix in ("", "review-"):
        parser.add_argument(f"--{prefix}model")
        parser.add_argument(f"--{prefix}endpoint", help="Full Chat Completions URL")
        parser.add_argument(f"--{prefix}command", type=json.loads, help="JSON argument array")
        parser.add_argument(f"--{prefix}sandbox", help="bwrap, docker:<image> or explicit trusted")


def _cases(path: Path) -> list[dict]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("--cases requires a regular JSON file")
    cases = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_object)
    if not isinstance(cases, list) or any(
        not isinstance(case, dict) or set(case) != {"goal", "inputs", "plan", "suite"}
        for case in cases
    ):
        raise ValueError("--cases expects a JSON list of objects with goal, inputs, plan and suite")
    return cases


def _automatic(options: argparse.Namespace) -> dict | None:
    training = options.command_name == "learn"
    if (training or options.learn) and (options.family is None or not options.reviewer):
        raise ValueError("Strategy learning requires --family and a separate --reviewer")
    library = _library(options)
    if options.strict:
        roles = [(options.agent, options.sandbox)]
        if options.reviewer:
            roles.append((options.reviewer, options.review_sandbox))
        if any(name != "command" or not mode or mode == "trusted" for name, mode in roles):
            raise ValueError("Strict mode requires isolated command workers and reviewers")
    worker = _agent(options)
    reviewer = _agent(options, reviewer=True)
    binding = digest(
        {
            key: vars(options)[key]
            for key in (
                "agent",
                "model",
                "endpoint",
                "command",
                "sandbox",
                "reviewer",
                "review_model",
                "review_endpoint",
                "review_command",
                "review_sandbox",
                "strict",
                "timeout",
            )
        }
    )
    policy = None
    if options.tools is not None:
        if (
            options.tools.is_symlink()
            or not options.tools.is_file()
            or options.tools.stat().st_size > 1024 * 1024
        ):
            raise ValueError("Expected a regular policy file no larger than 1 MiB")
        policy = _decode(options.tools.read_bytes())

    def mediated_worker(directory: Path) -> Agent:
        return worker if policy is None else ControlledAgent(worker, directory / "actions", policy)

    if training:
        cases = _cases(options.cases) if options.cases is not None else None
        agent = mediated_worker(library.directory)
        trainer = StrategyTrainer(
            library, agent, agent, reviewer, worker_version=digest([binding, policy])
        )
        return trainer.train(cases=cases)

    limit = 3 if options.max_generations is None else options.max_generations
    if not 1 <= limit <= 20:
        raise ValueError("Choose 1 to 20 generations")

    def factory(directory: Path) -> MetaRun:
        return Meta.for_goal(
            directory,
            mediated_worker(directory),
            reviewer,
            sandbox=options.program_sandbox,
            max_generations=limit,
            binding=binding,
            library=library,
            learn=options.learn,
        )

    if options.command_name == "studio":
        from .studio import serve

        serve(options.root, factory, port=options.port)
        return None
    if options.resume:
        if (
            not options.state
            or options.input
            or options.require
            or options.max_generations is not None
        ):
            raise ValueError(
                "Resume needs --state and the original clients. Omit inputs and limits."
            )
        run = factory(options.state)
        if options.goal is not None and run.status()["goal"] != options.goal:
            raise ValueError("Goal differs from the recorded job")
        return run.resume()
    if not options.goal:
        raise ValueError("Supply a natural-language goal")
    if options.state is None:
        _JOBS.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = options.state or _JOBS / secrets.token_hex(16)
    inputs = _inputs(options.input)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        return factory(directory).run(options.goal, inputs=inputs, required=options.require)
    except Exception as exc:
        raise ValueError(f"{exc} (job directory: {directory.resolve()})") from exc


def run_cli(argv: list[str]) -> dict[str, Any] | None:
    """Run one trusted host command.

    Args:
        argv: Command and arguments after the executable.

    Returns:
        dict: Serializable checkpoint or resolution receipt.
    """
    parser = argparse.ArgumentParser(prog="evokit", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command_name", required=True)
    auto = commands.add_parser(
        "auto",
        allow_abbrev=False,
        description="Generate checks, draft and optimize a goal with META. Model calls may incur charges.",
    )
    auto.add_argument("goal", nargs="?")
    auto.add_argument(
        "--state", type=Path, help="Job directory (default a new job under .evokit/jobs)"
    )
    auto.add_argument("--resume", action="store_true")
    auto.add_argument("--input", action="append", default=[], help="Relative UTF-8 input path")
    auto.add_argument("--require", action="append", help="Required output path, repeatable")
    _clients(auto, automatic=True)
    studio = commands.add_parser(
        "studio", allow_abbrev=False, description="Local browser workbench for automatic jobs"
    )
    studio.add_argument("--root", type=Path, default=_JOBS)
    studio.add_argument("--port", type=int, default=0)
    _clients(studio, automatic=True)
    learn = commands.add_parser(
        "learn",
        allow_abbrev=False,
        description="Test one strategy for --family using a separate --reviewer. Calls may incur charges.",
    )
    learn.add_argument(
        "--cases", type=Path, help="JSON list of comparable cases instead of accepted job history"
    )
    _clients(learn, automatic=True, training=True)
    run = commands.add_parser("run", allow_abbrev=False)
    run.add_argument("goal")
    run.add_argument("--state", type=Path, help="Job directory, default .evokit/task")
    run.add_argument("--resume", action="store_true", help="Continue with the frozen plan")
    _clients(run, automatic=False)
    jobs = run.add_argument_group("Text deliverables")
    jobs.add_argument("--input", action="append", default=[], help="Relative UTF-8 input path")
    jobs.add_argument("--require", action="append", help="Exact required output path, repeatable")
    jobs.add_argument("--check", type=json.loads, help="Verifier argument array in JSON")
    jobs.add_argument("--check-sandbox", help="bwrap, docker:<image> or explicit trusted")
    jobs.add_argument("--max-attempts", type=int, help="Draft limit including first attempt (3)")
    campaign = run.add_argument_group("Scored campaigns")
    campaign.add_argument("--config", type=Path, help="Trusted scenario YAML")
    campaign.add_argument("--contract", type=Path, help="META contract JSON for new campaigns")
    for key in _LIMITS:
        campaign.add_argument(
            "--" + key.replace("_", "-"), type=float if key == "max_task_cost" else int
        )
    status = commands.add_parser("status", allow_abbrev=False)
    status.add_argument("--state", type=Path, default=_DEFAULT_STATE)
    decide = commands.add_parser("decide", allow_abbrev=False)
    decide.add_argument("--state", type=Path, default=_DEFAULT_STATE)
    decide.add_argument("--step-id", required=True)
    decision = decide.add_mutually_exclusive_group(required=True)
    decision.add_argument("--accept", action="store_true")
    decision.add_argument("--reject", metavar="FEEDBACK")
    recover = commands.add_parser("resolve", allow_abbrev=False)
    location = recover.add_mutually_exclusive_group()
    location.add_argument("--config", type=Path)
    location.add_argument("--state", type=Path)
    recover.add_argument("--step-id", required=True)
    recover.add_argument("--call-id", help="Inner agent-N or tool-N for a controlled job")
    recover.add_argument("--reply", type=Path, required=True, help="Reconciled JSON response")
    options = parser.parse_args(argv)
    if options.command_name in {"auto", "studio", "learn"}:
        return _automatic(options)
    if options.command_name == "run":
        return _run(options)
    if options.command_name == "resolve":
        return _resolve(options)
    task = (
        Meta.for_goal(options.state)
        if (options.state / "auto.jsonl").is_file()
        else TaskRun(options.state)
    )
    if options.command_name == "status":
        return task.status()
    return task.decide(
        options.step_id,
        passed=options.accept,
        feedback="Accepted by operator" if options.accept else options.reject,
    )
