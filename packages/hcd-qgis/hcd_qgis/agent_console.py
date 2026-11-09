"""Phase-1 entry point for the design assistant: drive it from the QGIS Python console
(decision 0014). The chat panel in the wizard (phase 3) will call the same methods.

In the QGIS Python console, with the HCD dock open, a study area chosen and a zone
search run:

    from hcd_qgis.agent_console import start
    hcd = start()                         # key from ANTHROPIC_API_KEY (Settings ▸ Options
                                          #   ▸ System ▸ Environment, then restart QGIS)
    hcd.ask("Expand Skiddy Park by 20 m")
    hcd.answer("the north section")       # if it asked a question
    hcd.apply("A1")                       # you apply — Claude cannot
    hcd.reject("A2")
    hcd.status()
    hcd.save()                            # design GeoPackage + replay script

Requests run in a QgsTask, so QGIS stays responsive; the reply is printed and the map
layers update when it finishes. ``hcd.ask(..., wait=True)`` blocks instead.

Layers (memory, in the study CRS):
  * **HCD proposals** — pending proposals; orange outline, red if the gate fails
  * **HCD design** — applied proposals; save it with ``hcd.save()``
The study package itself is never edited.
"""
from __future__ import annotations

import os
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
FIELDS = [("proposal_id", _S), ("action", _S), ("target", _S), ("name", _S), ("status", _S),
          ("area_ha", _D), ("valid", _B), ("issues", _S), ("rationale", _S)]
PENDING_STYLE = {
    "true": {"color": "255,152,0,60", "outline_color": "230,81,0,255", "outline_width": "0.8",
             "outline_style": "dash", "label": "Pending proposal"},
    "false": {"color": "229,57,53,60", "outline_color": "183,28,28,255",
              "outline_width": "0.8", "outline_style": "dot",
              "label": "Pending — fails the gate"},
}
APPLIED_STYLE = {"color": "102,187,106,200", "outline_color": "27,94,32,255",
                 "outline_width": "0.6"}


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


class _AskTask(QgsTask):
    def __init__(self, session, text: str):
        super().__init__(f"{TAG}: thinking…", QgsTask.Flag.CanCancel)
        self.session, self.text = session, text
        self.result = None
        self.error = None

    def run(self) -> bool:  # worker thread: network + geopandas only, no QGIS objects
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
            print("Could not show the reply — see Log Messages ▸ HCD assistant")


class AssistantSession:
    def __init__(self, dock, *, api_key: str | None = None, model: str | None = None):
        from hcd_core.agent import (
            DEFAULT_MODEL,
            DesignAgent,
            DesignWorkspace,
            make_client,
        )

        ctx = dock.ctx
        if ctx is None:
            raise RuntimeError("load a study package in the dock first")
        area = ctx.known_study_area
        if area is None:
            raise RuntimeError("the study area is not a known city or community")
        zones = None
        if dock.zones_layer is not None:
            zones = layer_to_gdf(dock.zones_layer)
            zones = zones[zones.geometry.notna()]
        else:
            print("No zone search yet: the assistant can expand parks and build parks from "
                  "parcels, but has no candidate zones. Run a search for those.")
        self.dock = dock
        self.ws = DesignWorkspace(ctx.layers, area, zones=zones, params=dock.params())
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self.log_path = os.path.join(runs_dir(), f"assistant_{stamp}.jsonl")
        self.agent = DesignAgent(self.ws, client=make_client(api_key),
                                 model=model or DEFAULT_MODEL, log_path=self.log_path,
                                 on_event=self._on_event)
        self._task = None
        self.last = None
        self.pending_layer = self._memory_layer("HCD proposals")
        self.design_layer = self._memory_layer("HCD design")
        self._style()
        print(f"Assistant ready on {area.label} — {len(self.ws.parks)} parks, "
              f"{0 if zones is None else len(zones)} candidate zones. Log: {self.log_path}")

    # ------------------------------------------------------------------ person
    def ask(self, text: str, wait: bool = False):
        if self._task is not None:
            print("Still working on the previous message…")
            return None
        if wait:
            r = self.agent.send(text)
            self._show(r)
            return r
        self._task = _AskTask(self, text)
        QgsApplication.taskManager().addTask(self._task)
        print("…sent. The reply will print here.")
        return None

    def answer(self, text: str, wait: bool = False):
        return self.ask(text, wait=wait)

    def apply(self, *ids: str):
        done = self.agent.confirm(list(ids))
        self._refresh_layers()
        print(f"Applied {', '.join(done) or 'nothing'} · " + self._status_line())
        return done

    def reject(self, *ids: str):
        self.agent.confirm([], list(ids))
        self._refresh_layers()
        print(f"Rejected {', '.join(ids)}")

    def apply_plan(self):
        """Apply every proposal in the last plan Claude submitted."""
        if not self.last or not self.last.plan:
            print("No plan to apply.")
            return []
        return self.apply(*self.last.plan["proposal_ids"])

    def status(self) -> dict:
        s = self.ws.status()
        print(self._status_line())
        return s

    def proposals(self):
        for p in self.ws.proposals.values():
            print(f"{p.proposal_id:>4} {p.status:<10} {p.action:<12} {p.target:<12} "
                  f"{p.area_ha:6.3f} ha  {'ok' if p.valid else 'FAILS: ' + '; '.join(p.issues)}")

    def save(self, path: str | None = None) -> str:
        path = path or os.path.join(runs_dir(), f"design_{time.strftime('%Y%m%d_%H%M%S')}.gpkg")
        self.agent.save_design(path)
        print(f"Saved {path} (+ _replay.py)")
        return path

    def usage(self) -> dict:
        print(f"{self.agent.n_requests} requests · {self.agent.usage}")
        return self.agent.usage

    # --------------------------------------------------------------- internals
    def _done(self, task: _AskTask, ok: bool) -> None:
        self._task = None
        if not ok:
            print("The assistant failed — see Log Messages ▸ HCD assistant")
            _log(task.error or "cancelled", Qgis.MessageLevel.Critical)
            return
        self._show(task.result)

    def _show(self, r) -> None:
        self.last = r
        self._refresh_layers()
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
        print(f"[{r.seconds}s · {len(r.tool_calls)} tool calls · {self._status_line()}]")

    def _on_event(self, kind: str, data: dict) -> None:
        # worker thread: log only (the message log is thread-safe)
        if kind == "tool_end":
            _log(f"{data['name']} {'ok' if data['ok'] else 'ERROR ' + str(data.get('error'))} "
                 f"({data['ms']} ms)")

    def _status_line(self) -> str:
        s = self.ws.status()
        g = s.get("goal")
        line = (f"parks {s['baseline_park_ha']} ha · applied +{s['applied_added_ha']} ha "
                f"({s['pct_change_applied']}%) · pending +{s['pending_added_ha']} ha")
        if g:
            line += f" · goal +{g['target_added_ha']} ha"
        return line

    def _memory_layer(self, name: str) -> QgsVectorLayer:
        for lyr in QgsProject.instance().mapLayersByName(name):
            QgsProject.instance().removeMapLayer(lyr.id())
        lyr = QgsVectorLayer(f"MultiPolygon?crs={self.ws.crs}", name, "memory")
        pr = lyr.dataProvider()
        pr.addAttributes([QgsField(n, t) for n, t in FIELDS])
        lyr.updateFields()
        QgsProject.instance().addMapLayer(lyr)
        return lyr

    def _style(self) -> None:
        cats = [QgsRendererCategory(k == "true", QgsFillSymbol.createSimple(
            {a: b for a, b in v.items() if a != "label"}), v["label"])
            for k, v in PENDING_STYLE.items()]
        self.pending_layer.setRenderer(QgsCategorizedSymbolRenderer("valid", cats))
        from qgis.core import QgsSingleSymbolRenderer

        self.design_layer.setRenderer(QgsSingleSymbolRenderer(
            QgsFillSymbol.createSimple(APPLIED_STYLE)))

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


def start(api_key: str | None = None, model: str | None = None) -> AssistantSession:
    """Start an assistant session on the open HCD dock."""
    return AssistantSession(_find_dock(), api_key=api_key, model=model)
