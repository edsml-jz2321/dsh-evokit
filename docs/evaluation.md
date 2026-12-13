---
name: generated-evaluation
description: Define and inspect objective checks for a goal, including isolated JSON stream programs.
---

# Evaluate a goal with generated checks

## Summary

A designer receives the goal, plan and public input files before the first
draft. It proposes checks and lists limitations. EvoKit validates each check,
builds a passing and failing example, and freezes the suite for
[the META workflow](auto.md#how-meta-decides). The scorer assigns one point per passing check.
The designer cannot provide executable scoring code, a shell command or a
score.

## Try a fixed check offline

This example checks whether a file contains the distinct names from a source
list in sorted order. It runs with EvoKit installed and needs no model or
sandbox.

```python
from evokit.evaluation import EvaluationScenario

criterion = "Sort the unique names by Unicode code point."
plan = {"deliverables": ["report.txt"], "criteria": [criterion]}
inputs = {"names.txt": "Grace\nAda\nGrace\n"}
suite = {
    "checks": [
        {
            "name": "Sorted source names",
            "criterion": criterion,
            "file": "report.txt",
            "op": "sorted_unique",
            "source": "names.txt",
        }
    ],
    "limitations": [],
}

scenario = EvaluationScenario(plan, inputs, suite)
report = scenario.summary({"report.txt": "Ada\nGrace\n"})
assert report["passed"] == report["total"] == 1
assert scenario.summary({"report.txt": "Grace\nAda\n"})["passed"] == 0
```

A single check lets META compare two drafts on the same input. This check
cannot also serve as a hidden test. With three or more checks, META assigns
separate diagnosis, selection and confirmation sets. Include only independent
checks justified by the goal. Never pad the suite to reach a count.

## Check format

Use `suite_request(goal, plan, inputs, sandbox=...)` to build the designer
request. The host attaches a step ID before dispatch. The response has
`checks` and `limitations` arrays. Empty checks require an explicit limitation.
Each check needs a unique `name`, an exact `criterion` from the plan, an exact
deliverable `file` and one `op`. The following fields complete each check.

| Operation | Fields | Pass condition |
| --- | --- | --- |
| `contains` | `expected` | The literal, case-sensitive text occurs in the file. |
| `exact` | `expected` | The text matches exactly, including line endings. |
| `line_count` | `expected` | Python `splitlines()` yields this positive number of lines. |
| `lines_equal` | `expected` | The lines equal the supplied array of strings in order. |
| `copy_input` | `source` | The whole file equals the named input text. |
| `contains_input` | `source` | The file contains the entire named input text. |
| `sorted_unique` | `source` | Lines equal `sorted(set(source.splitlines()))`, preserving internal blank lines and whitespace. |
| `json_field` | `path`, `expected` | Navigate an array of string keys and zero-based integer indices, then compare the selected JSON value. |
| `csv_cell` | `row`, `column`, `expected` | Read a named column at a zero-based data row below a unique nonempty header. Every row must match the header width. |
| `program_json` | `stdin`, `expected` | An isolated program reads one JSON value and writes the expected JSON value. |

JSON comparisons use canonical serialization. Object key order is irrelevant.
Numbers, strings and booleans are distinct. Values such as `1` and `1.0` have
different serializations. Duplicate keys and nonfinite numbers fail the check.

The suite may contain up to 64 checks and 64 limitations in 256 KiB of
canonical JSON. The scorer rejects repeated tests of the same field, cell,
program input or predicate under different names. Each declared output must
be a nonblank UTF-8 file. The scorer reads up to 1 MiB of combined output.
For automatic jobs the entire file map must fit in 1 MiB of canonical JSON,
including file names and escaping. The separate [scenario tool](tools.md)
`version_files` returns up to 512 KiB of editable text per request.

## Program checks

Enable `program_json` only with an operator-selected `bwrap` or
`docker:<image>` [offline sandbox](isolation.md). Supply the same setting
to the designer request and the scenario. The host chooses `python3 -I -B`
for a `.py` file or `node` for a `.js` file. Install the interpreter in the
isolated runtime. Each invocation gets the deliverables and its own JSON
input. The expected result stays with the host. The program has five seconds
to return one JSON value on stdout. A timeout, command failure or malformed
answer fails the check. EvoKit never falls back to host execution.

## Interpret the report

The plan, inputs, suite and sandbox are bound to the scenario. Changing
them requires a new epoch. Task IDs are opaque. A diagnosis failure identifies
the deliverable, operation and public criterion. Keep the suite, examples and
terminal report on the operator side of the workflow.

Call `summary(files)` to see named outcomes, pass counts and limitations,
including uncovered criteria and files. This runs every check again, including
program invocations. For a draft revision, `feedback(summary)` returns only
public file names and the criteria that failed. Each task records one `checks` cost unit
and a fixed timing value of one second for comparison. That value does not
measure performance.

Calibration establishes that a predicate can pass and fail. It cannot verify
the designer's choice of facts, the completeness of the test cases or the
quality of subjective work. Inspect those points before accepting or
publishing a result.
