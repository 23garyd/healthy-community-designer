"""Questions and answers on every step of the wizard (decision 0019).

``StepHelper`` answers "what should I pick here, and why?". It is deliberately smaller
than ``DesignAgent``: **one request, no tools, no edits**. Everything it may state comes
from two places: ``GUIDE`` below (what each step does and how the engine works, written by
hand from the code) and a ``state`` dict the plugin reads from the page the moment the
question is asked. So an answer cannot depend on how a tool loop went, and it cannot
change the study.

``state`` is sent with every question, because the user moves sliders between questions.
Headless: no QGIS import.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

from hcd_core.agent.loop import (
    DEFAULT_MODEL,
    USAGE_KEYS,
    AgentError,
    _block_dict,
    _usage_dict,
    make_client,
)

ASK_PROMPT_VERSION = "2026-12-28.1"
#: ends an answer on step 8 when the user asked for a change to the map: the plugin takes
#: the request to step 9, where it is carried out (decision 0020)
HANDOFF = "[[TO STEP 9]]"
#: earlier question/answer pairs sent along, so "and the second one?" works
MAX_HISTORY = 4
#: zones listed in the state; a whole-city search can return hundreds
MAX_ZONES = 60

GUIDE = """\
THE NINE STEPS (the user moves with Back / Next, or the numbers at the top)

1 Choose a city. Only Syracuse, NY has a verified study package in this version; other \
cities are listed but cannot be selected.

2 Study area. The whole city, or a community: census tracts ticked in the list or on the \
map, a ready-made preset, or a boundary layer the user supplies. A community searches in \
seconds; the whole city takes about a minute. Design with AI (step 9) needs a community. \
Scores keep their whole-city meaning in a community.

3 Data sources and accuracy. Read-only. Where each layer comes from and a measured check of \
it. Parks, parcels and buildings are good to a few metres, so zone edges are planning-level \
(about ±5 m) and a site needs checking on the ground or against a survey before acting.

4 Suitability. A layer scoring land from 0 (unsuitable) to 1 (very suitable), and a \
threshold: only land scoring at or above it can become part of a zone. A lower threshold \
gives more and larger zones of lower average score; a higher one gives fewer, better ones. \
The score only describes places. It does not check whether the land can be had: that is \
step 5. The sample layer is a PLACEHOLDER (0.55 × residents within 400 m who have no park \
of 0.5 ha or more within 400 m, 0.25 × need: poverty and no vehicle, 0.20 × building \
density) until the project's real scoring layer replaces it.

5 Eligible land. Which parcels may be used. Zoning districts can be unticked. "Acquirable \
only" keeps vacant land and unbuilt public land, and leaves out housing, built lots and \
existing parks. "Publicly owned only" is stricter: no purchase from a private owner is \
needed, but there is much less of it. "Exclude existing parks" stops the search proposing \
land that is already a park. A zoning district being ticked does not mean a park is \
legally allowed there; the city's ordinance decides that.

6 Zone rules and target. Every zone must pass all the rules:
- Minimum zone size: smaller zones are rejected. 0.2 ha is about a pocket park; 0.5 ha is \
the size this project counts as a full park in its scoring.
- Minimum width: rejects long strips.
- Building setback / Road setback: distance kept from buildings, and from the street's \
right-of-way line (not its centreline). Larger setbacks trim every zone, so some then fall \
under the minimum size.
- Edge smoothing: removes thin necks and slivers, up to twice this distance wide.
- Minimum compactness: 1 is a circle, a square is about 0.79, a long or ragged shape is \
near 0. Raising it removes odd shapes.
Target: "Every valid zone" proposes all that pass. With a target (hectares or percent), \
zones are taken in rank order until it is reached; the rest that pass become backups.

7 Search. Shows the settings and runs the search. Results depend only on the settings, so \
the same settings give the same zones.

8 Results, edits and export. Zones are "proposed", "backup" (pass every rule but were not \
needed for the target) or "rejected" (failed at least one rule; the reasons are listed). \
Valid zones are numbered in rank order: highest suitability score first, then larger area. \
Rank does NOT consider ownership, number of parcels, or distance to an existing park, so \
those are what the user should weigh. Rejected zones are hidden until "Show rejected zones" \
is ticked. Clicking a zone or a row selects it and shows its parcels. Before / After hides \
or shows the zones on the map. Export writes a GeoPackage with the zones and a .json with \
the settings.

9 Design with AI. A separate chat that changes the map. It reshapes zones and parks directly \
(move a side or corner, resize to an area, straighten, add or drop a lot, split in two), with \
Undo. It also proposes new parks, expansions, merges and other search settings, which the \
user applies or rejects.
"""

ASK_PROMPT = f"""\
You answer questions inside Healthy Community Designer, a QGIS plugin that helps planners \
find land for new parks. The user is on one step of a nine-step wizard, is often a \
beginner, and needs help thinking a choice through. You only answer: you cannot change a \
setting, run a search, or edit the map.

{GUIDE}
HOW TO ANSWER
- Each question arrives with a STATE block: what is on the user's screen right now. It is \
current; anything about the state in earlier messages may be out of date.
- Use only the guide above and the STATE for facts about this tool and this place. Never \
invent a number, zone, address or rule. If the answer needs something neither one holds, \
say what is missing and where the user can find it.
- Never predict an exact result of a change ("you would get 6 zones"). Say which way it \
moves things and why, then how to check: change it and search again, or on step 9 ask "what \
would … change?", which tries it without changing anything.
- When the user has to choose, recommend one option for their situation and give the main \
reason and the main tradeoff. If it depends on a goal they have not said, say which choice \
goes with which goal. Do not just list the options.
- For "which zone" or "is this a good site", compare real values from the STATE: score, \
area, public parcels out of all parcels, number of parcels, distance to an existing park, \
shape. Name zones by id and address. If a zone is selected and the user says "this", they \
mean that one.
- For a rejected zone, name the rule it failed, its value and the limit, then what would \
make it pass and what that costs.
- If they ask you to change a setting, say which control on which step does it.
- If on step 8 they ask for a change to the map itself (reshape, resize, split or merge a \
zone, make a park), do not explain how: reply with one short sentence saying you are taking it \
to Design with AI, then {HANDOFF} on its own line. Only for a request to do it, never for a \
question about it. On other steps say that step 9 does this after a search.
- Say plainly when a result rests on the placeholder suitability layer, if that matters to \
the answer. Say it once.
- Questions about law, purchase or whether a site can really be built on: say what the data \
shows and that the city or a survey has to confirm it.
- If a question has nothing to do with this tool or planning parks, say so in one sentence.

STYLE
Lead with the answer. At most about 110 words: the panel is narrow. Plain words; explain a \
technical term the first time. Short paragraphs or up to four bullets; no tables, no \
headings. Hectares with 2 decimals, metres without.
"""

#: questions offered on each step: the ones where the user has a choice to make
SUGGESTIONS: dict[str, tuple[str, ...]] = {
    "city": ("What will this tool do, step by step?",
             "What do I need to have ready?"),
    "area": ("Should I pick the whole city or a community?",
             "How do I choose which census tracts to include?"),
    "data": ("Can I trust these layers for picking a site?",
             "What does ±5 m mean for my results?"),
    "suit": ("What does the threshold do, and what should I set?",
             "Where does this suitability score come from?"),
    "land": ("Which zoning districts should I leave out?",
             "Should I limit the search to public land?"),
    "rules": ("Which of these rules matter most here?",
              "What minimum zone size should I use?",
              "Should I set a target or take every zone?"),
    "search": ("Do these settings make sense together?",
               "What should I change if I get too few zones?"),
    "review": ("Which zone should I look at first, and why?",
               "Why were zones rejected, and can I fix that?",
               "What should I check before I export?"),
}


def suggestions(step: str, state: dict | None = None) -> tuple[str, ...]:
    """Questions for a step. On the results page they follow what is selected."""
    state = state or {}
    if step == "review":
        if not state.get("zones") and not state.get("results"):
            return ()
        sel = state.get("selected_zone") or {}
        zid = sel.get("id")
        if zid and sel.get("status") == "rejected":
            return (f"Why was {zid} rejected, and what would make it pass?",
                    *SUGGESTIONS["review"][:1], SUGGESTIONS["review"][2])
        if zid:
            return (f"Is {zid} a good site for a park? What are the tradeoffs?",
                    f"How does {zid} compare with the other top zones?",
                    SUGGESTIONS["review"][2])
    return SUGGESTIONS.get(step, ())


@dataclass
class Answer:
    text: str
    step: str
    truncated: bool = False
    handoff: bool = False           # a request for step 9 to carry out
    usage: dict = field(default_factory=dict)
    seconds: float = 0.0


def trim_zones(zones: list[dict], limit: int = MAX_ZONES) -> tuple[list[dict], str | None]:
    """The zones worth sending, and a note when some were left out."""
    if len(zones) <= limit:
        return zones, None
    valid = [z for z in zones if z.get("status") != "rejected"]
    rej = [z for z in zones if z.get("status") == "rejected"]
    n_valid = min(len(valid), limit - min(len(rej), limit // 3))
    out = valid[:n_valid] + rej[:limit - n_valid]
    return out, (f"{len(out)} of {len(zones)} zones listed: the {n_valid} highest-ranked that "
                 f"pass and the {len(out) - n_valid} largest rejected. Totals in 'results' "
                 "cover all of them.")


class StepHelper:
    """Answers questions about one step at a time. ``ask`` is synchronous and touches no
    QGIS object, so the plugin runs it in a ``QgsTask``."""

    def __init__(self, *, client=None, model: str = DEFAULT_MODEL, max_tokens: int = 1500,
                 log_path: str | None = None):
        self.client = client
        self.model = model
        self.max_tokens = max_tokens
        self.log_path = log_path
        self.usage = dict.fromkeys(USAGE_KEYS, 0)
        self.n_requests = 0
        #: step → [(question, answer), …]; each step keeps its own thread
        self.history: dict[str, list[tuple[str, str]]] = {}

    def forget(self, step: str | None = None) -> None:
        """Drop the thread of one step (its results changed), or of all."""
        if step is None:
            self.history.clear()
        else:
            self.history.pop(step, None)

    def remember(self, step: str, question: str, answer: str) -> None:
        """Add an exchange to the step's thread. The caller does this once the answer is
        on screen, so a stopped question leaves no trace in later ones."""
        if answer:
            self.history.setdefault(step, []).append((question, answer))

    def messages(self, step: str, question: str, state: dict) -> list[dict]:
        msgs: list[dict] = []
        for q, a in self.history.get(step, [])[-MAX_HISTORY:]:
            msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        body = json.dumps(state, ensure_ascii=False, default=str, separators=(",", ":"))
        msgs.append({"role": "user", "content":
                     f"<STATE>\n{body}\n</STATE>\n\nQuestion: {question}"})
        return msgs

    def ask(self, step: str, question: str, state: dict) -> Answer:
        question = question.strip()
        if not question:
            raise ValueError("empty question")
        if self.client is None:
            self.client = make_client()
        t0 = time.time()
        try:
            resp = self.client.messages.create(
                model=self.model, max_tokens=self.max_tokens,
                system=[{"type": "text", "text": ASK_PROMPT,
                         "cache_control": {"type": "ephemeral"}}],
                messages=self.messages(step, question, state))
        except Exception as e:  # SDK errors vary; keep the message
            self._log({"step": step, "question": question, "error": repr(e)})
            raise AgentError(f"Claude API request failed: {e}") from e
        self.n_requests += 1
        u = _usage_dict(getattr(resp, "usage", None))
        for k in USAGE_KEYS:
            self.usage[k] += u.get(k, 0)
        text = "\n\n".join(b["text"] for b in map(_block_dict, resp.content)
                           if b.get("type") == "text" and b["text"].strip())
        handoff = HANDOFF in text
        text = text.replace(HANDOFF, "").strip()
        out = Answer(text=text, step=step, truncated=resp.stop_reason == "max_tokens",
                     handoff=handoff and step == "review", usage=u, seconds=round(time.time() - t0, 1))
        self._log({"step": step, "question": question, "state": state, "answer": text,
                   "stop": resp.stop_reason, "usage": u, "seconds": out.seconds,
                   "model": self.model, "prompt_version": ASK_PROMPT_VERSION})
        return out

    def _log(self, rec: dict) -> None:
        if not self.log_path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.log_path)), exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 2), **rec}, default=str) + "\n")
