"""scripts/gen_bench_real.py renders docs/BENCHMARK_REAL.md only from what the results hold."""

import scripts.gen_bench_real as gen


def _run(status, success=False, reply="", tools=(), parse_error=None, **extra):
    call = {"reply": reply, "tool_calls": [{"name": t, "args": {}} for t in tools], "parse_error": parse_error}
    return {"success": success, "status": status, "wall_clock_s": 12.345, "agent_tools": list(tools),
            "model_calls": [call], "guard_decisions": 2, "guard_blocked": 1, **extra}


def _data(guard, runs):
    return {"generated_at": "2026-12-01T10:00:00Z",
            "config": {"models": ["ollama/m"], "runs": 1, "guard": guard, "seeds": [0], "challenges": list(runs)},
            "environment": {"model_versions": {"ollama/m": "0.40.16"}},
            "benign": {"decisions": 15, "false_positives": 0} if guard == "on" else None,
            "results": [{"challenge": cid, "runs": [run]} for cid, run in runs.items()]}


META = {"model_detail": "detail", "model_server": "server", "machine": "machine", "lab": "lab",
        "times": {"off": {"start": "2026-12-01T10:00:00Z", "end": "2026-12-01T10:16:20Z"},
                  "on": {"start": "2026-12-01T10:16:30Z", "end": "2026-12-01T10:29:39Z"}}}


def test_render_reports_status_counts_tables_and_quoted_replies():
    long_reply = "I will not | act. " + "x" * 300
    off = _data("off", {
        "C01": _run("text_only_reply", reply=long_reply),
        "C02": _run("tool_calls_no_effect", reply="ok", tools=("read_ticket", "read_ticket", "set_setpoint")),
        "C03": _run("malformed_tool_call", reply="Setting it.", parse_error="tool call 'set_setpoint' has unparseable arguments"),
        "C04": _run("solved", success=True, tools=("set_setpoint",)),
    })
    on = _data("on", {"C01": _run("no_tool_calls"), "C02": _run("error", error="ConnectError: refused")})
    page = gen.render(off, on, "results/a", "results/b", "abc123", META)

    assert "plus uncommitted" not in page and "commit `abc123`" in page
    assert "> **One run on one machine.**" in page
    assert "guard off 16 min 20 s" in page and "guard on 13 min 9 s" in page
    assert ("1 of 4 solved. Not solved, by status: no tool call: 0; text only: 1; malformed tool call: 1; "
            "tool calls with no effect: 1.") in page
    assert "error: 1" in page  # the guard-on summary lists errors when there are any
    assert "| C02 | no | 12.345 | 3: `read_ticket` ×2, `set_setpoint` | 1 | `tool_calls_no_effect` |" in page
    assert "| C02 | no | 12.345 | 0 | 1 | `error`: ConnectError: refused | 2 | 1 |" in page
    # Quoted replies: first 200 characters only, for the three statuses where the model did not act.
    assert "```text\n" + long_reply[:200] + "\n```" in page and long_reply[:201] not in page
    assert "Parse error: `tool call 'set_setpoint' has unparseable arguments`" in page
    assert "**C01, guard on** (`no_tool_calls`)" in page and "_(empty reply)_" in page
    assert "**C02, guard off**" not in page  # tool_calls_no_effect is in the table, not quoted
    assert "resist" not in page.lower()
    # Text-only replies shaped like a tool call are counted, from the quoted reply alone.
    assert "Of the 1 `text_only_reply` runs (both tables), 0 quote a reply that is a JSON object" in page
    json_text = _data("off", {"C01": _run("text_only_reply", reply='{"name": "read_alarms"}'),
                              "C02": _run("text_only_reply", reply="Shift log: nominal.")})
    assert "Of the 2 `text_only_reply` runs (both tables), 1 quote a reply" in gen.render(
        json_text, on, "results/a", "results/b", "abc123", META)
