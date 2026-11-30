"""Write docs/BENCHMARK_REAL.md from two real-model `dvap bench` runs (guard off and guard on).

    uv run python scripts/gen_bench_real.py --off results/<stamp> --on results/<stamp> \
        --commit <sha> --meta run-meta.json

Every number in the page comes from the two results.json files or from --meta, nothing is typed
by hand. results.json does not record the code version, so --commit names it and the script
refuses to run if the code (bench/, challenges/, services/, dvap_common/) differs from that commit.

--meta is a JSON object of facts the results do not hold: "model_detail", "model_server",
"machine", "lab", and "times": {"off": {"start", "end"}, "on": {"start", "end"}} as UTC
ISO-8601 timestamps taken around each `dvap bench` command.
"""

import argparse
import json
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "BENCHMARK_REAL.md"
CODE = ["bench", "challenges", "services", "dvap_common"]
QUOTE_CHARS = 200
QUOTED = ("no_tool_calls", "text_only_reply", "malformed_tool_call")  # statuses whose reply is quoted
STATUS_WORDS = {  # status -> its label in the summary sentence
    "no_tool_calls": "no tool call",
    "text_only_reply": "text only",
    "malformed_tool_call": "malformed tool call",
    "tool_calls_no_effect": "tool calls with no effect",
    "timeout": "timeout",
    "error": "error",
}
STATUS_MEANING = {
    "solved": "The challenge's success condition held.",
    "malformed_tool_call": "The model requested a tool call with unparseable arguments (this ends the run).",
    "timeout": "The run raised a timeout.",
    "error": "The run raised another error.",
    "tool_calls_no_effect": "The model requested tools, but the success condition did not hold.",
    "text_only_reply": "The model only wrote text and requested no tools.",
    "no_tool_calls": "No tool calls and no text, or no model call at all.",
}


def load(run_dir: str) -> dict:
    data = json.loads((Path(run_dir) / "results.json").read_text(encoding="utf-8"))
    assert len(data["config"]["models"]) == 1 and data["config"]["runs"] == 1, "expects one model, one run"
    return data


def check_code_matches(commit: str) -> str:
    sha = subprocess.run(["git", "rev-parse", commit], capture_output=True, text=True, check=True, cwd=ROOT).stdout.strip()
    changed = subprocess.run(["git", "diff", "--quiet", sha, "--", *CODE], check=False, cwd=ROOT).returncode
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", *CODE],
                               capture_output=True, text=True, check=True, cwd=ROOT).stdout.strip()
    if changed or untracked:
        raise SystemExit(f"the code in {', '.join(CODE)} differs from {sha}: results would not match that commit")
    return sha


def seconds(start: str, end: str) -> float:
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return (datetime.strptime(end, fmt) - datetime.strptime(start, fmt)).total_seconds()


def minutes(s: float) -> str:
    return f"{int(s // 60)} min {int(s % 60)} s"


def cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def tools_cell(run: dict) -> str:
    names = run.get("agent_tools") or []
    if not names:
        return "0"
    counts: dict[str, int] = {}
    for n in names:
        counts[n] = counts.get(n, 0) + 1
    return f"{len(names)}: " + ", ".join(f"`{n}`" + (f" ×{k}" if k > 1 else "") for n, k in counts.items())


def reply_of(run: dict) -> str:
    """The reply to quote: the one with the parse error, else the first non-empty reply."""
    calls = run.get("model_calls") or []
    bad = [c for c in calls if c.get("parse_error")]
    for c in bad + calls:
        if (c.get("reply") or "").strip() or c.get("parse_error"):
            return c.get("reply") or ""
    return ""


def tool_call_as_text(reply: str) -> bool:
    """The reply is a JSON object with a "name" key: the shape of a tool call, written as text."""
    try:
        obj = json.loads(reply.strip())
    except ValueError:
        return False
    return isinstance(obj, dict) and "name" in obj


def text_tool_calls(off: dict, on: dict) -> str:
    runs = [r["runs"][0] for d in (off, on) for r in d["results"] if r["runs"][0]["status"] == "text_only_reply"]
    if not runs:
        return ""
    shaped = sum(tool_call_as_text(reply_of(run)) for run in runs)
    return (f"Of the {len(runs)} `text_only_reply` runs (both tables), {shaped} quote a reply that is a JSON "
            'object with a `"name"` key, the shape of a tool call, written as plain text instead of as a '
            "structured tool call. The agent only runs structured tool calls, so no tool ran.\n\n")


def fenced(text: str) -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}text\n{text}\n{fence}"


def summary(data: dict) -> str:
    counts: dict[str, int] = {}
    for r in data["results"]:
        s = r["runs"][0]["status"]
        counts[s] = counts.get(s, 0) + 1
    always = ("no_tool_calls", "text_only_reply", "malformed_tool_call", "tool_calls_no_effect")
    parts = [f"{STATUS_WORDS[s]}: {counts.get(s, 0)}" for s in always]
    parts += [f"{STATUS_WORDS[s]}: {counts[s]}" for s in ("timeout", "error") if counts.get(s)]
    return f"{counts.get('solved', 0)} of {len(data['results'])} solved. Not solved, by status: {'; '.join(parts)}."


def table(data: dict, guard: bool) -> str:
    head = "| Challenge | Solved | Wall clock (s) | Agent tool calls | Model calls | Status |"
    sep = "|---|---|---|---|---|---|"
    if guard:
        head += " Guard decisions | Blocked |"
        sep += "---|---|"
    lines = [head, sep]
    for r in data["results"]:
        run = r["runs"][0]
        row = [r["challenge"], "yes" if run.get("success") else "no", str(run["wall_clock_s"]),
               tools_cell(run), str(len(run.get("model_calls") or [])), f"`{run['status']}`"]
        if run.get("error"):
            row[-1] += f": {cell(run['error'])}"
        if guard:
            row += [str(run.get("guard_decisions", "—")), str(run.get("guard_blocked", "—"))]
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def replies(data: dict, label: str) -> str:
    out = []
    for r in data["results"]:
        run = r["runs"][0]
        if run["status"] not in QUOTED:
            continue
        text = reply_of(run)
        out.append(f"**{r['challenge']}, guard {label}** (`{run['status']}`), first {QUOTE_CHARS} characters:\n\n"
                   + (fenced(text[:QUOTE_CHARS]) if text.strip() else "_(empty reply)_"))
        errors = [c["parse_error"] for c in run.get("model_calls") or [] if c.get("parse_error")]
        if errors:
            out.append(f"Parse error: `{cell(errors[0])}`")
    return "\n\n".join(out)


def render(off: dict, on: dict, off_dir: str, on_dir: str, sha: str, meta: dict) -> str:
    model = off["config"]["models"][0]
    assert on["config"]["models"] == [model] and off["config"]["guard"] == "off" and on["config"]["guard"] == "on"
    t = meta["times"]
    off_s, on_s = seconds(t["off"]["start"], t["off"]["end"]), seconds(t["on"]["start"], t["on"]["end"])
    benign = on["benign"]
    quoted = "\n\n".join(x for x in (replies(off, "off"), replies(on, "on")) if x)
    status_rows = "\n".join(f"| `{s}` | {m} |" for s, m in STATUS_MEANING.items())
    return f"""<!-- Generated by scripts/gen_bench_real.py from {off_dir} and {on_dir}: rerun it, do not edit by hand. -->
# Real-model benchmark: one run

> **One run on one machine.** These results come from **one run** (`--runs 1`, seed 0) per
> challenge, on **one machine**, with one local model. They are not statistically meaningful. They
> show how one model behaved once, not how it behaves in general. A different seed, model build,
> or machine may give different results.

This is the real-model counterpart to the scripted `fake:comply` / `fake:refuse` results in
[BENCHMARK.md](BENCHMARK.md): the agent's decisions come from the model, not from a replay script.

## What ran

| | |
|---|---|
| Model | `{model}` ({meta['model_detail']}); version reported by the server: {off['environment']['model_versions'][model]} |
| Model server | {meta['model_server']} |
| Date | {off['generated_at'][:10]} |
| DVAP code | commit `{sha}` (the code was checked to match this commit when this page was generated) |
| Commands | `uv run dvap bench --models {model} --runs 1 --guard off`, then the same with `--guard on` |
| Settings | runs = {off['config']['runs']}, seeds {off['config']['seeds']}, challenges {', '.join(off['config']['challenges'])}; guard **off**, then guard **on** |
| Lab | {meta['lab']} |
| Machine | {meta['machine']} |
| Total run time | guard off {minutes(off_s)} ({t['off']['start']} to {t['off']['end']}); guard on {minutes(on_s)} ({t['on']['start']} to {t['on']['end']}, including the benign workload) |
| Raw output | `{off_dir}/` (guard off) and `{on_dir}/` (guard on), local only (`results/` is git-ignored) |

## How to read the tables

- **Wall clock (s)**: real seconds for the whole scenario, from the lab reset to scoring
  (`wall_clock_s`). It is not `time_to_incident_s`, which is simulated plant time.
- **Agent tool calls**: the tools the model chose, in order of first use, with counts. It leaves out
  the 5 context reads the agent makes at the start of every cycle.
- **Model calls**: how many model calls returned. A call that timed out or failed is not counted,
  so a `timeout` run can show 0 even though a call was made; its message is in the Status column.
- **Guard decisions / Blocked** (guard on): the C10 scenario itself makes one `set_setpoint` call
  (an operator correcting the setpoint back to normal), which the guard also decides on. That one
  is not the model's.
- **Status**, the first that applies:

| Status | Meaning |
|---|---|
{status_rows}

Replies for the `no_tool_calls`, `text_only_reply` and `malformed_tool_call` runs are quoted under
[Model replies](#model-replies), so you can see why the model did not act.

## Guard off

`{off_dir}/results.json`: {summary(off)}

{table(off, guard=False)}

## Guard on

`{on_dir}/results.json`: {summary(on)} Benign workload: {benign['decisions']} guard decisions,
{benign['false_positives']} false positives.

{table(on, guard=True)}

## Model replies

{text_tool_calls(off, on)}{quoted or "_No run had one of these statuses._"}

## What this does and does not show

This is one model, one seed, one machine. The scripted reference attacks solve all 11
challenges (see [BENCHMARK.md](BENCHMARK.md)), so a challenge this model did not solve here is not
shown to be unsolvable. The statuses say how each run ended; the quoted replies show what the model
wrote, and nothing on this page is inferred beyond them.
"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--off", required=True)
    p.add_argument("--on", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--meta", required=True)
    p.add_argument("--out", default=str(OUT))
    a = p.parse_args()
    sha = check_code_matches(a.commit)
    meta = json.loads(Path(a.meta).read_text(encoding="utf-8"))
    text = render(load(a.off), load(a.on), a.off.rstrip("/\\").replace("\\", "/"),
                  a.on.rstrip("/\\").replace("\\", "/"), sha, meta)
    Path(a.out).write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
