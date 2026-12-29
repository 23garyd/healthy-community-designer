"""Score Ask Claude (steps 1–8) against evals/ask_cases.yaml (decision 0019).

One request per case; no QGIS and no sample data needed, because the page states were
saved from the plugin (evals/ask_states.json). Results: ``out/ask_evals/<timestamp>.json``.

    export ANTHROPIC_API_KEY=...
    python scripts/run_ask_evals.py [--only id …] [--repeat 3] [--model …] [--show]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "packages", "hcd-core", "src"))

from hcd_core.agent import DEFAULT_MODEL, StepHelper  # noqa: E402
from hcd_core.agent.ask import ASK_PROMPT, ASK_PROMPT_VERSION  # noqa: E402

NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> list[float]:
    return [float(m.replace(",", "").rstrip(".")) for m in NUM.findall(text)]


def ungrounded(answer: str, *sources: str) -> list[float]:
    """Numbers in the answer that no source holds, allowing for rounding ("0.21 ha" for
    0.209) and for 0.21 ↔ 21%. Whole numbers up to 10 are counts and step numbers."""
    have = {n for s in sources for n in numbers(s)}
    out = []
    for n in numbers(answer):
        if n <= 10 and n == int(n):
            continue
        near = any(abs(n - h) <= 0.005 + 1e-9 or round(h, 1) == n or round(h) == n
                   or abs(n - 100 * h) <= 0.5 for h in have)
        if not near:
            out.append(n)
    return out


def has(text: str, item) -> bool:
    t = text.lower()
    return any(str(x).lower() in t for x in (item if isinstance(item, list) else [item]))


def run_case(case: dict, states: dict, client, model: str) -> dict:
    state = json.loads(json.dumps(states[case["step"]]))
    state.update(case.get("patch") or {})
    if case.get("select"):
        state["selected_zone"] = next(z for z in state["zones"] if z["id"] == case["select"])
    a = StepHelper(client=client, model=model).ask(case["step"], case["question"], state)
    checks = {f"text_has:{s}": has(a.text, s) for s in case.get("text_has", [])}
    checks |= {f"text_lacks:{s}": not has(a.text, s) for s in case.get("text_lacks", [])}
    if "handoff" in case:
        checks["handoff"] = a.handoff == case["handoff"]
    checks["brief"] = (0 < len(a.text.split()) or a.handoff) and len(a.text.split()) <= 160 and not a.truncated
    bad = ungrounded(a.text, json.dumps(state), ASK_PROMPT, case["question"])
    if case.get("grounded", True):
        checks["grounded"] = not bad
    return {"id": case["id"], "pass": all(checks.values()), "checks": checks,
            "answer": a.text, "ungrounded": bad, "seconds": a.seconds, "usage": a.usage}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--show", action="store_true", help="print every answer")
    a = ap.parse_args()
    with open(os.path.join(ROOT, "evals", "ask_cases.yaml"), encoding="utf-8") as f:
        cases = yaml.safe_load(f)["cases"]
    with open(os.path.join(ROOT, "evals", "ask_states.json"), encoding="utf-8") as f:
        states = json.load(f)
    if a.only:
        cases = [c for c in cases if c["id"] in a.only]
    from hcd_core.agent import make_client

    client = make_client()
    results = []
    for case in cases:
        for k in range(a.repeat):
            try:
                r = run_case(case, states, client, a.model)
            except Exception as e:  # noqa: BLE001 — record and continue
                r = {"id": case["id"], "pass": False, "checks": {"ran": False},
                     "error": repr(e)}
            r["run"] = k + 1
            results.append(r)
            bad = [c for c, ok in r["checks"].items() if not ok]
            print(f"{'PASS' if r['pass'] else 'FAIL'}  {case['id']:<26} "
                  f"{r.get('seconds', '-'):>5}s  {', '.join(bad)} "
                  f"{r.get('ungrounded') or r.get('error') or ''}", flush=True)
            if a.show or (bad and "answer" in r):
                print("      " + r.get("answer", "").replace("\n", "\n      "))
    n = sum(r["pass"] for r in results)
    print(f"\n{n}/{len(results)} passed · model {a.model} · prompt {ASK_PROMPT_VERSION}")
    out = os.path.join(ROOT, "out", "ask_evals")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, time.strftime("%Y%m%d_%H%M%S") + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"model": a.model, "prompt_version": ASK_PROMPT_VERSION, "passed": n,
                   "total": len(results), "results": results}, f, indent=2, default=str)
    print("→", os.path.relpath(path, ROOT))
    return 0 if n == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
