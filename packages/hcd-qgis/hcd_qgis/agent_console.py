"""The design-assistant session inside QGIS (decision 0014), and a console entry point.

``AssistantSession`` is shared by the wizard's **Design with AI** page
(``assistant_panel.py``) and the QGIS Python console. The panel passes callbacks; the
console prints.

In the QGIS Python console, with the HCD dock open, a study area chosen and a zone
search run:

    from hcd_qgis.agent_console import start
    hcd = start()                         # key from ANTHROPIC_API_KEY (Settings ▸ Options
                                          #   ▸ System ▸ Environment, then restart QGIS)
    hcd.ask("Expand Skiddy Park by 20 m")
    hcd.answer("the north section")       # if it asked a question
    hcd.apply("A1")                       # you apply — Claude cannot
    hcd.reject("A2")                      # a rejected revision brings its original back
    hcd.undo("A1")                        # an applied proposal goes back to pending
    hcd.apply("A3")                       # a search-settings proposal: the search re-runs
    print(hcd.script("A1"))               # A1 as a QGIS Processing script (decision 0015)
    hcd.run_script("A1")                  # … run it; adds the layer "HCD script · A1 …"
    hcd.status()
    hcd.save()                            # design GeoPackage + _qgis.py + replay script

Requests run in a QgsTask, so QGIS stays responsive; the reply is printed and the map
layers update when it finishes. ``hcd.ask(..., wait=True)`` blocks instead.

Layers (memory, in the study CRS):
  * **HCD proposals** — pending proposals; orange outline, red if the gate fails
  * **HCD design** — applied proposals; save it with ``hcd.save()``
The study package itself is never edited.
"""
from __future__ import annotations

import os
import threading
import time
import traceback

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsMessageLog,
    QgsProject,
    QgsRendererCategory,
    QgsTask,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QCoreApplication, QObject, Qt, QThread, pyqtSignal

from .qgis_io import layer_to_gdf, runs_dir


def _types():
    """Field types: QMetaType on QGIS ≥ 3.38 (required on QGIS 4 / Qt6), QVariant before."""
    if Qgis.versionInt() >= 33800:
        from qgis.PyQt.QtCore import QMetaType

        t = QMetaType.Type
        return t.QString, t.Double, t.Bool
    from qgis.PyQt.QtCore import QVariant

    return QVariant.String, QVariant.Double, QVariant.Bool


_S, _D, _B = _types()
TAG = "HCD assistant"
GROUP = "Healthy Community Designer"
FIELDS = [("proposal_id", _S), ("action", _S), ("target", _S), ("name", _S), ("status", _S),
          ("area_ha", _D), ("valid", _B), ("issues", _S), ("rationale", _S)]
PENDING_STYLE = {
    "true": {"color": "255,152,0,60", "outline_color": "230,81,0,255", "outline_width": "0.8",
             "outline_style": "dash", "label": "Pending proposal"},
    "false": {"color": "229,57,53,60", "outline_color": "183,28,28,255",
              "outline_width": "0.8", "outline_style": "dot",
              "label": "Pending — fails the gate"},
}
APPLIED_STYLE = {
    "true": {"color": "102,187,106,200", "outline_color": "27,94,32,255",
             "outline_width": "0.6", "label": "In the design"},
    "false": {"color": "102,187,106,200", "outline_color": "230,120,0,255",
              "outline_width": "0.9", "label": "In the design, with concerns"},
}
#: the outline before the latest shape edit (decision 0020)
BEFORE_LAYER = "HCD shape before the last edit"
BEFORE_STYLE = {"style": "no", "outline_color": "216,67,21,255", "outline_width": "0.6",
                "outline_style": "dash"}


def _log(msg: str, level=Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(msg, TAG, level)


def _find_dock():
    from qgis.utils import plugins

    for key in ("hcd_qgis", "healthy-community-designer", "hcd"):
        p = plugins.get(key)
        if p is not None and getattr(p, "dock", None) is not None:
            return p.dock
    for p in plugins.values():
        d = getattr(p, "dock", None)
        if d is not None and d.__class__.__name__ == "HcdDock":
            return d
    raise RuntimeError("open the Healthy Community Designer dock first")


def _all_zones(layer):
    """Every zone, including rejected ones the dock may be hiding with a layer filter
    ("Show rejected zones" off): Claude needs those to merge small zones."""
    subset = layer.subsetString()
    try:
        if subset:
            layer.setSubsetString("")
        z = layer_to_gdf(layer)
    finally:
        if subset:
            layer.setSubsetString(subset)
    return z[z.geometry.notna()]


class _GuiCall(QObject):
    """Runs a function on the GUI thread for the worker, and waits for it (decision 0015).

    The assistant's request runs in a ``QgsTask`` so QGIS stays responsive, but its
    tools (GeoPandas, Shapely, pyproj) run here, on the GUI thread. pyproj keeps one PROJ
    context per Python thread state, and QGIS's pooled task threads get a new thread state
    for each task; creating CRS objects on them crashed QGIS inside libproj.

    The worker waits in short steps and gives up if its task is cancelled, so it can never
    deadlock against a GUI thread that is itself waiting for tasks (e.g. on quit)."""

    call = pyqtSignal(object)

    def __init__(self, cancelled=lambda: False):
        super().__init__()
        self.cancelled = cancelled
        self.call.connect(self._run, Qt.ConnectionType.QueuedConnection)

    @staticmethod
    def _run(box: dict) -> None:
        try:
            box["result"] = box["fn"]()
        except BaseException as e:  # noqa: BLE001 — re-raised on the caller's thread
            box["error"] = e
        finally:
            box["done"].set()

    def __call__(self, fn):
        app = QCoreApplication.instance()
        if app is None or QThread.currentThread() == app.thread():
            return fn()                       # already on the GUI thread (console, tests)
        box = {"fn": fn, "done": threading.Event()}
        self.call.emit(box)
        while not box["done"].wait(0.1):
            if self.cancelled():
                raise RuntimeError("stopped while waiting for the map tools")
        if "error" in box:
            raise box["error"]
        return box["result"]


class _AskTask(QgsTask):
    def __init__(self, session, text: str):
        super().__init__(f"{TAG}: thinking…", QgsTask.Flag.CanCancel)
        self.session, self.text = session, text
        self.result = None
        self.error = None

    def run(self) -> bool:  # worker thread: the network request only; tools → GUI thread
        try:
            self.result = self.session.agent.send(self.text)
            return True
        except Exception:  # noqa: BLE001 — shown in the console and the log panel
            self.error = traceback.format_exc()
            return False

    def finished(self, ok: bool) -> None:  # GUI thread — an exception here aborts QGIS
        try:
            self.session._done(self, ok)
        except Exception:  # noqa: BLE001
            self.session._task = None
            _log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self.session._say("Could not show the reply — see Log Messages ▸ HCD assistant")


class AssistantSession:
    """One conversation about one study area.

    ``on_reply(TurnResult)`` and ``on_error(message)`` run on the GUI thread;
    ``on_event(kind, data)`` runs on the **worker** thread (marshal it to the GUI with a
    Qt signal before touching widgets). With ``quiet=False`` everything is also printed,
    for use from the Python console.
    """

    def __init__(self, dock, *, api_key: str | None = None, model: str | None = None,
                 on_reply=None, on_error=None, on_event=None, quiet: bool = False,
                 keep: AssistantSession | None = None):
        from hcd_core.agent import (
            DEFAULT_MODEL,
            DesignAgent,
            DesignWorkspace,
            make_client,
        )

        self.quiet = quiet
        self.on_reply, self.on_error, self.on_event = on_reply, on_error, on_event
        ctx = dock.ctx
        if ctx is None:
            raise RuntimeError("load a study package in the dock first")
        area = ctx.known_study_area
        if area is None:
            raise RuntimeError("the study area is not a known city or community")
        zones = None
        if dock.zones_layer is not None:
            zones = _all_zones(dock.zones_layer)
        else:
            self._say("No zone search yet: the assistant can expand parks and build parks "
                      "from parcels, but has no candidate zones. Run a search for those.")
        self.dock = dock
        # a new conversation about the same results keeps the design (``keep``)
        self.ws = keep.ws if keep is not None else DesignWorkspace(ctx.layers, area, zones=zones, params=dock.params(),
                                  search=self._search_fn(dock, ctx))
        # created here, so it lives on the GUI thread; a stopped request stops waiting
        self._gui_call = _GuiCall(lambda: self._task is None or self._task.isCanceled())
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self.log_path = os.path.join(runs_dir(), f"assistant_{stamp}.jsonl")
        self.agent = DesignAgent(self.ws, client=make_client(api_key),
                                 model=model or DEFAULT_MODEL, log_path=self.log_path,
                                 on_event=self._on_event, tool_executor=self._gui_call)
        self._task = None
        self._rerun: str | None = None        # a settings proposal whose search is running
        self.last = None
        self._layers: dict[str, QgsVectorLayer] = dict(keep._layers) if keep else {}
        if keep is not None and any(p.status in ("pending", "applied")
                                    for p in self.ws.proposals.values()):
            self.agent.tell("New conversation, same design: list_proposals shows what is "
                            "already in it")
        self._say(f"Assistant ready on {area.label} — {len(self.ws.parks)} parks, "
                  f"{0 if zones is None else len(zones)} candidate zones. Log: {self.log_path}")

    @staticmethod
    def _search_fn(dock, ctx):
        """The zone search for settings dry runs: the dock's suitability input, read now.
        Like every tool, it runs on the GUI thread (see ``_GuiCall``)."""
        try:
            spec = dock._suit_spec()
        except Exception:  # noqa: BLE001 — no suitability layer: no dry runs
            return None
        from .tasks import search_zones

        def search(params):
            return search_zones(ctx, spec, params)[1].zones

        return search

    @property
    def busy(self) -> bool:
        return self._task is not None or self._rerun is not None

    @property
    def pending_layer(self) -> QgsVectorLayer:
        return self._layer("HCD proposals")

    @property
    def design_layer(self) -> QgsVectorLayer:
        return self._layer("HCD design")

    # ------------------------------------------------------------------ person
    def ask(self, text: str, wait: bool = False):
        if self._task is not None:
            self._say("Still working on the previous message…")
            return None
        if wait:
            r = self.agent.send(text)
            self._show(r)
            return r
        self._task = _AskTask(self, text)
        QgsApplication.taskManager().addTask(self._task)
        self._say("…sent. The reply will print here.")
        return None

    def cancel(self) -> None:
        """Stop waiting for the current reply (the request itself may still finish)."""
        t, self._task = self._task, None
        if t is not None:
            t.session = _Detached()
            t.cancel()

    def answer(self, text: str, wait: bool = False):
        return self.ask(text, wait=wait)

    def apply(self, *ids: str, on_settings_done=None):
        """Apply proposals. A search-settings proposal writes its settings into the dock
        and re-runs the zone search in the background; ``on_settings_done(ok, message)``
        is called when that finishes."""
        props = self.ws.proposals
        settings = [i for i in ids if i in props and props[i].action == "search_settings"
                    and props[i].status == "pending"]
        if len(settings) > 1:
            raise ValueError("apply one search-settings proposal at a time")
        rest = [i for i in ids if i not in settings]
        done = self.agent.confirm(rest) if rest else []
        self._refresh_layers()
        if done or not settings:
            self._say(f"Applied {', '.join(done) or 'nothing'} · " + self.status_line())
        if settings:
            self.apply_settings(settings[0], on_done=on_settings_done)
        return done

    def apply_settings(self, sid: str, on_done=None) -> None:
        pr = self.ws.proposals[sid]
        changes, before = pr.params["changes"], pr.params["before"]
        self.dock.set_zone_rules(changes)
        self._rerun = sid
        self._say(f"Re-running the zone search with {sid}'s settings…")

        def after(ok: bool) -> None:
            self._rerun = None
            msg = ""
            if ok and self.dock.zones_layer is not None:
                try:
                    old = self.ws.zone_summary()
                    self.agent.confirm([sid], zones=_all_zones(self.dock.zones_layer))
                    new = self.ws.zone_summary()
                    msg = (f"Applied {sid}; the zone search re-ran: {old['n_valid_zones']} → "
                           f"{new['n_valid_zones']} valid zones ({old['valid_zone_ha']} → "
                           f"{new['valid_zone_ha']} ha).")
                except Exception:  # noqa: BLE001
                    _log(traceback.format_exc(), Qgis.MessageLevel.Critical)
                    ok, msg = False, "The new zones could not be read (see Log Messages)."
            else:
                ok = False
            if not ok:
                self.dock.set_zone_rules(before)       # put the old settings back
                msg = msg or "The zone search did not finish; the settings were restored."
            self._refresh_layers()
            self._say(msg)
            if on_done is not None:
                on_done(ok, msg)

        self.dock.run(navigate=False, after=after)

    # ------------------------------------------------------------- scripts
    def script(self, pid: str) -> str:
        """Proposal ``pid`` as a QGIS Processing script; its inputs are written to the
        runs folder."""
        return self.check_script(pid)["script"]

    def check_script(self, pid: str) -> dict:
        """Write the inputs, build the script and check it against HCD's geometry."""
        return self.ws.check_script(pid, os.path.join(runs_dir(), "scripts"))

    def run_script(self, pid_or_text: str, pid: str | None = None) -> dict:
        """Run a proposal's script (or a script's text, for proposal ``pid``) with QGIS
        Processing, here. Its layer goes into the group **HCD scripts** (replacing an
        earlier run of the same script) and is compared with HCD's own shape.
        → {"layer", "script_ha", "hcd_ha", "difference_m2", "matches"}"""
        if pid_or_text in self.ws.proposals:
            pid, text = pid_or_text, self.script(pid_or_text)
        else:
            text = pid_or_text
        prefix = f"HCD script · {pid} " if pid else "HCD script · "
        proj = QgsProject.instance()
        before = set(proj.mapLayers())
        g = {"__name__": "__hcd_script__", "print": lambda *a, **k: None}
        exec(compile(text, "HCD script", "exec"), g)  # noqa: S102 — HCD's own template
        new = [lyr for lid, lyr in proj.mapLayers().items()
               if lid not in before and lyr.name().startswith(prefix.rstrip())]
        out = {"layer": new[0] if new else None}
        if not new:
            return out
        root = proj.layerTreeRoot()
        group = root.findGroup(SCRIPT_GROUP) or root.insertGroup(0, SCRIPT_GROUP)
        for lyr in new:
            for old in proj.mapLayersByName(lyr.name()):      # an earlier run: replace it
                if old.id() != lyr.id():
                    proj.removeMapLayer(old.id())
            node = root.findLayer(lyr.id())
            if node is not None:
                clone = node.clone()
                group.insertChildNode(0, clone)
                node.parent().removeChildNode(node)
            lyr.setRenderer(_script_renderer())
            lyr.triggerRepaint()
        if pid and pid in self.ws.proposals:
            out.update(_compare(new[0], self.ws.proposals[pid].geometry))
        return out

    def undo(self, *ids: str, on_settings_done=None) -> list[str]:
        """Undo applied proposals: each goes back to pending and what it replaced comes
        back. A search-settings proposal is undone by re-running the search with the
        settings from before it (``on_settings_done(ok, msg)`` when that finishes)."""
        props = self.ws.proposals
        settings = [i for i in ids if i in props and props[i].action == "search_settings"
                    and props[i].status == "applied"]
        rest = [i for i in ids if i not in settings]
        done = self.agent.undo(rest) if rest else []
        self._refresh_layers()
        if done:
            self._say(f"Undid {', '.join(done)} · " + self.status_line())
        if settings:
            sid = settings[0]
            back = props[sid].params["before"]
            undo = self.ws.propose_settings(back, rationale=f"Undo {sid}: back to the "
                                                            "settings before it")
            undo.name = f"Undo {sid}: " + undo.name.removeprefix("Search settings: ")
            self.apply_settings(undo.proposal_id, on_done=on_settings_done)
            done.append(sid)
        return done

    def reject(self, *ids: str):
        self.agent.confirm([], list(ids))
        self._refresh_layers()
        self._say(f"Rejected {', '.join(ids)}")

    def apply_plan(self):
        """Apply every proposal in the last plan Claude submitted."""
        if not self.last or not self.last.plan:
            self._say("No plan to apply.")
            return []
        return self.apply(*self.last.plan["proposal_ids"])

    def status(self) -> dict:
        s = self.ws.status()
        self._say(self.status_line())
        return s

    def proposals(self):
        for p in self.ws.proposals.values():
            print(f"{p.proposal_id:>4} {p.status:<10} {p.action:<12} {p.target:<12} "
                  f"{p.area_ha:6.3f} ha  {'ok' if p.valid else 'FAILS: ' + '; '.join(p.issues)}")

    def save(self, path: str | None = None) -> str:
        path = path or os.path.join(runs_dir(), f"design_{time.strftime('%Y%m%d_%H%M%S')}.gpkg")
        self.agent.save_design(path)
        self._say(f"Saved {path} (+ _qgis.py, _inputs.gpkg, _replay.py)")
        return path

    def usage(self) -> dict:
        self._say(f"{self.agent.n_requests} requests · {self.agent.usage}")
        return self.agent.usage

    # --------------------------------------------------------------- internals
    def _say(self, msg: str) -> None:
        if not self.quiet:
            print(msg)

    def _done(self, task: _AskTask, ok: bool) -> None:
        self._task = None
        if not ok:
            err = (task.error or "cancelled").strip()
            _log(err, Qgis.MessageLevel.Critical)
            short = err.splitlines()[-1] if err else "cancelled"
            self._say("The assistant failed — see Log Messages ▸ HCD assistant")
            if self.on_error is not None:
                self.on_error(short)
            return
        self._show(task.result)

    def _show(self, r) -> None:
        self.last = r
        self._refresh_layers()
        if self.on_reply is not None:
            self.on_reply(r)
        if self.quiet:
            return
        print("\n" + (r.text or "(no reply text)"))
        if r.question:
            opts = " / ".join(r.question.get("options") or [])
            print(f"\n❓ {r.question['question']}" + (f"  [{opts}]" if opts else "")
                  + "\n   → hcd.answer('…')")
        if r.plan:
            print("\n📋 Plan: " + ", ".join(r.plan["proposal_ids"])
                  + "  → hcd.apply('A1', …) or hcd.apply_plan()")
        elif r.new_proposals:
            print("\nNew: " + ", ".join(r.new_proposals) + "  → hcd.apply('…') / hcd.reject('…')")
        print(f"[{r.seconds}s · {len(r.tool_calls)} tool calls · {self.status_line()}]")

    def _on_event(self, kind: str, data: dict) -> None:
        # worker thread: the message log is thread-safe; widgets are not (see on_event)
        if kind == "tool_end":
            _log(f"{data['name']} {'ok' if data['ok'] else 'ERROR ' + str(data.get('error'))} "
                 f"({data['ms']} ms)")
        if self.on_event is not None:
            self.on_event(kind, data)

    def status_line(self) -> str:
        s = self.ws.status()
        g = s.get("goal")
        line = (f"parks {s['baseline_park_ha']} ha · applied +{s['applied_added_ha']} ha "
                f"({s['pct_change_applied']}%) · pending +{s['pending_added_ha']} ha")
        if g:
            line += f" · goal +{g['target_added_ha']} ha"
        return line

    def _layer(self, name: str) -> QgsVectorLayer:
        """The session's memory layer ``name``, (re)created if the user removed it."""
        lyr = self._layers.get(name)
        try:
            if lyr is not None and QgsProject.instance().mapLayer(lyr.id()) is lyr:
                return lyr
        except RuntimeError:  # C++ object already deleted
            pass
        for old in QgsProject.instance().mapLayersByName(name):
            if old is lyr or old.customProperty("hcd_assistant") != "1":
                continue
            if name in ("HCD proposals", BEFORE_LAYER):
                # another session's pending proposals mean nothing to this one
                QgsProject.instance().removeMapLayer(old.id())
            else:
                # applied work from an earlier session stays on the map
                old.setName(f"{name} · earlier session")
        lyr = QgsVectorLayer(f"MultiPolygon?crs={self.ws.crs}", name, "memory")
        lyr.setCustomProperty("hcd_assistant", "1")
        pr = lyr.dataProvider()
        pr.addAttributes([QgsField(n, t) for n, t in FIELDS])
        lyr.updateFields()
        self._style(lyr, pending=name == "HCD proposals", layer_name=name)
        QgsProject.instance().addMapLayer(lyr, False)
        group = None
        try:
            group = self.dock._group(GROUP)
        except Exception:  # noqa: BLE001 — a dock stand-in without groups
            group = None
        (group or QgsProject.instance().layerTreeRoot()).insertLayer(0, lyr)
        self._layers[name] = lyr
        return lyr

    @staticmethod
    def _style(lyr: QgsVectorLayer, pending: bool, layer_name: str = "") -> None:
        from qgis.core import QgsSingleSymbolRenderer

        if layer_name == BEFORE_LAYER:
            lyr.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(BEFORE_STYLE)))
            return
        styles = PENDING_STYLE if pending else APPLIED_STYLE
        cats = [QgsRendererCategory(k == "true", QgsFillSymbol.createSimple(
            {a: b for a, b in v.items() if a != "label"}), v["label"])
            for k, v in styles.items()]
        lyr.setRenderer(QgsCategorizedSymbolRenderer("valid", cats))

    def _fill(self, layer: QgsVectorLayer, gdf) -> None:
        import shapely

        pr = layer.dataProvider()
        pr.truncate()
        feats = []
        for _, row in gdf.iterrows():
            g = row.geometry
            if g is None or g.is_empty:
                continue
            g = shapely.MultiPolygon([g]) if g.geom_type == "Polygon" else g
            f = QgsFeature(layer.fields())
            qg = QgsGeometry()
            qg.fromWkb(shapely.to_wkb(g))      # instance method in PyQGIS
            f.setGeometry(qg)
            for n, _t in FIELDS:
                v = row.get(n)
                f.setAttribute(n, None if v is None else (bool(v) if n == "valid" else v))
            feats.append(f)
        pr.addFeatures(feats)
        layer.updateExtents()
        layer.triggerRepaint()

    def _refresh_layers(self) -> None:
        self._fill(self.pending_layer, self.ws.design_layer(("pending",)))
        self._fill(self.design_layer, self.ws.design_layer(("applied",)))
        self._show_before()
        if hasattr(self.dock, "show_edited_zones"):
            self.dock.show_edited_zones(self.edited_zones())

    # ------------------------------------------------------- shape edits (0020)
    def edited_zones(self) -> dict[str, list]:
        """Candidate zones whose shape in the design is no longer the search's:
        zone id → the proposals that stand for it now."""
        out: dict[str, list] = {}
        run = self.ws.search_run
        for p in self.ws.proposals.values():
            if p.status == "applied" and p.edit_steps:
                for zid, (r, _) in p.zone_inputs.items():
                    if r == run:
                        out.setdefault(zid, []).append(p)
        return out

    def last_edit(self):
        """The newest shape edit still in the design, or None."""
        return next((p for p in reversed(list(self.ws.proposals.values()))
                     if p.status == "applied" and p.edit_steps), None)

    def shape_before(self, p):
        """The shape an edit replaced (None for land added to an existing park)."""
        if p.revises:
            return self.ws.proposals[p.revises].geometry
        got = p.zone_inputs.get(p.params["source"])
        return got[1] if got else None

    def _show_before(self) -> None:
        import geopandas as gpd

        p = self.last_edit()
        g = self.shape_before(p) if p is not None else None
        if g is None and BEFORE_LAYER not in self._layers:
            return
        self._fill(self._layer(BEFORE_LAYER), gpd.GeoDataFrame(
            {"proposal_id": [p.revises or p.target], "name": ["before the last edit"]}
            if g is not None else {}, geometry=[g] if g is not None else [], crs=self.ws.crs))


SCRIPT_GROUP = "HCD scripts"


def _script_renderer():
    """Script results: a dashed magenta outline, so they read against HCD's own layers."""
    from qgis.core import QgsSingleSymbolRenderer

    return QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
        {"color": "255,0,255,40", "outline_color": "#d500f9", "outline_width": "0.8",
         "outline_style": "dash"}))


def _compare(layer: QgsVectorLayer, want) -> dict:
    """Compare a script's output layer with HCD's geometry (both in the study CRS)."""
    import shapely

    geoms = [f.geometry() for f in layer.getFeatures() if not f.geometry().isEmpty()]
    got = None
    if geoms:
        u = QgsGeometry.unaryUnion(geoms)
        got = shapely.from_wkb(bytes(u.asWkb()))
    ga = 0.0 if got is None else got.area
    wa = 0.0 if want is None else want.area
    diff = (got.symmetric_difference(want).area if got is not None and want is not None
            else max(ga, wa))
    return {"script_ha": round(ga / 1e4, 4), "hcd_ha": round(wa / 1e4, 4),
            "difference_m2": round(diff, 1), "matches": diff <= max(2.0, 0.005 * wa)}


class _Detached:
    """Stands in for a session that stopped waiting: a late reply goes nowhere."""

    def _done(self, *_):
        pass

    def _say(self, *_):
        pass


def start(api_key: str | None = None, model: str | None = None) -> AssistantSession:
    """Start an assistant session on the open HCD dock (from the Python console)."""
    if api_key is None:
        from .assistant_key import api_key as find_key

        api_key = find_key()[0]
    return AssistantSession(_find_dock(), api_key=api_key, model=model)
