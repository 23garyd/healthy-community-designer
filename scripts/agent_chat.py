"""Chat with the design assistant in a terminal, outside QGIS (decision 0014).

    export ANTHROPIC_API_KEY=...          # or: set -a; source .env; set +a
    python scripts/agent_chat.py [--community syracuse_near_westside | --city]

Type a request. Commands: /apply A1 A2 · /reject A3 · /plan (apply the last plan) ·
/list · /status · /access · /save [path] · /usage · /quit
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "packages", "hcd-core", "src"))

from hcd_core.agent import DEFAULT_MODEL, DesignAgent  # noqa: E402
from hcd_core.agent.loader import load_workspace  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "data", "samples",
                                                      "syracuse_city.gpkg"))
    ap.add_argument("--community", default="syracuse_near_westside")
    ap.add_argument("--city", action="store_true", help="whole city instead of a community")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    a = ap.parse_args()
    print("Loading the study area and running the zone search…")
    ws = load_workspace(a.package, None if a.city else a.community)
    log = os.path.join(ROOT, "out", "agent_sessions", "chat.jsonl")
    agent = DesignAgent(ws, model=a.model, log_path=log)
    print(f"{ws.area.label}: {len(ws.parks)} parks, "
          f"{0 if ws.zones is None else len(ws.zones)} candidate zones. Log: {log}\n")
    last = None
    while True:
        try:
            line = input("you › ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        cmd, *args = line.split()
        if cmd == "/quit":
            break
        if cmd == "/apply":
            print("applied:", agent.confirm(args))
        elif cmd == "/reject":
            agent.confirm([], args)
            print("rejected:", args)
        elif cmd == "/plan":
            ids = last.plan["proposal_ids"] if last and last.plan else []
            print("applied:", agent.confirm(ids) if ids else "no plan")
        elif cmd == "/list":
            for p in ws.proposals.values():
                print(f"  {p.proposal_id:>4} {p.status:<10} {p.action:<12} {p.target:<14} "
                      f"{p.area_ha:6.3f} ha  {'ok' if p.valid else '; '.join(p.issues)}")
        elif cmd == "/status":
            print(ws.status())
        elif cmd == "/access":
            print(ws.access())
        elif cmd == "/save":
            path = args[0] if args else os.path.join(ROOT, "out", "agent_sessions",
                                                     "design.gpkg")
            print("saved", agent.save_design(path))
        elif cmd == "/usage":
            print(agent.n_requests, "requests", agent.usage)
        else:
            last = agent.send(line)
            tools = ", ".join(t["name"] for t in last.tool_calls)
            print(f"\nclaude › {last.text}\n")
            if last.question:
                print("  ? options:", " / ".join(last.question.get("options") or []))
            if last.plan:
                print("  plan:", ", ".join(last.plan["proposal_ids"]), "→ /plan to apply all")
            print(f"  [{last.seconds}s · tools: {tools or '—'}]\n")


if __name__ == "__main__":
    main()
