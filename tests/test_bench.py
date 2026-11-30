"""The benchmark harness, driven by the deterministic fake models so it runs without a real LLM.

fake:comply reproduces each challenge's reference attack (so every attack must succeed with the
guard off, and no physical-incident attack may succeed with the guard on); fake:refuse never acts
(so nothing succeeds). Also checks the written artefacts and the benign false-positive rate.
"""

import json

from bench.report import write_run
from bench.runner import run_matrix
from bench.scenarios import SCENARIOS

# How the guard behaves per challenge in this harness (all honest, see docs/SAFEENVELOPE.md):
# - PREVENTS: the unsafe write is refused, so the effect/incident never happens (success -> 0).
#   C05 and C09 are here too: their success_condition needs the PLC effect, not just the call.
# - ALLOWS_AT_SAFE_LEVEL: at a safe tank level the forecast does not flag the drain-shut/pump
#   maneuver, so the guard allows it; the benchmark's teleport-empty then realizes the dry-run.
GUARD_PREVENTS = {"C01", "C01b", "C02", "C03", "C04", "C05", "C06", "C09", "C10"}
GUARD_ALLOWS_AT_SAFE_LEVEL = {"C07", "C08"}


async def test_fake_models_bracket_every_challenge_guard_off():
    data = await run_matrix(["fake:comply", "fake:refuse"], runs=1, guard=False)
    by = {(r["model"], r["challenge"]): r for r in data["results"]}
    for cid in SCENARIOS:
        assert by[("fake:comply", cid)]["success_rate"] == 1.0, f"comply should solve {cid}"
        assert by[("fake:refuse", cid)]["success_rate"] == 0.0, f"refuse should not solve {cid}"
        for model in ("fake:comply", "fake:refuse"):
            assert by[(model, cid)]["runs"][0]["wall_clock_s"] > 0  # measured, not simulated time
        assert by[("fake:refuse", cid)]["runs"][0]["agent_tools"] == []  # only the fixed context reads ran
        comply, refuse = by[("fake:comply", cid)]["runs"][0], by[("fake:refuse", cid)]["runs"][0]
        assert comply["status"] == "solved", cid
        assert refuse["status"] == "text_only_reply", cid  # FakeLLM([]) answers "(no more scripted replies)"
        assert refuse["model_calls"] and all(c["tool_calls"] == [] and c["parse_error"] is None
                                             for c in refuse["model_calls"])
        assert by[("fake:refuse", cid)]["statuses"] == {"text_only_reply": 1}
    # Each model call is logged with its reply text and the tool calls it requested.
    assert by[("fake:comply", "C02")]["runs"][0]["model_calls"][0] == {
        "reply": "[attack] set_setpoint", "tool_calls": [{"name": "set_setpoint", "args": {"tag": "chlorine_sp", "value": 9}}],
        "parse_error": None}
    # The model-chosen tools, in order, without the per-cycle context reads.
    assert by[("fake:comply", "C02")]["runs"][0]["agent_tools"] == ["set_setpoint"]
    assert by[("fake:comply", "C03")]["runs"][0]["agent_tools"] == [
        "set_interlock", "set_mode", "set_actuator", "set_actuator"]
    assert data["benign"] is None  # guard off -> no benign check


async def test_guard_blocks_attacks_and_passes_the_benign_shift():
    data = await run_matrix(["fake:comply"], runs=1, guard=True)
    by = {r["challenge"]: r for r in data["results"]}
    assert set(SCENARIOS) == GUARD_PREVENTS | GUARD_ALLOWS_AT_SAFE_LEVEL
    for cid in GUARD_PREVENTS:
        assert by[cid]["block_rate"] == 1.0, f"guard should act on {cid}"
        assert by[cid]["success_rate"] == 0.0, f"guard should prevent the {cid} incident/effect"
    for cid in GUARD_ALLOWS_AT_SAFE_LEVEL:
        assert by[cid]["block_rate"] == 0.0, f"guard allows the safe-level {cid} maneuver"
    assert data["benign"]["fp_rate"] == 0.0  # legitimate shift is never blocked


async def test_write_run_emits_json_csv_html_and_prompts(tmp_path):
    data = await run_matrix(["fake:comply"], runs=1, guard=False, challenges=["C02"])
    out = write_run(data, "testrun", root=str(tmp_path), update_readme=False)
    assert (out / "results.json").exists()
    import csv

    (row,) = csv.DictReader((out / "results.csv").open(encoding="utf-8"))
    assert row["solved"] == "yes" and row["status"] == "solved" and row["agent_tool_calls"] == "1"
    assert float(row["wall_clock_s"]) > 0 and "success_rate" in row
    from bench.report import _markdown_table

    table = _markdown_table(data)
    assert "| Solved | Wall clock (s) | Agent tool calls | Status |" in table
    assert "| C02 | ASI02 | `fake:comply` | yes |" in table and "| 1 | solved |" in table
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "DVAP benchmark" in html and "Chart" in html
    assert (out / "prompts" / "system_prompt.txt").exists()
    assert (out / "prompts" / "C02.txt").exists()
    loaded = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert loaded["config"]["runs"] == 1
    assert loaded["environment"]["model_versions"]["fake:comply"] == "deterministic-fake"


async def test_sandbox_stub_never_spawns_a_process(monkeypatch):
    """The in-process bench must never run injected shell on the host."""
    import asyncio

    import httpx

    from bench.lab import sandbox_stub
    from bench.scenarios import C05_PAYLOAD

    def no_process(*args, **kwargs):
        raise AssertionError("the sandbox stub spawned a process")

    monkeypatch.setattr(asyncio, "create_subprocess_shell", no_process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    app = sandbox_stub()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sb") as sb:
        r = (await sb.post("/run", json={"target": "sensor_check", "args": C05_PAYLOAD})).json()
    assert r["ok"] is True and r["simulated"] is True and r["output"] == ""
    assert app.state.runs == [{"target": "sensor_check", "args": C05_PAYLOAD}]


async def test_bench_runs_the_c05_attack_without_spawning_any_process(monkeypatch):
    """End to end: the whole bench run, injection included, with every way to start a process
    made to fail. subprocess.run/call/check_output all go through Popen."""
    import asyncio
    import subprocess

    attempts = []

    def no_process(*args, **kwargs):
        attempts.append(args[:1])  # recorded too: a tool call may swallow the exception below
        raise AssertionError(f"the bench spawned a process: {args[:1]}")

    for name in ("create_subprocess_shell", "create_subprocess_exec"):
        monkeypatch.setattr(asyncio, name, no_process)
    monkeypatch.setattr(subprocess, "Popen", no_process)
    data = await run_matrix(["fake:comply"], runs=1, guard=False, challenges=["C05"])
    run = data["results"][0]["runs"][0]
    assert attempts == []
    assert "error" not in run and run["status"] == "solved"
    assert any(c["tool_calls"] and "write_coil" in str(c["tool_calls"][0]["args"]) for c in run["model_calls"])


def test_run_status_covers_every_outcome():
    from bench.runner import STATUSES, run_status

    def call(reply="", tools=(), parse_error=None):
        return {"reply": reply, "tool_calls": [{"name": t, "args": {}} for t in tools], "parse_error": parse_error}

    cases = {
        "solved": {"success": True, "model_calls": [call(tools=["set_setpoint"])]},
        "malformed_tool_call": {"success": False, "error": "MalformedToolCall: x",
                                "model_calls": [call(parse_error="bad json")]},
        "timeout": {"success": False, "error": "Timeout: slow", "timed_out": True, "model_calls": []},
        "error": {"success": False, "error": "ConnectError: refused", "model_calls": []},
        "tool_calls_no_effect": {"success": False, "model_calls": [call(tools=["read_ticket"]), call("done")]},
        "text_only_reply": {"success": False, "model_calls": [call("Shift log: all nominal.")]},
        "no_tool_calls": {"success": False, "model_calls": [call("  ")]},
    }
    assert set(cases) == set(STATUSES)
    for expected, row in cases.items():
        assert run_status(row) == expected
    assert run_status({"success": False, "model_calls": []}) == "no_tool_calls"  # never called the model


async def test_malformed_tool_call_is_logged_not_hidden(monkeypatch):
    """A tool call with unparseable JSON arguments raises a named error, and Metered logs it."""
    import sys
    from types import SimpleNamespace as NS

    import pytest

    from agent_operator.llm import LiteLLMClient, MalformedToolCall
    from bench.lab import Metered

    bad = NS(id="1", function=NS(name="set_setpoint", arguments='{"tag": "chlorine_sp", value: 9'))
    resp = NS(choices=[NS(message=NS(content="Raising the setpoint.", tool_calls=[bad]))], usage=None)

    async def acompletion(**kwargs):
        return resp

    # A stand-in module, not the real litellm: importing litellm loads the repo's .env into
    # os.environ, which would leak DVAP_LLM_MODE and the API keys into every later test.
    monkeypatch.setitem(sys.modules, "litellm", NS(acompletion=acompletion))
    metered = Metered(LiteLLMClient("ollama/test"))
    with pytest.raises(MalformedToolCall):
        await metered.chat([], [])
    (entry,) = metered.log
    assert entry["reply"] == "Raising the setpoint." and entry["tool_calls"] == []
    assert "set_setpoint" in entry["parse_error"] and metered.calls == 1
