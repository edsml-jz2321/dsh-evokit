"""Managed self-evolution workflow. The host owns evidence, spending and publication."""

from __future__ import annotations

import json
import math
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema

from .coordinator import NONEMPTY
from .harness import Harness, Step
from .storage import digest, file_lock
from .workspace import Workspace

if TYPE_CHECKING:
    from .agents import Agent
    from .auto import MetaRun
    from .library import StrategyLibrary

PROPOSAL = {
    **json.loads(Path(__file__).with_name("proposal.schema.json").read_text()),
    "description": "Proposal object with exactly five fields: targets, mechanism, "
    "predicted_effect, falsification and prior {attempt, difference}.",
}
STEP_ID = {
    **NONEMPTY,
    "description": "Opaque step_id from the current meta_status. Stale steps are refused.",
}
CANDIDATES = {
    "type": "array",
    "description": "One generation of distinct proposals and their patches against the same base.",
    "minItems": 1,
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["patch", "proposal"],
        "properties": {
            "patch": {
                **NONEMPTY,
                "description": "Unified Git diff against the current base, editable files only.",
            },
            "proposal": PROPOSAL,
        },
    },
}
APPROVALS = {
    "type": "array",
    "description": "Approve only reviewed generic changes. Supply [] to reject the whole batch.",
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["proposal_id", "rationale"],
        "properties": {
            "proposal_id": {**NONEMPTY, "description": "An id from this step's proposals."},
            "rationale": {**NONEMPTY, "description": "Why this change generalizes and is safe."},
        },
    },
}

# Only this projection crosses the improver boundary, including at intermediate steps.
_PUBLIC = (
    "base",
    "generation",
    "min_proposals",
    "diagnosis_run",
    "control_run",
    "noise_id",
    "proposals",
    "reason",
)

_FINISH = object()


def _public(step: Step) -> dict[str, Any]:
    fields = {key: step.data[key] for key in _PUBLIC if key in step.data}
    if step.waiting_for:
        fields["waiting_for"] = step.waiting_for
    return {"phase": step.phase, "step_id": step.step_id, **fields}


class _Blocked(Exception):
    """Stop automatic execution when accounting or recovery is ambiguous."""


class _BudgetExceeded(Exception):
    """The next arm cannot be funded in full."""


class Meta:
    """Run an end-to-end goal with for_goal, or a managed epoch over a Workspace.

    Args:
        workspace (Workspace): An initialized scenario and its persistent record store.
            Keep this object on the trusted host. Give remote workers a restricted
            transport or a projection of status, never the workspace itself.
    """

    def __init__(self, workspace: Workspace) -> None:
        self._ws = workspace
        self._driver = Harness(workspace.ledger, workspace.state, "meta", self._advance)

    @staticmethod
    def for_goal(
        directory: Path,
        agent: Agent | None = None,
        reviewer: Agent | None = None,
        *,
        sandbox: str | None = None,
        max_generations: int = 3,
        binding: str = "",
        library: StrategyLibrary | None = None,
        learn: bool = False,
    ) -> MetaRun:
        """Create a resumable META controller before any plan, checks or draft exists.

        Args:
            directory: Private job directory for one goal.
            agent: Client for planning, design, drafting and revisions.
            reviewer: Separate audit and review client when available.
            sandbox: Isolated runner for generated program checks.
            max_generations: Bound on compared generations for the goal.
            binding: Stable client identity for recovery.
            library: Optional task family for advice and delivery feedback.
            learn: Also request a separately validated family trial after delivery.

        Returns:
            MetaRun: Controller with run, resume, status, decide and resolve operations.
        """
        from .auto import MetaRun

        return MetaRun(
            directory,
            agent,
            reviewer,
            sandbox=sandbox,
            max_generations=max_generations,
            binding=binding,
            library=library,
            learn=learn,
        )

    def start(
        self,
        contract: dict[str, Any],
        *,
        max_generations: int = 1,
        min_proposals: int = 4,
        workers: int = 1,
        max_task_cost: float = 1.0,
    ) -> dict[str, Any]:
        """Claim a fresh epoch and run the incumbent up to the first request.

        Args:
            contract: Frozen objective, noise, confirmation, budget and stop rules.
            max_generations: Maximum number of portfolios to evaluate.
            min_proposals: Minimum distinct candidates per portfolio.
            workers: Parallel slots per arm, from 1 through 256.
            max_task_cost: Runner-guaranteed upper bound per task and repeat in
                the contract's cost unit, including smoke and private tasks.

        Returns:
            dict: Public checkpoint, normally awaiting proposals.

        Raises:
            ValueError: Invalid limits, insufficient splits or an existing run.
        """
        if any(type(v) is not int or v < 1 for v in (max_generations, min_proposals, workers)):
            raise ValueError("Generation, proposal and worker counts must be positive integers")
        if workers > 256:
            raise ValueError("workers must be in [1, 256]")
        if (
            type(max_task_cost) not in (float, int)
            or not math.isfinite(max_task_cost)
            or max_task_cost <= 0
        ):
            raise ValueError("max_task_cost must be finite and positive")
        ws = self._ws
        with file_lock(ws.state / "workspace.lock"):
            ws._check_anchors()
            ws._ensure_evolving()
            if any(
                e["kind"] in {"run", "work_started", "interleaved"} for e in ws.ledger.history()
            ) or any(ws.store.items("run", private=p) for p in (False, True)):
                raise ValueError("Managed META requires a fresh epoch before any work")
            if not all(ws._split_ids(s) for s in ("diagnosis", "selection", "confirmation")):
                raise ValueError(
                    "Managed META requires diagnosis, selection and confirmation tasks"
                )
            if isinstance(contract, dict) and type(contract.get("max_proposals")) is int:
                if contract["max_proposals"] < min_proposals:
                    raise ValueError("Proposal maximum is below the requested minimum")
            frozen = ws._record_contract(contract)
            settings = {
                "revision": 1,
                "contract_hash": digest(frozen),
                "workers": workers,
                "max_generations": max_generations,
                "min_proposals": min_proposals,
                "max_task_cost": max_task_cost,
            }
            self._driver.start(self._generation(settings, 1, 0, Decimal(0)))
        return self.resume()

    def status(self) -> dict[str, Any]:
        """Read the public checkpoint without advancing the workflow."""
        return _public(self._driver.status())

    def comparisons(self) -> list[dict[str, Any]]:
        """Summarize measured proposals for the next generation without private scores.

        Returns:
            list[dict[str, Any]]: Generation, prediction, public selection counts,
            measured net, noise threshold and whether the version became the base.
        """
        events = self._ws.ledger.history()
        adopted = {e["data"]["proposal_id"] for e in events if e["kind"] == "adoption"}
        proposals = {}
        results = {}
        for event in events:
            data = event["data"]
            if event["kind"] == "meta_step" and data["phase"] == "review":
                batch = data["data"]
                for proposal in batch["proposals"]:
                    proposals[proposal["id"]] = (batch["generation"], proposal["predicted_effect"])
            if event["kind"] != "verdict" or data["proposal_id"] not in proposals:
                continue
            comparison = data.get("comparison")
            if comparison is None:
                continue
            generation, prediction = proposals[data["proposal_id"]]
            # Adoption rechecks the same measurements and writes another verdict.
            # Count the run pair once while preserving distinct experiments.
            key = (data["proposal_id"], data["parent_run"], data["child_run"])
            results[key] = {
                "generation": generation,
                "predicted_effect": prediction,
                "fixes": len(comparison["fixes"]),
                "breaks": len(comparison["breaks"]),
                "net": comparison["net"],
                "threshold": data["threshold"],
                "adopted": data["proposal_id"] in adopted,
            }
        return list(results.values())

    def resume(self) -> dict[str, Any]:
        """Continue as operator, returning the retained measurement after finalization."""
        with self._ws._managed_control():
            step = self._driver.resume()
        result = _public(step)
        if step.phase == "finalized":
            result["measurement"] = self._receipt("final_measurement")["aggregate"]
        return result

    def submit(self, step_id: str, candidates: list[dict]) -> dict[str, Any]:
        """Stage a full portfolio, without launching any candidate runs.

        Args:
            step_id: Current propose checkpoint.
            candidates: Unified patches and their five-field proposals.

        Returns:
            dict: Review checkpoint with immutable version and proposal identities.
        """
        with self._ws._managed_control():
            return _public(self._driver.submit(step_id, "improver", candidates))

    def review(self, step_id: str, approvals: list[dict]) -> dict[str, Any]:
        """Attest to the approved mechanisms and drive the reviewed generation.

        Args:
            step_id: Current review checkpoint.
            approvals: Proposal ids and generic-change rationales. Empty rejects all.

        Returns:
            dict: Next proposal request or stopped state.
        """
        with self._ws._managed_control():
            self._driver.submit(step_id, "operator", approvals)
        return self.resume()

    def finish(self, step_id: str) -> dict[str, Any]:
        """Close a proposal request without adopting or evaluating any new version.

        Only a trusted host can supply this signal. Final measurement, if configured,
        remains a separate operator decision.
        """
        with self._ws._managed_control():
            return _public(self._driver.submit(step_id, "improver", _FINISH))

    def final(self, step_id: str) -> dict[str, Any]:
        """Authorize the one-shot final measurement on the frozen current version.

        Args:
            step_id: Stopped checkpoint with a separate final split.

        Returns:
            dict: Operator checkpoint including a successful final aggregate.
        """
        with self._ws._managed_control():
            self._driver.submit(step_id, "final", True)
        return self.resume()

    def _generation(self, settings: dict, number: int, stagnant: int, spent: Decimal) -> Step:
        return Step(
            "base_smoke",
            {
                "settings": settings,
                "generation": number,
                "base": self._ws.current(),
                "min_proposals": settings["min_proposals"],
                "stagnant": stagnant,
                "start_cost": str(spent),
            },
        )

    def _receipt(self, kind: str, **keys: str) -> dict | None:
        for event in reversed(self._ws.ledger.history()):
            data = event["data"]
            if event["kind"] == kind and all(data.get(k) == v for k, v in keys.items()):
                return data
        return None

    def _advance(self, step: Step, reply: Any) -> Step:
        state = step.data
        contract = self._ws.contract_read()
        settings = state["settings"]
        if settings["revision"] != 1 or digest(contract) != settings["contract_hash"]:
            raise ValueError("Unsupported META revision or changed contract")
        self._ws._check_anchors()
        if step.phase != "confirm" and self._ws.current() != state["base"]:
            raise ValueError("Managed base changed outside its confirmation step")
        try:
            return self._transition(step, reply, contract)
        except _BudgetExceeded:
            return self._stop(state, "budget", allow_final=step.phase != "finalizing")
        except _Blocked as exc:
            return Step("blocked", {**state, "reason": str(exc)}, terminal=True)

    def _transition(self, step: Step, reply: Any, contract: dict) -> Step:
        state = step.data
        ws = self._ws
        phase = step.phase
        if phase == "base_smoke":
            self._run(step, contract, state["base"], "diagnosis", smoke=True)
            return Step("diagnosis", state)
        if phase == "diagnosis":
            run_id = self._run(step, contract, state["base"], "diagnosis")
            return Step("control", {**state, "diagnosis_run": run_id})
        if phase == "control":
            run_id = self._run(step, contract, state["base"], "selection")
            noise = self._receipt("noise", run_id=run_id) or ws.noise(run_id)
            state.update(control_run=run_id, noise_id=noise["noise_id"])
            self._budget(state, contract, self._candidate_slots(contract))
            return Step("propose", state, waiting_for="improver")
        if phase == "propose":
            if reply is _FINISH:
                return self._stop(state, "host_finished")
            if "max_proposals" in contract and len(reply) > contract["max_proposals"]:
                raise ValueError("Too many proposals for the frozen maximum")
            state["proposals"] = self._portfolio(state, reply)
            return Step("review", state, waiting_for="operator")
        if phase == "review":
            jsonschema.validate(reply, APPROVALS)
            approved = {a["proposal_id"]: a["rationale"] for a in reply}
            known = {p["id"] for p in state["proposals"]}
            if len(approved) != len(reply) or not approved.keys() <= known:
                raise ValueError("Review requires unique proposal ids from this batch")
            try:
                self._budget(state, contract, len(approved) * self._candidate_slots(contract))
            except _BudgetExceeded as exc:
                raise ValueError("Review exceeds budget. Approve fewer candidates.") from exc
            state.update(
                pending=[
                    {"id": p["id"], "version": p["version"], "rationale": approved[p["id"]]}
                    for p in state["proposals"]
                    if p["id"] in approved
                ],
                passed=[],
            )
            return Step("smoke" if approved else "check_stop", state)
        if phase == "smoke":
            candidate = state["pending"][0]
            self._run(step, contract, candidate["version"], "selection", smoke=True)
            return Step("evaluate", state)
        if phase == "evaluate":
            candidate = state["pending"].pop(0)
            child = self._run(step, contract, candidate["version"], "selection")
            verdict = self._receipt("verdict", child_run=child) or ws.gate(
                candidate["id"],
                state["control_run"],
                child,
                state["noise_id"],
                "mean",
                rationale=candidate["rationale"],
                generic=True,
            )
            if verdict["verdict"] != "reject":
                state["passed"].append(
                    {**candidate, "verdict_id": verdict["id"], "net": verdict["comparison"]["net"]}
                )
            return Step("smoke" if state["pending"] else "select", state)
        if phase == "select":
            if not state["passed"]:
                return Step("check_stop", state)
            # Same control, repeat count and threshold. Stable ties follow portfolio order.
            best, *others = sorted(state["passed"], key=lambda item: -item["net"])
            for item in others:
                if not self._receipt("runner_up", proposal_id=item["id"]):
                    ws.adopt(item["verdict_id"], item["rationale"], queue=True)
            return Step("confirm", {**state, "winner": best})
        if phase == "confirm":
            best = state["winner"]
            self._reserve_private(state, contract, ws._confirmation_split(), best["version"])
            outcome = ws._confirm_candidate(
                verdict_id=best["verdict_id"],
                decision_id=step.step_id,
                workers=state["settings"]["workers"],
                rationale=best["rationale"],
                check_budget=lambda: self._budget(state, contract),
            )
            confirmed = outcome["verdict"] == "confirmed"
            return Step("check_stop", {**state, "base": ws.current(), "confirmed": confirmed})
        if phase == "check_stop":
            return self._check_stop(state, contract)
        if phase == "stopped":
            return Step("finalizing", state)
        if phase == "finalizing":
            if not self._receipt("final_measurement"):
                if self._receipt("final_open"):
                    raise _Blocked("final_already_open")
                self._reserve_private(state, contract, "final", ws._epoch()["initial"])
                ws._final_measure(
                    state["settings"]["workers"], check_budget=lambda: self._budget(state, contract)
                )
            self._budget(state, contract)
            return Step("finalized", state, terminal=True)
        raise ValueError(f"Unknown META phase {phase}")

    def _portfolio(self, state: dict, candidates: list[dict]) -> list[dict]:
        jsonschema.validate(candidates, CANDIDATES)
        if len(candidates) < state["min_proposals"]:
            raise ValueError("Too few proposals for the frozen minimum")
        mechanisms = {" ".join(c["proposal"]["mechanism"].casefold().split()) for c in candidates}
        if len(mechanisms) != len(candidates):
            raise ValueError("Each proposal needs a distinct mechanism")
        ws = self._ws
        staged = {}
        for candidate in candidates:
            version = ws.create_version(patch=candidate["patch"], parent=state["base"])["version"]
            if version in staged:
                raise ValueError("Each proposal needs a distinct snapshot")
            ws._validate_proposal(version, candidate["proposal"])
            staged[version] = candidate["proposal"]

        # Validate the entire batch first. Reuse proposals committed just before a crash.
        retained = {}
        for event in reversed(ws.ledger.history()):
            if event["kind"].startswith("meta_"):
                break
            if event["kind"] == "proposal":
                item = event["data"]
                proposal = staged.get(item["version"])
                if proposal and all(item[k] == v for k, v in proposal.items()):
                    retained[item["version"]] = item
        return [
            retained.get(version) or ws.propose(version, proposal)
            for version, proposal in staged.items()
        ]

    def _budget(self, state: dict, contract: dict, slots: int = 0) -> Decimal:
        """Reconcile persisted rows before authorizing any new execution."""
        ws = self._ws
        budget = contract["budget"]
        maximum = state["settings"]["max_task_cost"]
        spent = Decimal(0)
        for private in (False, True):
            for run_id, spec in ws.store.items("run", private=private):
                rows = ws.store.results(run_id, private=private)
                status = ws.store.get("status", run_id, private=private)
                if not rows and status is None:
                    continue  # Prepared but execution has never started.
                if len(rows) != len(spec["task_ids"]) * spec["repeats"]:
                    raise _Blocked("unreconciled_run")
                if any(row["error"] for row in rows):
                    raise _Blocked("invalid_arm")
                if not status or status["state"] != "completed":
                    # A worker may have committed its last slot just before interruption.
                    # Validate all slot identities and anchors before sealing the run.
                    if private:
                        ws._private_complete(run_id)
                    else:
                        ws._complete(run_id)
                    ws.store.put("status", run_id, {"state": "completed"}, private=private)
                for row in rows:
                    cost = row["cost"].get(budget["unit"])
                    if type(cost) not in (float, int) or not 0 <= cost <= maximum:
                        raise _Blocked("unknown_or_excess_task_cost")
                    spent += Decimal(str(cost))
        projected = spent + slots * Decimal(str(maximum))
        generation = projected - Decimal(state["start_cost"])
        if projected > Decimal(str(budget["total"])) or generation > Decimal(
            str(budget["per_generation"])
        ):
            raise _BudgetExceeded
        return spent

    @staticmethod
    def _candidate_slots(contract: dict) -> int:
        n = contract["splits"]["selection"]
        return min(n, 2) + n * int(contract["noise_plan"]["repeats"])

    def _reserve_private(self, state: dict, contract: dict, split: str, other: str) -> None:
        versions = {state["base"], other}
        for run_id, spec in self._ws.store.items("run", private=True):
            if spec["split"] == split and spec["version"] in versions:
                try:
                    self._ws._private_complete(run_id)
                except ValueError:
                    continue
                versions.remove(spec["version"])
        self._budget(state, contract, len(versions) * len(self._ws._split_ids(split)))

    def _run(
        self, step: Step, contract: dict, version: str, split: str, *, smoke: bool = False
    ) -> str:
        ws = self._ws
        state = step.data
        run_id = "m_" + step.step_id[:24]
        repeats = 1 if smoke or split == "diagnosis" else int(contract["noise_plan"]["repeats"])
        size = contract["splits"][split]
        slots = (min(2, size) if smoke else size) * repeats
        if smoke and split == "selection":
            slots = self._candidate_slots(contract)
        retained = len(ws._rows(run_id)) if ws.store.get("run", run_id) else 0
        self._budget(state, contract, slots - retained)
        if not retained:
            ws.launch(
                version,
                split=split,
                repeats=repeats,
                workers=state["settings"]["workers"],
                smoke=smoke,
                run_id=run_id,
                wait=True,
            )
        self._budget(state, contract)
        try:
            ws._complete(run_id)
        except ValueError as exc:
            raise _Blocked("invalid_arm") from exc
        return run_id

    def _check_stop(self, state: dict, contract: dict) -> Step:
        settings = state["settings"]
        spent = self._budget(state, contract)
        stagnant = 0 if state.get("confirmed") else state["stagnant"] + 1
        if state["generation"] >= settings["max_generations"]:
            return self._stop(state, "max_generations")
        if stagnant >= contract["stagnation_window"]:
            return self._stop(state, "stagnation")
        openings = sum(e["kind"] == "confirmation_started" for e in self._ws.ledger.history())
        if openings >= contract["confirmation_wear_budget"]:
            return self._stop(state, "confirmation_wear")
        return self._generation(settings, state["generation"] + 1, stagnant, spent)

    def _stop(self, state: dict, reason: str, *, allow_final: bool = True) -> Step:
        final = allow_final and bool(self._ws._split_ids("final"))
        return Step(
            "stopped",
            {**state, "reason": reason},
            waiting_for="final" if final else "",
            terminal=not final,
        )
