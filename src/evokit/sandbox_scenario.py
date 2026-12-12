"""Opt-in YAML command scorer with a single-task JSON stream protocol."""

from __future__ import annotations

import json
from dataclasses import asdict
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from .config import validate_config
from .isolation import run_process
from .scenario import CommandScenario, Result, Task
from .storage import canonical, public_path


class SandboxScenario(CommandScenario):
    """Run a fixed scorer with only the current task and selected version files.

    Args:
        path (Path): Scenario YAML file.
        config (dict[str, Any]): Command settings including sandbox and sandbox_files.

    Raises:
        ValueError: Invalid sandbox settings or unsafe file selection.
    """

    def __init__(self, path: Path, config: dict[str, Any]) -> None:
        path = path.resolve()
        validate_config(config, allow_sandbox=True)
        if "sandbox" not in config:
            raise ValueError("An isolated scenario requires a sandbox")
        common = {k: v for k, v in config.items() if k not in {"sandbox", "sandbox_files"}}
        super().__init__(path.parent, common)
        # CommandScenario shares this mapping with execution_config for epoch anchoring.
        self.config.update(sandbox=config["sandbox"], sandbox_files=list(config["sandbox_files"]))
        protected = {path.name}
        for key in ("tasks", "playbook"):
            if isinstance(config.get(key), str):
                source = (self.root / config[key]).resolve()
                if source.is_relative_to(self.root):
                    protected.add(source.relative_to(self.root).as_posix())
        if any(self._editable(name) for name in protected):
            raise ValueError("Scenario, task and playbook files cannot be editable")
        self._protected = {name.casefold() for name in protected}
        for name in self.config["sandbox_files"]:
            public_path(name)
            if (
                name.casefold() in self._protected
                or self._editable(name)
                or any(c in name for c in "*?[]")
                or not (self.root / name).is_file()
            ):
                raise ValueError("sandbox_files requires exact paths to fixed runner files")

    def _editable(self, name: str) -> bool:
        return any(fnmatchcase(name, pattern) for pattern in self.editable)

    def _files(self, version_dir: Path) -> dict[str, str]:
        version_dir = version_dir.resolve()
        support = set(self.config["sandbox_files"])
        files = {}
        for path in version_dir.rglob("*"):
            name = path.relative_to(version_dir).as_posix()
            if name not in support and not self._editable(name):
                continue
            if not path.is_file():
                continue
            public_path(name)
            if name.casefold() in self._protected or path.resolve() != path.absolute():
                raise ValueError("Refusing to project a protected or linked file")
            content = path.read_bytes()
            if b"\0" in content:
                raise ValueError("Expected UTF-8 text in sandbox files")
            files[name] = content.decode("utf-8")
        if support - files.keys():
            raise ValueError("Missing sandbox_files entry in version checkout")
        return files

    def run_and_score(self, version_dir: Path, task: Task) -> Result:
        """Send one task on stdin and validate the returned score before persistence.

        Args:
            version_dir (Path): Frozen checkout containing the candidate edits.
            task (Task): The only task visible to this command.

        Returns:
            Result: Parsed score and optional JSON output.

        Raises:
            ValueError: Invalid input files, missing runtime or malformed result.
            RuntimeError: The isolated command failed or exceeded an output limit.
            TimeoutError: The command exceeded its wall-clock limit.
        """
        stdout = run_process(
            self.config["command"],
            stdin=canonical(asdict(task)).decode("utf-8"),
            files=self._files(version_dir),
            timeout=self.config.get("timeout_seconds", 60),
            sandbox=self.config["sandbox"],
        )
        try:
            result = Result(**json.loads(stdout))
            result.validate()
        except (AttributeError, TypeError, ValueError, OverflowError):
            raise ValueError("Expected one valid Result JSON object on stdout") from None
        if result.trace_path is not None:
            raise ValueError("Sandbox results cannot specify trace_path")
        return result
