"""Bounded, read-only discovery for staged project experiments."""

from __future__ import annotations

import ast
import os
import re
import stat
from collections import Counter, deque
from collections.abc import Iterator
from itertools import islice
from pathlib import Path

from .storage import IGNORED_DIRECTORIES, public_path
from .workspace import _PROJECTION_LIMIT

_LANGUAGES = {
    ".py": "Python",
    ".js": "JavaScript",
    ".cjs": "JavaScript",
    ".mjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".rs": "Rust",
    ".go": "Go",
    ".java": "Java",
    ".kt": "Kotlin",
    ".rb": "Ruby",
    ".cs": "C#",
    ".c": "C",
    ".cpp": "C++",
    ".php": "PHP",
    ".sh": "Shell",
    ".sql": "SQL",
}
_TEXT = {".txt", ".md", ".jinja", ".jinja2", ".j2", ".prompt"}
_SUPPORT = {".json", ".jsonl", ".toml", ".ini", ".cfg", ".yaml", ".yml", ".h", ".hpp"}
_IGNORE = IGNORED_DIRECTORIES | set(
    "env venv node_modules site-packages vendor dist build coverage target out output outputs "
    "cache logs log tmp temp results runs artifacts wheels __snapshots__".split()
)
_PRIVATE = re.compile(
    r"(?:^|[_. -])(?:private|hidden|holdout|confirmation|secrets?|credentials?|passwords?|"
    r"tokens?|api[_-]?keys?|id_rsa|id_ed25519|keystore|auth|oauth|cookies?|sessions?|"
    r"service[_-]?account|env|local)"
    r"(?:$|[_. -])",
    re.I,
)
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"""(?:api[_-]?key|password|token|secret|authorization)["']?\s*[:=]\s*["'][^"']+["']""",
    re.I,
)
_EVAL = set(
    "eval evals evaluate evaluation evaluator score scores scorer scoring grade grader "
    "bench benchmark benchmarks judge metrics".split()
)
_FROZEN = _EVAL | set(
    "test tests testing conftest pytest fixtures fixture mock mocks spec specs cases labels "
    "answers gold golden reference truth data datasets dataset tasks taskset support "
    "setup config settings configuration adapter runner harness verify validation "
    "assert assertions judge assessor validator grading checks".split()
)
_PROMPT = set(
    "prompt prompts template templates system instruction instructions policy "
    "strategy strategies rule rules prefix".split()
)
_DATA = _EVAL | set("data dataset datasets tasks examples samples labels queries cases".split())


def _linked(info: os.stat_result) -> bool:
    # st_file_attributes covers Windows junctions on Python 3.11 too.
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _files(root: Path, warnings: set[str]) -> Iterator[tuple[Path, str, int]]:
    """Skip unsupported entries without putting their names or contents in diagnostics."""
    remaining = 16 * 1024 * 1024
    entries = 8192
    pending = deque([root])
    while pending:
        directory = pending.popleft()
        with os.scandir(directory) as scan:
            children = list(islice(scan, entries + 1))
        if len(children) > entries:
            warnings.add("Directory entry limit reached. Scan a smaller project directory.")
            return
        entries -= len(children)
        seen = set()
        for child in sorted(children, key=lambda entry: entry.name):
            name = child.name
            lower = name.casefold()
            if name.startswith(".") or lower in _IGNORE or _PRIVATE.search(name):
                continue
            if not re.fullmatch(r"\w[\w. -]*", name):
                warnings.add("Skipped unsupported filenames.")
                continue
            path = Path(child.path)
            relative = path.relative_to(root)
            try:
                public_path(relative.as_posix())
            except ValueError:
                warnings.add("Skipped unsupported filenames.")
                continue
            if lower in seen:
                raise ValueError("Case-colliding project paths are not portable")
            seen.add(lower)
            # Windows DirEntry.stat may omit hard-link counts.
            info = path.lstat()
            if _linked(info):
                warnings.add("Skipped links in the project tree.")
                continue
            if stat.S_ISDIR(info.st_mode):
                if (path / ".evokit-project").is_file():
                    continue
                if len(relative.parts) <= 16 and not lower.endswith(".egg-info"):
                    pending.append(path)
                else:
                    warnings.add("Skipped deep directories or packaging metadata.")
                continue
            suffix = path.suffix.lower()
            if suffix not in _LANGUAGES and suffix not in _TEXT and suffix not in _SUPPORT:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                warnings.add("Skipped linked or non-regular files.")
                continue
            if info.st_size > min(2 * 1024 * 1024, remaining):
                warnings.add("Skipped files above the per-file or total scan limit.")
                continue
            with path.open("rb") as stream:
                data = stream.read(info.st_size + 1)
            if len(data) != info.st_size:
                raise ValueError("Project changed during discovery. Retry on a stable checkout.")
            remaining -= len(data)
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                warnings.add("Skipped non-UTF-8 files.")
                continue
            if "\0" in text or _SECRET.search(text):
                warnings.add("Skipped binary or potentially sensitive files.")
                continue
            yield relative, text, len(data)


def _module(text: str, warnings: set[str]) -> ast.Module | None:
    if len(text) > 256 * 1024:
        warnings.add("Skipped static analysis of large Python modules.")
        return None
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        warnings.add("Some Python modules could not be parsed.")
        return None


def _pytest_nodes(text: str, path: str, warnings: set[str]) -> list[str]:
    """Offer unambiguous static selectors without importing the project or collecting tests."""
    tree = _module(text, warnings)
    if tree is None:
        return []
    scopes = [(path, tree.body)]
    nodes = []
    while scopes:
        prefix, body = scopes.pop()
        if any(
            isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id in {"pytestmark", "__test__"}
                for target in node.targets
            )
            for node in body
        ):
            warnings.add("Skipped Python tests with dynamic collection settings.")
            continue
        definitions = [
            node
            for node in body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        counts = Counter(node.name for node in definitions)
        for node in definitions:
            if not node.name.startswith(("Test", "test")):
                continue
            if counts[node.name] > 1 or node.decorator_list:
                warnings.add("Skipped decorated or duplicate Python definitions.")
                continue
            selector = f"{prefix}::{node.name}"
            if isinstance(node, ast.ClassDef):
                if prefix == path and node.name.startswith("Test"):
                    scopes.append((selector, node.body))
            elif node.name.startswith("test"):
                nodes.append(selector)
    return nodes


def _functions(tree: ast.Module, name: str) -> Iterator[str]:
    """Find unambiguous, single-input Python functions without importing the module."""
    definitions = [
        node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    counts = Counter(node.name for node in definitions)
    for node in definitions:
        if node.name == "main" or node.name.startswith(("_", "test")):
            continue
        if node.decorator_list or counts[node.name] != 1:
            continue
        args = node.args
        positional = len(args.posonlyargs) + len(args.args) - len(args.defaults)
        if positional + args.kw_defaults.count(None) == 1:
            yield f"{name}:{node.name}"


def _predictor(path: Path, text: str, tree: ast.Module | None) -> bool:
    """Look for scripts that read JSON on stdin and write JSON on stdout."""
    if path.suffix in {".js", ".mjs", ".cjs"}:
        return bool(
            re.search(
                r"(?m)^(?:process\.stdin\b|(?:const |let |var |console\.|process\.stdout\.)"
                r"(?![^\n]*(?:=>|function\b))[^\n]*\breadFileSync\(\s*0\b)",
                text,
            )
            and "JSON.parse(" in text
            and re.search(r"(?:console\.log|process\.stdout\.write)\(\s*JSON\.stringify\(", text)
        )
    if tree is None or "json." not in text or not ("stdin" in text or "input(" in text):
        return False
    # Only include functions invoked from module-level code, including the __main__ guard.
    statements = [
        node
        for node in tree.body
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    calls = {
        call.func.id
        for stmt in statements
        for call in ast.walk(stmt)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    }
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in calls:
            statements.extend(node.body)
    functions, streams = set(), set()
    for stmt in statements:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    functions.add(func.id)
                elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                    if func.value.id == "json":
                        functions.add(f"json.{func.attr}")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if node.value.id == "sys":
                    streams.add(node.attr)
    return bool(
        ("stdin" in streams or "input" in functions)
        and functions & {"json.load", "json.loads"}
        and ("stdout" in streams or "print" in functions)
        and functions & {"json.dump", "json.dumps"}
    )


def inspect_project(root: Path, goal: str = "") -> dict[str, list[str]]:
    """Discover candidate files and evaluation entry points without executing project code.

    Args:
        root (Path): Existing, trusted project directory to inspect.
        goal (str): Optional natural language objective for ranking editable files.

    Returns:
        dict[str, list[str]]: Local inventory with relative paths, suggested edit scope,
        pytest selectors and discovery warnings. Review the scope before sharing files.

    Raises:
        ValueError: The root is invalid or the tree cannot be staged portably.
        OSError: The project is missing or unreadable.
    """
    info = root.lstat()
    if _linked(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("Expected a project directory without links")
    warnings: set[str] = set()
    languages: set[str] = set()
    files, tests, datasets, commands = [], [], [], []
    scenarios, predictors, functions = [], [], []
    ranked = []
    objective = set(re.findall(r"[^\W_]+", goal.casefold()))
    for path, text, size in _files(root, warnings):
        name = path.as_posix()
        files.append(name)
        suffix = path.suffix.lower()
        stem = path.stem.casefold()
        words = set(re.findall(r"[^\W_]+", name.casefold()))
        basename = set(re.findall(r"[^\W_]+", stem))
        if suffix in _LANGUAGES:
            languages.add(_LANGUAGES[suffix])
        if stem == "scenario" and suffix in {".yaml", ".yml"}:
            scenarios.append(name)
        if suffix == ".jsonl" or (
            suffix == ".json" and (words & _DATA or text.lstrip().startswith("["))
        ):
            datasets.append(name)
            continue
        if path.suffix == ".py" and (stem.startswith("test_") or stem.endswith("_test")):
            tests.extend(_pytest_nodes(text, name, warnings))
            continue
        if suffix in _LANGUAGES and (basename & _EVAL or stem in {"runner", "run_and_score"}):
            commands.append(name)
        if words & _FROZEN or stem.startswith("__") or not text.strip():
            continue
        tree = _module(text, warnings) if path.suffix == ".py" else None
        if _predictor(path, text, tree):
            predictors.append(name)
        elif "scripts" in words:
            continue
        if tree is not None:
            functions.extend(_functions(tree, name))
        prompt = bool(words & _PROMPT)
        if suffix not in _LANGUAGES and not (prompt and suffix in _TEXT | {".json"}):
            continue
        score = (
            4 * len(objective & basename)
            + len(objective & words)
            + 2 * int(prompt)
            + int("src" in words)
        )
        ranked.append((-score, name, size))

    ranked.sort()
    editable = []
    remaining = _PROJECTION_LIMIT
    for _, name, size in ranked:
        if len(editable) < 10 and size <= remaining:
            editable.append(name)
            remaining -= size
    if len(editable) < len(ranked):
        warnings.add("Narrowed the suggested edit scope to fit the agent file budget.")
    return {
        "files": sorted(files),
        "editable": editable,
        "candidates": [name for _, name, _ in ranked],
        "tests": sorted(tests),
        "datasets": sorted(datasets),
        "commands": sorted(commands),
        "predictors": sorted(predictors),
        "functions": sorted(functions),
        "scenarios": sorted(scenarios),
        "languages": sorted(languages),
        "warnings": sorted(warnings),
    }
