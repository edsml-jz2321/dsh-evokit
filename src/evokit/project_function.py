"""Standalone JSON adapter for one trusted Python function in the version checkout."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any


def _invoke(selector: str, value: Any) -> Any:
    filename, _, name = selector.partition(":")
    root = Path.cwd().resolve()
    if (
        not re.fullmatch(r"\w[\w. -]*(?:/\w[\w. -]*)*\.py", filename)
        or not name.isidentifier()
        or name.startswith(("_", "test"))
        or name == "main"
    ):
        raise ValueError("Expected a public function in path/to/module.py:name")
    path = root / filename
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("Expected a Python file in the checkout")

    sys.dont_write_bytecode = True
    sys.path[:0] = [str(root / "src"), str(root)]
    # Use the exact source file even if an installed module has the same name.
    base = root / "src" if path.is_relative_to(root / "src") else root
    package = path.relative_to(base).parent.parts
    spec = importlib.util.spec_from_file_location(".".join((*package, "_evokit_target")), path)
    if spec is None or spec.loader is None:
        raise ValueError("Cannot import the selected Python file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    function = vars(module).get(name)
    if not inspect.isfunction(function) or function.__module__ != spec.name:
        raise ValueError("Expected a function defined in the selected module")
    required = [
        arg
        for arg in inspect.signature(function).parameters.values()
        if arg.default is inspect.Parameter.empty
        and arg.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    ]
    if len(required) != 1:
        raise ValueError("Expected one required parameter")
    arg = required[0]
    if arg.kind == inspect.Parameter.KEYWORD_ONLY:
        result = function(**{arg.name: value})
    else:
        result = function(value)
    return asyncio.run(result) if inspect.iscoroutine(result) else result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Expected one module.py:function argument")
    with redirect_stdout(sys.stderr):
        output = _invoke(sys.argv[1], json.load(sys.stdin.buffer))
    print(json.dumps(output, allow_nan=False))
