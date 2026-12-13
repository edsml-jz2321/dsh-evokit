"""Learn from finished automatic jobs, then reuse the promoted advice on a new goal."""

from pathlib import Path

from evokit import Meta, StrategyLibrary

CRITERION = "List each stop once in alphabetical order."
RULE = "For distinct stop lists, remove duplicates before sorting."
CHECK = {
    "name": "Compare against the unique source stops",
    "op": "sorted_unique",
    "criterion": CRITERION,
    "source": "stops.txt",
    "file": "route.txt",
}


def test_six_revised_jobs_train_once_and_the_seventh_needs_no_revision(tmp_path):
    library = StrategyLibrary(tmp_path / "pool", "routes")
    initial = library.current()
    requests = []

    def client(request):
        requests.append(request)
        role = request["role"]
        if role == "planner":
            return {"deliverables": ["route.txt"], "criteria": [CRITERION]}
        if role == "designer":
            return {"checks": [CHECK], "limitations": []}
        if role == "strategist":
            assert request["strategy"] == initial
            assert request["failures"]
            assert 0 < len(request["experiences"]) < 6
            for item in request["experiences"]:
                assert "suite" not in item and "files" not in item
                assert item["attempt"] == 2 and CRITERION in item["failures"][0]
            return {
                "instructions": RULE,
                "mechanism": "Deduplication eliminates repeated stops in the first draft.",
                "falsification": "No gain on paired route tasks.",
                "predicted_effect": 2,
            }
        assert role in {"worker", "improver"}
        assert "suite" not in request and "experiences" not in request
        stops = request["inputs"]["stops.txt"].splitlines()
        if role == "improver":
            assert request["generation"] == 1 and CRITERION in request["feedback"]
            assert request["files"]["route.txt"].splitlines() == sorted(stops)
            return {
                "files": {"route.txt": "\n".join(sorted(set(stops))) + "\n"},
                "mechanism": RULE,
                "falsification": "Duplicate stops remain.",
                "predicted_effect": 1,
            }
        if request.get("strategy", {}).get("instructions") == RULE:
            stops = list(set(stops))
        return {"files": {"route.txt": "\n".join(sorted(stops)) + "\n"}}

    def judge(request):
        requests.append(request)
        role = request["role"]
        context = request["context"]
        if role == "auditor":
            assert context["suite"] == {"checks": [CHECK], "limitations": []}
        elif role == "reviewer":
            source = request["inputs"]["stops.txt"].splitlines()
            assert context["before"]["route.txt"].splitlines() == sorted(source)
            assert context["after"]["route.txt"].splitlines() == sorted(set(source))
        elif role == "strategy_reviewer":
            assert context["before"] == "" and context["after"] == RULE
        else:
            assert role == "verifier"
            source = request["inputs"]["stops.txt"].splitlines()
            assert context["files"]["route.txt"].splitlines() == sorted(set(source))
        return {"passed": True, "feedback": "Verified the requested distinct stop list."}

    def job(index):
        return Meta.for_goal(tmp_path / f"job{index}", client, judge, library=library, learn=True)

    def start(index):
        return job(index).run(
            f"List the distinct stops on route {index} in alphabetical order.",
            inputs={"stops.txt": f"Park {index}\nBay {index}\nPark {index}\n"},
        )

    results = []
    for index in range(6):
        result = start(index)
        results.append(result)
        assert result["phase"] == "accepted" and result["mode"] == "meta"
        assert result["evidence"]["level"] == "paired" and result["evidence"]["checks"] == 1
        assert result["metrics"]["adoptions"] == 1
        assert result["metrics"]["confirmation"]["decisions"] == 0
        assert result["generation"] == 1
        assert result["evaluation"]["passed"] == result["evaluation"]["total"] == 1
        assert len(library.experiences()) == index + 1
        if index < 5:
            assert result["learning"]["phase"] == "waiting"
            assert result["learning"]["available"] == index + 1
            assert library.current() == initial

    training = results[-1]["learning"]
    assert training["phase"] == "promoted"
    assert training["selection_net"] > 0 and training["confirmation_net"] > 0
    assert training["metrics"]["confirmation"] == {"decisions": 1, "rate": 1.0}
    promoted = library.current()
    assert promoted["instructions"] == RULE
    assert promoted["version"] == training["version"] != initial["version"]
    roles = [request["role"] for request in requests]
    assert roles.count("strategist") == roles.count("strategy_reviewer") == 1
    assert roles.count("auditor") == roles.count("verifier") == 6
    assert roles.count("improver") == roles.count("reviewer") == 6

    # A new client sees the rule on its first attempt without past job materials.
    library = StrategyLibrary(tmp_path / "pool", "routes")
    previous_calls = len(requests)
    next_job = start(6)
    assert next_job["phase"] == "accepted" and next_job["generation"] == 0
    assert next_job["metrics"]["proposals"] == 0
    assert next_job["learning"]["phase"] == "waiting"
    assert next_job["learning"]["available"] == 1
    assert (Path(next_job["output"]) / "route.txt").read_text() == "Bay 6\nPark 6\n"
    (draft,) = [r for r in requests[previous_calls:] if r["role"] == "worker"]
    assert draft["strategy"] == promoted and draft["attempt"] == 1
    assert "feedback" not in draft and "files" not in draft

    # Old jobs retain their own learning result even after the active rule changes.
    calls = len(requests)
    episodes = library.experiences()
    assert len(episodes) == 7
    assert all(item["strategy_version"] == initial["version"] for item in episodes[:-1])
    assert all(item["attempt"] == 2 and item["failures"] for item in episodes[:-1])
    assert episodes[-1]["strategy_version"] == promoted["version"]
    assert episodes[-1]["attempt"] == 1 and episodes[-1]["failures"] == []
    # Simulate a crash after the family transaction but before the job receipt.
    for index in (0, 5):
        (tmp_path / f"job{index}" / "learning.json").unlink()
    for index in range(6):
        drafts = [
            r
            for r in requests
            if r["role"] == "worker" and r["goal"] == results[index]["goal"] and r["attempt"] == 1
        ]
        assert len(drafts) > 1
        assert all(
            r["instruction"] == drafts[0]["instruction"] for r in drafts if "strategy" not in r
        )
    for index, expected in enumerate([*results, next_job]):
        assert job(index).resume() == expected
    assert len(requests) == calls
    assert library.experiences() == episodes
    assert library.current() == promoted
