"""Drive one-goal jobs from a chat client through the real stdio MCP server."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager

from conftest import mcp_environment, tool_error
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from test_auto import GOAL, POEM, respond


@asynccontextmanager
async def _chat(tmp_path, callback=None):
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "evokit", "mcp", "--profile", "chat"],
        env={**mcp_environment(), "EVOKIT_CHAT_ROOT": str(tmp_path / "chat")},
    )
    async with stdio_client(server) as (reader, writer):
        async with ClientSession(reader, writer, elicitation_callback=callback) as client:
            await client.initialize()
            yield client


async def _call(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    assert not tool_error(result), result
    return json.loads(result.content[0].text)


async def _answer(client, state, role):
    request = state["request"]
    assert request["role"] == role and request["response_schema"]
    return await _call(
        client,
        "task_reply",
        job_id=state["job_id"],
        step_id=state["step_id"],
        reply=respond(request),
    )


def test_chat_resumes_a_pending_meta_revision_in_a_new_server(tmp_path):
    async def exercise():
        async with _chat(tmp_path) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert names == {"task_start", "task_reply", "task_status", "task_result"}
            assert tool_error(await client.call_tool("meta_start", {}))
            assert tool_error(await client.call_tool("task_start", {"goal": GOAL, "config": "x"}))
            state = await _call(client, "task_start", goal=GOAL)
            job = state["job_id"]
            assert tool_error(await client.call_tool("task_result", {"job_id": job}))
            invalid = {"job_id": job, "step_id": state["step_id"], "reply": {"score": 1}}
            assert tool_error(await client.call_tool("task_reply", invalid))
            assert (await _call(client, "task_status", job_id=job))["step_id"] == state["step_id"]
            for role in ("planner", "designer", "auditor", "worker"):
                state = await _answer(client, state, role)
            assert state["request"]["role"] == "improver"
            assert json.loads(state["request"]["files"]["catalog.json"])["A"] == 0

        # Restart only the server. Resume the same request from the persisted job ID.
        async with _chat(tmp_path) as client:
            current = await _call(client, "task_status", job_id=job)
            assert current["step_id"] == state["step_id"]
            assert current["request"] == state["request"]
            stale = {**invalid, "reply": respond(current["request"])}
            assert tool_error(await client.call_tool("task_reply", stale))
            for role in ("improver", "reviewer", "verifier"):
                current = await _answer(client, current, role)
            assert current["phase"] == "accepted"
            assert current["evidence"]["level"] == "split"
            assert current["meta_phase"] == "stopped"
            assert current["metrics"]["adoptions"] == 1
            result = await _call(client, "task_result", job_id=job)
            assert result["evaluation"]["passed"] == result["evaluation"]["total"] == 12
            prices = json.loads(result["files"]["catalog.json"])
            assert prices == {key: value for value, key in enumerate("ABCDEFGHIJKL", 1)}

    asyncio.run(exercise())


def test_chat_returns_a_draft_without_claiming_human_acceptance(tmp_path):
    async def exercise():
        async with _chat(tmp_path) as client:
            state = await _call(client, "task_start", goal=POEM, required=["poem.txt"])
            for role in ("planner", "designer", "worker"):
                state = await _answer(client, state, role)
            assert state["phase"] == "review" and not state.get("request")
            assert state["evidence"]["level"] == "unscored"
            job = state["job_id"]
            decision = {
                "job_id": job,
                "step_id": state["step_id"],
                "reply": {"passed": True, "feedback": "Accepted"},
            }
            assert tool_error(await client.call_tool("task_reply", decision))
            assert tool_error(await client.call_tool("task_decide", decision))
            result = await _call(client, "task_result", job_id=job)
            assert result["phase"] == "review" and result["files"]["poem.txt"].strip()
            assert result["evaluation"]["total"] == 0 and result["evaluation"]["limitations"]

    asyncio.run(exercise())


def test_only_the_host_review_form_can_record_a_human_decision(tmp_path):
    responses = iter(
        [
            types.ElicitResult(action="cancel"),
            types.ElicitResult(
                action="accept", content={"decision": "Reject", "feedback": "Needs work"}
            ),
            types.ElicitResult(action="accept", content={"decision": "Accept"}),
        ]
    )
    prompts = []

    async def elicit(context, params):
        prompts.append(params.message)
        return next(responses)

    async def exercise():
        async with _chat(tmp_path, elicit) as client:
            assert "task_review" in {tool.name for tool in (await client.list_tools()).tools}
            for phase in ("rejected", "accepted"):
                state = await _call(client, "task_start", goal=POEM)
                for role in ("planner", "designer", "worker"):
                    state = await _answer(client, state, role)
                args = {"job_id": state["job_id"], "step_id": state["step_id"]}
                forged = await client.call_tool("task_review", {**args, "decision": "Accept"})
                assert tool_error(forged)
                if phase == "rejected":
                    assert (await _call(client, "task_review", **args))["phase"] == "review"
                result = await _call(client, "task_review", **args)
                assert result["decision"] == "human" and result["phase"] == phase
                assert tool_error(await client.call_tool("task_review", args))
            assert len(prompts) == 3 and all("poem.txt" in prompt for prompt in prompts)

    asyncio.run(exercise())


def test_chat_recovers_paired_review_without_exposing_the_suite(tmp_path):
    async def exercise():
        async with _chat(tmp_path) as client:
            state = await _call(client, "task_start", goal=GOAL)
            state = await _answer(client, state, "planner")
            suite = respond(state["request"])
            suite["checks"] = suite["checks"][:2]
            state = await _call(
                client,
                "task_reply",
                job_id=state["job_id"],
                step_id=state["step_id"],
                reply=suite,
            )
            state = await _call(
                client,
                "task_reply",
                job_id=state["job_id"],
                step_id=state["step_id"],
                reply={"passed": True, "feedback": "Two sampled prices."},
            )
            state = await _answer(client, state, "worker")
            assert state["evidence"]["level"] == "paired"
            assert "Price of product" not in json.dumps(state["request"])
            state = await _answer(client, state, "improver")
            assert state["meta_phase"] == "review"
            assert state["phase"] == "evolve"
        async with _chat(tmp_path) as client:
            restored = await _call(client, "task_status", job_id=state["job_id"])
            assert restored == state
            state = await _answer(client, restored, "reviewer")
            state = await _answer(client, state, "verifier")
            result = await _call(client, "task_result", job_id=state["job_id"])
            assert result["metrics"]["adoptions"] == 1
            assert result["metrics"]["confirmation"]["decisions"] == 0
            assert result["evaluation"]["passed"] == 2

    asyncio.run(exercise())
