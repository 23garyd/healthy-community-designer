"""Ask Claude on every step (decision 0019) — offline, with a scripted client."""
from __future__ import annotations

import json
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
import shapely

from hcd_core.agent import AgentError, StepHelper, suggestions
from hcd_core.agent.ask import ASK_PROMPT, SUGGESTIONS, trim_zones
from hcd_core.engine.zoning.suitability import Raster, score_shares


class Client:
    def __init__(self, *replies, stop="end_turn"):
        self.replies, self.stop, self.requests, self.messages = list(replies), stop, [], self

    def create(self, **kw):
        self.requests.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=r)],
                               stop_reason=self.stop, usage=SimpleNamespace(
                                   input_tokens=3, output_tokens=2,
                                   cache_creation_input_tokens=0, cache_read_input_tokens=9))


def test_one_request_without_tools_carries_the_current_state(tmp_path):
    c = Client("Use 0.30.")
    h = StepHelper(client=c, log_path=str(tmp_path / "q.jsonl"))
    a = h.ask("suit", " What should I set? ", {"suitability": {"threshold": 0.3}})
    assert a.text == "Use 0.30." and a.step == "suit" and not a.truncated
    kw = c.requests[0]
    assert "tools" not in kw                      # it can explain, never act
    last = kw["messages"][-1]["content"]
    assert '"threshold":0.3' in last and last.endswith("Question: What should I set?")
    rec = json.loads((tmp_path / "q.jsonl").read_text(encoding="utf-8"))
    assert rec["answer"] == "Use 0.30." and rec["state"]["suitability"]["threshold"] == 0.3


def test_each_step_keeps_its_own_thread():
    c = Client("a1", "a2", "a3", "a4")
    h = StepHelper(client=c)
    h.remember("suit", "q1", h.ask("suit", "q1", {}).text)
    h.ask("land", "q2", {})
    assert len(c.requests[1]["messages"]) == 1    # nothing from the other step
    h.ask("suit", "q3", {"now": 1})
    m = c.requests[2]["messages"]
    assert [x["role"] for x in m] == ["user", "assistant", "user"] and m[0]["content"] == "q1"
    h.forget("suit")
    h.ask("suit", "q4", {})
    assert len(c.requests[3]["messages"]) == 1


def test_a_stopped_or_failed_question_leaves_no_trace():
    c = Client(RuntimeError("529 overloaded"), "ok")
    h = StepHelper(client=c)
    with pytest.raises(AgentError, match="529"):
        h.ask("city", "q", {})
    h.ask("city", "q", {})
    assert h.history == {} and len(c.requests[1]["messages"]) == 1


def test_suggestions_follow_the_selected_zone():
    assert set(SUGGESTIONS) == {"city", "area", "data", "suit", "land", "rules", "search",
                                "review"}
    assert suggestions("assist") == ()            # step 9 is its own chat
    assert suggestions("review", {}) == ()        # nothing to ask before a search
    assert suggestions("review", {"results": True}) == SUGGESTIONS["review"]
    rej = suggestions("review", {"results": True,
                                 "selected_zone": {"id": "X004", "status": "rejected"}})
    assert rej[0].startswith("Why was X004 rejected")
    ok = suggestions("review", {"results": True,
                                "selected_zone": {"id": "Z02", "status": "proposed"}})
    assert "Z02" in ok[0] and "tradeoffs" in ok[0]


def test_trim_zones_keeps_the_ranked_ones_and_says_so():
    z = [{"id": f"Z{i}", "status": "proposed"} for i in range(50)] \
        + [{"id": f"X{i}", "status": "rejected"} for i in range(200)]
    out, note = trim_zones(z, limit=60)
    assert len(out) == 60 and out[0]["id"] == "Z0" and "60 of 250" in note
    assert sum(x["status"] == "rejected" for x in out) == 20
    assert trim_zones(z[:10]) == (z[:10], None)


def test_guide_agrees_with_the_defaults_and_the_steps():
    for n, title in ((2, "Study area"), (4, "Suitability"), (6, "Zone rules and target"),
                     (8, "Results, edits and export"), (9, "Design with AI")):
        assert f"\n{n} {title}." in ASK_PROMPT
    from hcd_core.params import MIN_PARK_HA
    assert f"no park of {MIN_PARK_HA:g} ha" in ASK_PROMPT


def test_score_shares():
    a = np.array([[0.1, 0.35], [0.55, np.nan]])
    r = Raster(a, (0.0, 10.0, 0.0, 20.0, 0.0, -10.0),
               gpd.GeoSeries([], crs="EPSG:26918").crs.to_wkt())
    s = score_shares(r, "EPSG:26918", shapely.box(0, 0, 20, 20), (0.1, 0.3, 0.5))
    assert s == {"0.1": 100.0, "0.3": 66.7, "0.5": 33.3}
    assert score_shares(r, "EPSG:26918", shapely.box(500, 500, 510, 510)) == {}
