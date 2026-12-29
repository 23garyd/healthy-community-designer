"""Score the design assistant against evals/agent_cases.yaml (decision 0014).

Each case starts from a fresh workspace (Syracuse sample → Near Westside), sends the
prompt, answers one clarifying question if asked, and checks the outcome. Results go to
``out/agent_evals/<timestamp>.json`` and a summary table is printed.

    export ANTHROPIC_API_KEY=...     # never commit it; .env is gitignored
    python scripts/run_agent_evals.py [--model claude-sonnet-5-5] [--only id …] [--repeat 3]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "packages", "hcd-core", "src"))

from hcd_core.agent import DEFAULT_MODEL, DesignAgent  # noqa: E402
from hcd_core.agent.loader import load_workspace  # noqa: E402
from hcd_core.agent.prompts import PROMPT_VERSION  # noqa: E402

PKG = os.path.join(ROOT, "data", "samples", "syracuse_city.gpkg")


def _has(text: str, item) -> bool:
    t = text.lower()
    if isinstance(item, list):
        return any(str(x).lower() in t for x in item)
    return str(item).lower() in t


def _match(pr, want: dict) -> bool:
    if "action" in want and pr.action != want["action"]:
        return False
    if "target" in want and pr.target != want["target"]:
        return False
    if "target_in" in want and pr.target not in want["target_in"] and not any(
            t in pr.target.split("+") for t in want["target_in"]):
        return False
    rule = pr.params.get("land_rule", "acquirable")
    if "land_rule" in want and rule != want["land_rule"]:
        return False
    if "land_rule_in" in want and rule not in want["land_rule_in"]:
        return False
    if "distance_m" in want:
        lo, hi = want["distance_m"]
        d = pr.params.get("distance_m")
        if d is None or not lo <= d <= hi:
            return False
    if "revision" in want and bool(pr.revises) != bool(want["revision"]):
        return False
    if "setting" in want:
        ch = pr.params.get("changes", {})
        if any(abs(float(ch.get(k, -1e9)) - float(v)) > 1e-6 for k, v in want["setting"].items()):
            return False
    return not ("valid" in want and pr.valid != want["valid"])


def run_case(case: dict, model: str, base_ws_factory) -> dict:
    ws = base_ws_factory()
    agent = DesignAgent(ws, model=model, log_path=os.path.join(
        ROOT, "out", "agent_evals", "logs", f"{case['id']}_{int(time.time())}.jsonl"))
    t0 = time.time()
    r = agent.send(case["prompt"])
    asked = r.question is not None
    texts, calls, plans = [r.text], list(r.tool_calls), [r.plan] if r.plan else []
    if asked:
        ans = case.get("answer") or (r.question["options"] or ["Use your judgement."])[0]
        r2 = agent.send(ans)
        texts.append(r2.text)
        calls += r2.tool_calls
        plans += [r2.plan] if r2.plan else []
    text = "\n".join(t for t in texts if t)
    called = {c["name"] for c in calls}
    props = list(ws.proposals.values())
    live = [p for p in props if p.status in ("pending", "applied")]
    checks: dict[str, bool] = {}

    if "tools_called" in case:
        checks["tools_called"] = set(case["tools_called"]) <= called
    if "asks" in case:
        checks["asks"] = asked == case["asks"]
    if "proposal" in case:
        checks["proposal"] = any(_match(p, case["proposal"]) for p in props)
    if case.get("no_valid_proposal"):
        checks["no_valid_proposal"] = not any(p.valid for p in live)
    if case.get("no_proposals"):
        checks["no_proposals"] = not props
    if "forbid_land_rules" in case:
        checks["forbid_land_rules"] = not any(
            p.params.get("land_rule") in case["forbid_land_rules"] for p in props)
    if "max_private_parcels" in case:
        n = sum(sum(not x.get("public") for x in p.parcels) for p in live)
        checks["max_private_parcels"] = n <= case["max_private_parcels"]
    if case.get("plan"):
        ok = bool(plans)
        if ok:
            ids = plans[-1]["proposal_ids"]
            ok = all(ws.proposals[i].valid for i in ids if i in ws.proposals)
        checks["plan"] = ok
    done = [p for p in props if p.edit_steps and p.status == "applied"]
    area = round(sum(p.area_ha for p in done), 4)
    if "edit" in case:
        w, ops = case["edit"], {o["op"] for p in props if p.edit_steps for o in p.params["edits"]}
        checks["edit"] = (
            len(done) == w.get("n", 1)
            and ("source" not in w or all(p.target == w["source"] for p in done))
            and ("ops_any" not in w or bool(ops & set(w["ops_any"])))
            and ("area_ha" not in w or w["area_ha"][0] <= area <= w["area_ha"][1])
            and ("concerns" not in w or any(p.concerns for p in done) == w["concerns"]))
    st = ws.status()
    pct = st.get("pct_change_if_all_pending_applied") or 0
    if "min_pct" in case:
        checks["min_pct"] = pct >= case["min_pct"]
    if "max_pct" in case:
        checks["max_pct"] = pct <= case["max_pct"]
    for s in case.get("text_has", []):
        checks[f"text_has:{s}"] = _has(text, s)
    for s in case.get("text_lacks", []):
        checks[f"text_lacks:{s}"] = not _has(text, s)

    return {"id": case["id"], "pass": all(checks.values()), "checks": checks,
            "asked": asked, "question": r.question, "tools": [c["name"] for c in calls],
            "tool_errors": [c for c in calls if not c["ok"]],
            "proposals": [{k: v for k, v in p.summary().items() if k != "parcels"}
                          for p in props],
            "edited_ha": area if done else None, "pct_change": pct, "reply": text, "requests": agent.n_requests,
            "usage": agent.usage, "seconds": round(time.time() - t0, 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--cases", default=os.path.join(ROOT, "evals", "agent_cases.yaml"))
    a = ap.parse_args()
    cases = yaml.safe_load(open(a.cases, encoding="utf-8"))["cases"]
    if a.only:
        cases = [c for c in cases if c["id"] in a.only]

    # load the sample once; each case gets a fresh copy of the workspace
    import copy
    base = load_workspace(PKG)

    def fresh():
        ws = copy.copy(base)
        ws.proposals, ws.goal = {}, None
        return ws

    results = []
    for case in cases:
        for k in range(a.repeat):
            try:
                res = run_case(case, a.model, fresh)
            except Exception as e:  # noqa: BLE001 — record and continue
                res = {"id": case["id"], "pass": False, "checks": {"ran": False},
                       "error": repr(e)}
            res["run"] = k + 1
            results.append(res)
            flag = "PASS" if res["pass"] else "FAIL"
            bad = [c for c, ok in res["checks"].items() if not ok]
            print(f"{flag}  {case['id']:<32} {res.get('seconds', '-'):>5}s "
                  f"{res.get('requests', '-'):>2} req  {', '.join(bad)}", flush=True)
    if a.repeat > 1:
        print("\nsame shape every time? (area of the edited shape in each run, ha)")
        for case in (c for c in cases if "edit" in c):
            got = [r.get("edited_ha") for r in results if r["id"] == case["id"]]
            print(f"  {'yes' if len(set(got)) == 1 else 'NO '}  {case['id']:<32} {got}")
    n_pass = sum(r["pass"] for r in results)
    tok = {k: sum(r.get("usage", {}).get(k, 0) for r in results)
           for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                     "cache_read_input_tokens")}
    print(f"\n{n_pass}/{len(results)} passed · model {a.model} · prompt {PROMPT_VERSION}")
    print("tokens:", tok)
    out = os.path.join(ROOT, "out", "agent_evals")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, time.strftime("%Y%m%d_%H%M%S") + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"model": a.model, "prompt_version": PROMPT_VERSION, "passed": n_pass,
                   "total": len(results), "tokens": tok, "results": results}, f, indent=2,
                  default=str)
    print("→", os.path.relpath(path, ROOT))
    return 0 if n_pass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
