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
    assert "success_rate" in (out / "results.csv").read_text(encoding="utf-8")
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


