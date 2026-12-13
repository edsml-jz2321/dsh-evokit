"""Read-only project discovery and edit-scope suggestions."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from evokit import project_function
from evokit.project_scan import inspect_project


def _project(root: Path, sources: dict[str, str]) -> None:
    for relative, source in sources.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


def test_discovery_is_static_and_preserves_evaluation_boundaries(tmp_path):
    marker = tmp_path / "executed"
    project = {
        "src/search.py": "def search(q): return []",
        "src/ui.ts": "export const app = 42;",
        "tests/test_search.py": f"""from pathlib import Path
Path({str(marker)!r}).touch()

def test_simple():
    def test_nested(): pass
    assert True

class TestRanking:
    def test_ranking(self): pass

@pytest.mark.parametrize("item", [1, 2])
def test_dynamic(item): pass

def test_duplicate(): pass
def test_duplicate(): pass
""",
        "tests/conftest.py": "raise RuntimeError",
        "evaluator/score.py": "raise RuntimeError",
        "prompts/system.md": "A sample prompt body",
        "fixtures/examples.jsonl": '{"query":"sample row"}',
        "baseline.json": '[{"expected":true}]',
        "package.json": "{}",
        "scenario.yaml": "command: []",
        "src/config.py": "mode = 'test'",
    }
    _project(tmp_path, project)
    report = inspect_project(tmp_path, "Improve search")
    assert report == inspect_project(tmp_path, "Improve search")
    assert not marker.exists()
    assert report["files"] == sorted(project)
    assert report["tests"] == [
        "tests/test_search.py::TestRanking::test_ranking",
        "tests/test_search.py::test_simple",
    ]
    assert (
        report["editable"]
        == report["candidates"]
        == [
            "src/search.py",
            "prompts/system.md",
            "src/ui.ts",
        ]
    )
    assert report["commands"] == ["evaluator/score.py"]
    assert report["languages"] == ["Python", "TypeScript"]
    assert report["scenarios"] == ["scenario.yaml"]
    assert report["datasets"] == ["baseline.json", "fixtures/examples.jsonl"]
    assert "sample row" not in json.dumps(report)
    assert "sample prompt body" not in json.dumps(report)


def test_private_unsupported_and_generated_files_are_omitted(tmp_path):
    _project(
        tmp_path,
        {
            ".env.py": "x = 0",
            ".evokit/tasks.json": "[]",
            "venv/module.py": "x = 1",
            "node_modules/sample/index.js": "export default true",
            "build/output.py": "x = 3",
            "dist/app.js": "x = 4",
            "credentials.json": "{}",
            "configs/SECRET_KEY.py": "x = 1",
            "private/data.jsonl": "{}",
            "tests/holdout.py": "def test_x(): pass",
            "src/lib.py": 'API_KEY = "example-only"',
            "-flag.py": "x = 1",
            "bad[glob].js": "x = 3",
            "nul_byte.rs": "\0",
            "too_large.py": "x" * (2 * 1024 * 1024 + 1),
            "test_unknown.py": "def test_invalid(",
        },
    )
    (tmp_path / "invalid.py").write_bytes(b"\xff")
    report = inspect_project(tmp_path)
    assert report["files"] == ["test_unknown.py"]
    assert report["tests"] == report["editable"] == []
    assert report["warnings"]
    assert "example-only" not in json.dumps(report)
    assert "credentials.json" not in json.dumps(report)
    with pytest.raises(ValueError, match="project directory"):
        inspect_project(tmp_path / "invalid.py")


def test_links_are_never_staged(tmp_path):
    source = tmp_path / "project"
    outside = tmp_path / "outside"
    source.mkdir()
    _project(outside, {"test_search.py": "def test_x(): pass"})
    try:
        (source / "tests").symlink_to(outside, target_is_directory=True)
        (source / "search.py").symlink_to(outside / "test_search.py")
    except OSError:
        pytest.skip("Creating symlinks is not available on this host")
    report = inspect_project(source)
    assert report["files"] == report["tests"] == report["editable"] == []
    assert report["warnings"]
    with pytest.raises(ValueError, match="without links"):
        inspect_project(source / "tests")


def test_edit_scope_fits_version_projection(tmp_path):
    _project(
        tmp_path,
        {
            **{f"part{i}.py": "x = 0" for i in range(12)},
            "rank.py": "x" * (512 * 1024),
            "huge.py": "x" * (512 * 1024 + 1),
        },
    )
    report = inspect_project(tmp_path, "Improve rank")
    assert report["editable"] == ["rank.py"]
    assert report["warnings"]
    assert len(report["candidates"]) == 14
    assert len(inspect_project(tmp_path)["editable"]) == 10


def test_predictors_require_json_streams_and_a_script_entry_point(tmp_path):
    library = """import json, sys
def main():
    item = json.load(sys.stdin)
    print(json.dumps(item))
"""
    _project(
        tmp_path,
        {
            "search.py": library + 'if __name__ == "__main__": main()\n',
            "cli.py": "import json\nprint(json.dumps(json.loads(input())))",
            "scripts/solve.mjs": (
                'import {readFileSync} from "node:fs";\n'
                'const item = JSON.parse(readFileSync(0, "utf8"));\n'
                "console.log(JSON.stringify(item));"
            ),
            "lib.py": library,
            "helper.js": (
                "function main() {\n"
                "  const item = JSON.parse(fs.readFileSync(0));\n"
                "  console.log(JSON.stringify(item));\n}"
            ),
            "parse.py": "import json\nx = json.loads(input())",
            "tests/example.py": library + "main()",
        },
    )
    report = inspect_project(tmp_path)
    assert report["predictors"] == ["cli.py", "scripts/solve.mjs", "search.py"]


def test_function_candidates_are_static_and_unambiguous(tmp_path):
    _project(
        tmp_path,
        {
            "lib.py": """raise RuntimeError("do not import during discovery")
def convert(value, /, *, decimals=2): pass
async def encode(*, value, mode=None): pass
def optional(value=0): pass
def many(left, right): pass
def mixed(left, *, right): pass
def _private(value): pass
def main(argv): pass
def test_helper(value): pass
@decorate
def decorated(item): pass
def duplicate(x): pass
def duplicate(y): pass
class Tool:
    def method(self): pass
""",
            "tests/helper.py": "def secret(value): pass",
            "evaluate.py": "def score(value): pass",
        },
    )
    assert inspect_project(tmp_path)["functions"] == ["lib.py:convert", "lib.py:encode"]


@pytest.mark.parametrize("function", ["convert", "encode"])
def test_standalone_function_calls_version_with_relative_imports(tmp_path, function):
    _project(
        tmp_path,
        {
            "src/sample/__init__.py": "",
            "src/sample/prefix.py": "PREFIX = 'result'",
            "src/sample/api.py": """from .prefix import PREFIX
print("module log")
def convert(value, /, *, key=PREFIX):
    print("function log")
    return {key: value}
async def encode(*, value):
    return {PREFIX: value}
""",
        },
    )
    adapter = tmp_path / "_evokit_function.py"
    adapter.write_bytes(Path(project_function.__file__).read_bytes())
    process = subprocess.run(
        [sys.executable, "-I", adapter, f"src/sample/api.py:{function}"],
        cwd=tmp_path,
        input=json.dumps(["你好", 5]).encode(),
        capture_output=True,
        timeout=10,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout) == {"result": ["你好", 5]}
    assert not list(tmp_path.rglob("*.pyc"))


@pytest.mark.parametrize("selector", ["../bad.py:predict", "bad.py:_secret", "bad.py:broken"])
def test_function_adapter_rejects_invalid_selectors_and_propagates_errors(tmp_path, selector):
    _project(
        tmp_path,
        {"bad.py": "def _secret(x): return x\ndef broken(x): raise ArithmeticError"},
    )
    process = subprocess.run(
        [sys.executable, "-I", project_function.__file__, selector],
        cwd=tmp_path,
        input=b"{}",
        capture_output=True,
        timeout=10,
    )
    assert process.returncode != 0
    assert not process.stdout
    assert (b"ArithmeticError" if selector.endswith(":broken") else b"ValueError") in process.stderr
