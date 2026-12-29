"""The tool-use loop between the planner, Claude and the design workspace (decision 0014).

A hand-written loop, not the SDK's tool runner, because the person has to be able to
step in between rounds: ``ask_user`` pauses the loop until they answer, and proposals are
applied only through :meth:`DesignAgent.confirm`, which the UI calls. The model has no
tool that applies anything.

``send()`` is synchronous and touches no QGIS objects, so the plugin runs it inside a
``QgsTask`` and applies confirmed proposals to map layers on the GUI thread. Inside QGIS
the *tools* do not run on that worker: ``tool_executor`` hands each one to the GUI thread,
so only the network request happens in the background. pyproj keeps its PROJ context in
a Python thread-local, and QGIS's pooled task threads get a fresh Python thread state for
every task; creating CRS objects there crashed QGIS (EXC_BAD_ACCESS in libproj, 0015).
"""
from __future__ import annotations

import copy
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hcd_core.agent.prompts import PROMPT_VERSION, SYSTEM_PROMPT
from hcd_core.agent.tools import EDIT_TOOLS, PAUSE_TOOLS, PROPOSE_TOOLS, TOOLS, ToolRunner
from hcd_core.agent.workspace import DesignWorkspace

DEFAULT_MODEL = "claude-sonnet-5-5"
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens",
              "cache_read_input_tokens")


class AgentError(RuntimeError):
    pass


def make_client(api_key: str | None = None, **kw):
    """An ``anthropic.Anthropic`` client. The key comes from the argument or the
    ``ANTHROPIC_API_KEY`` environment variable — never from a file in the repo."""
    try:
        import anthropic
    except ImportError as e:  # pragma: no cover — depends on the environment
        raise AgentError("the 'anthropic' package is not installed in this Python "
                         "(in QGIS: Plugins ▸ Healthy Community Designer ▸ Set up Python "
                         "packages…)") from e
    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise AgentError("no Claude API key: set ANTHROPIC_API_KEY (QGIS: Settings ▸ "
                         "Options ▸ System ▸ Environment) or pass api_key")
    return anthropic.Anthropic(api_key=key, **kw)


@dataclass
class TurnResult:
    """What one ``send()`` produced, for the UI."""
    text: str
    stop_reason: str
    question: dict | None = None          # set when the model called ask_user
    plan: dict | None = None              # set when the model called submit_plan
    new_proposals: list[str] = field(default_factory=list)
    edits: list[str] = field(default_factory=list)   # shape edits now in the design (0020)
    tool_calls: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    seconds: float = 0.0

    @property
    def waiting_for_user(self) -> bool:
        return self.question is not None or self.plan is not None


def _block_dict(b) -> dict:
    t = getattr(b, "type", None) or b.get("type")
    g = (lambda k: getattr(b, k)) if not isinstance(b, dict) else b.get
    if t == "text":
        return {"type": "text", "text": g("text")}
    if t == "tool_use":
        return {"type": "tool_use", "id": g("id"), "name": g("name"), "input": g("input")}
    if t == "thinking":
        return {"type": "thinking", "thinking": g("thinking"), "signature": g("signature")}
    if t == "redacted_thinking":
        return {"type": "redacted_thinking", "data": g("data")}
    return b.model_dump() if hasattr(b, "model_dump") else dict(b)


def _usage_dict(u) -> dict:
    if u is None:
        return {}
    return {k: int(getattr(u, k, 0) or 0) for k in USAGE_KEYS}


class DesignAgent:
    def __init__(self, ws: DesignWorkspace, *, client=None, model: str = DEFAULT_MODEL,
                 max_tool_rounds: int = 16, max_tokens: int = 2048,
                 log_path: str | None = None,
                 on_event: Callable[[str, dict], None] | None = None,
                 request_kwargs: dict | None = None,
                 tool_executor: Callable[[Callable[[], Any]], Any] | None = None):
        self.ws = ws
        self.tools = ToolRunner(ws)
        self.client = client
        self.model = model
        self.max_tool_rounds = max_tool_rounds
        self.max_tokens = max_tokens
        self.log_path = log_path
        self.on_event = on_event
        self.request_kwargs = request_kwargs or {}
        #: runs ``fn()`` for each tool call and returns its result; None = here
        self.tool_executor = tool_executor
        self.messages: list[dict] = []
        self.usage = dict.fromkeys(USAGE_KEYS, 0)
        self.n_requests = 0
        self._carry: list[dict] = []          # tool results to send with the next message
        self._ask_ids: list[str] = []         # ask_user calls awaiting an answer
        self._notes: list[str] = []           # what the person did in the UI meanwhile
        self._log("session", {"model": model, "prompt_version": PROMPT_VERSION,
                              "study_area": ws.area.label, "tools": [t["name"] for t in TOOLS]})

    # ----------------------------------------------------------------- person
    def confirm(self, apply_ids: list[str], reject_ids: list[str] = (), *,
                zones=None) -> list[str]:
        """The person applies some proposals and rejects others (called by the UI).

        A search-settings proposal re-runs the zone search; the plugin passes the re-run
        results as ``zones`` so the map layer and the workspace agree."""
        props = self.ws.proposals
        settings = [i for i in apply_ids if i in props and props[i].action == "search_settings"
                    and props[i].status == "pending"]
        if len(settings) > 1:
            raise ValueError("apply one search-settings proposal at a time")
        done = self.ws.apply([i for i in apply_ids if i not in settings])
        restored = []
        for pid in reject_ids:
            if pid in props and props[pid].status == "pending":
                before = {k: q.status for k, q in props.items()}
                self.ws.withdraw(pid)
                restored += [k for k, q in props.items()
                             if before[k] == "superseded" and q.status != "superseded"]
        parts = []
        if done:
            parts.append(f"applied {', '.join(done)}")
            replaced = [props[i].revises for i in done if props[i].revises]
            if replaced:
                parts.append(f"so {', '.join(replaced)} {'is' if len(replaced) == 1 else 'are'}"
                             " replaced by the revision")
        if reject_ids:
            parts.append(f"rejected {', '.join(reject_ids)}")
            if restored:
                parts.append(f"so {', '.join(restored)} (which the rejected revision had "
                             "replaced) is pending again")
        note = ("[The planner " + " and ".join(parts) + " in the plugin.") if parts else ""
        if settings:
            sid = settings[0]
            before = self.ws.zone_summary()
            out = self.ws.apply_settings(sid, zones=zones)
            done.append(sid)
            ch = ", ".join(f"{k} {props[sid].params['before'][k]:g} → {v:g}"
                           for k, v in out["changes"].items())
            z = out["zones"]
            msg = (f"applied search settings {sid} ({ch}). The zone search was re-run: "
                   f"{before['n_valid_zones']} → {z['n_valid_zones']} valid zones "
                   f"({before['valid_zone_ha']} → {z['valid_zone_ha']} ha). Zone ids have "
                   "changed: call list_candidate_zones before using any zone id")
            if out["rechecked_changed"]:
                msg += (". Re-checked under the new rules, these pending proposals changed "
                        f"pass/fail: {', '.join(out['rechecked_changed'])}")
            note = (note + " " if note else "[") + "The planner " + msg + "."
        if note:
            self._notes.append(note + "]")
        self._log("confirm", {"applied": done, "rejected": list(reject_ids)})
        return done

    def undo(self, ids: list[str]) -> list[str]:
        """The person undoes applied proposals (called by the UI): each goes back to
        pending, and what it replaced comes back."""
        done, back, edits = [], [], []
        for pid in ids:
            if pid in self.ws.proposals and self.ws.proposals[pid].status == "applied":
                p = self.ws.proposals[pid]
                back += self.ws.unapply(pid)
                if "edits" in p.params:            # taken back altogether, with its parts
                    edits += [i for i in p.params.get("group", [pid]) if i not in edits]
                else:
                    done.append(pid)
        said = []
        if done:
            said.append(f"undid {', '.join(done)}; "
                        f"{'it is' if len(done) == 1 else 'they are'} pending again")
        if edits:
            said.append(f"took back the shape edit {', '.join(edits)}")
        if said:
            note = f"[The planner {' and '.join(said)} in the plugin"
            if back:
                note += (f"; {', '.join(back)}, which it had replaced, "
                         f"{'is' if len(back) == 1 else 'are'} back as before")
            self._notes.append(note + ".]")
        done += edits
        self._log("undo", {"undone": done, "restored": back})
        return done

    def tell(self, note: str) -> None:
        """Something about the screen the model should know with the next message."""
        self._notes.append(f"[{note}]")

    def send(self, text: str) -> TurnResult:
        """One user message → model and tools until the model ends its turn, asks the
        user, or hits the round limit."""
        if self.client is None:
            self.client = make_client()
        t0 = time.time()
        content: list[dict] = list(self._carry)
        self._carry = []
        answered = bool(self._ask_ids)
        for i, tid in enumerate(self._ask_ids):
            content.append({"type": "tool_result", "tool_use_id": tid,
                            "content": f"The user answered: {text}" if i == 0 else
                            "(answered above)"})
        self._ask_ids = []
        content += [{"type": "text", "text": n} for n in self._notes]
        self._notes = []
        if not answered:
            content.append({"type": "text", "text": text})
        self.messages.append({"role": "user", "content": content})
        self.tools.plan = self.tools.question = None

        result = TurnResult(text="", stop_reason="")
        texts: list[str] = []
        before = {k: self.usage[k] for k in USAGE_KEYS}
        for rnd in range(self.max_tool_rounds + 1):
            resp = self._create()
            blocks = [_block_dict(b) for b in resp.content]
            self.messages.append({"role": "assistant", "content": blocks})
            texts += [b["text"] for b in blocks if b["type"] == "text" and b["text"].strip()]
            result.stop_reason = resp.stop_reason
            uses = [b for b in blocks if b["type"] == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                break
            results, asked = [], []
            for u in uses:
                results.append(self._run_tool(u, result))
                if u["name"] in PAUSE_TOOLS:
                    asked.append(u["id"])
            if asked:
                # answer arrives with the next send(); the other results ride along
                self._carry = [r for r in results if r["tool_use_id"] not in asked]
                self._ask_ids = asked
                result.stop_reason = "ask_user"
                break
            if rnd == self.max_tool_rounds:
                self._carry = results
                result.stop_reason = "max_tool_rounds"
                break
            self.messages.append({"role": "user", "content": results})

        result.text = "\n\n".join(texts)
        result.question = self.tools.question
        result.plan = self.tools.plan
        result.usage = {k: self.usage[k] - before[k] for k in USAGE_KEYS}
        result.seconds = round(time.time() - t0, 1)
        self._log("turn", {"user": text, "text": result.text, "stop": result.stop_reason,
                           "question": result.question, "plan": result.plan,
                           "new_proposals": result.new_proposals, "usage": result.usage,
                           "seconds": result.seconds})
        return result

    # ----------------------------------------------------------------- internals
    def _create(self):
        msgs = copy.deepcopy(self.messages)
        last = msgs[-1]["content"]
        if last:
            last[-1]["cache_control"] = {"type": "ephemeral"}   # cache the conversation
        kw = {"model": self.model, "max_tokens": self.max_tokens, "tools": TOOLS,
              "messages": msgs,
              "system": [{"type": "text", "text": SYSTEM_PROMPT,
                          "cache_control": {"type": "ephemeral"}}]}
        kw.update(self.request_kwargs)
        self._event("request", {"n": self.n_requests + 1})
        try:
            resp = self.client.messages.create(**kw)
        except Exception as e:  # SDK errors vary; keep the message
            self._log("error", {"error": repr(e)})
            raise AgentError(f"Claude API request failed: {e}") from e
        self.n_requests += 1
        u = _usage_dict(getattr(resp, "usage", None))
        for k in USAGE_KEYS:
            self.usage[k] += u.get(k, 0)
        self._log("response", {"stop": resp.stop_reason, "usage": u,
                               "content": [_block_dict(b) for b in resp.content]})
        return resp

    def _run_tool(self, u: dict, result: TurnResult) -> dict:
        name, args = u["name"], u.get("input") or {}
        self._event("tool_start", {"name": name, "input": args})
        t = time.time()
        n_before = len(self.ws.proposals)
        if self.tool_executor is not None:
            out, is_err = self.tool_executor(lambda: self.tools.run(name, args))
        else:
            out, is_err = self.tools.run(name, args)
        ms = round(1000 * (time.time() - t))
        new = list(self.ws.proposals)[n_before:]
        if name in PROPOSE_TOOLS:
            result.new_proposals += new
        elif name in EDIT_TOOLS:
            result.edits = [i for i in [*result.edits, *new]
                            if self.ws.proposals[i].status == "applied"]
        rec = {"name": name, "input": args, "ok": not is_err, "ms": ms, "new": new}
        if is_err:
            rec["error"] = json.loads(out).get("error")
        result.tool_calls.append(rec)
        self._event("tool_end", rec)
        self._log("tool", {**rec, "output": out})
        block: dict[str, Any] = {"type": "tool_result", "tool_use_id": u["id"], "content": out}
        if is_err:
            block["is_error"] = True
        return block

    def _event(self, kind: str, data: dict) -> None:
        if self.on_event is not None:
            try:
                self.on_event(kind, data)
            except Exception as e:  # noqa: BLE001 — a UI callback must never break the loop
                self._log("event_error", {"kind": kind, "error": repr(e)})

    def _log(self, kind: str, data: dict) -> None:
        if not self.log_path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.log_path)), exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 2), "kind": kind, **data},
                               default=str) + "\n")

    def save_design(self, path: str) -> str:
        """Applied proposals → GeoPackage layer ``design``; pending → ``design_pending``.
        Beside it: ``_qgis.py``, a QGIS Processing script that rebuilds every applied
        proposal from ``_inputs.gpkg`` (decision 0015), and ``_replay.py``, the hcd_core
        calls of the session."""
        d = self.ws.design_layer(("applied",))
        p = self.ws.design_layer(("pending",))
        if len(d):
            d.to_file(path, layer="design", driver="GPKG")
        if len(p):
            p.to_file(path, layer="design_pending", driver="GPKG")
        stem = os.path.splitext(path)[0]
        with open(stem + "_replay.py", "w", encoding="utf-8") as f:
            f.write(self.ws.replay_script())
        applied = [i for i, q in self.ws.proposals.items()
                   if q.status == "applied" and q.geometry is not None]
        if applied:
            inputs = self.ws.export_script_inputs(applied, stem + "_inputs.gpkg")
            with open(stem + "_qgis.py", "w", encoding="utf-8") as f:
                f.write(self.ws.design_script(applied, inputs))
        return path
