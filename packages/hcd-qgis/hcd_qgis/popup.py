"""Click-a-zone popup: details live in a popup, not as labels on the map."""
from __future__ import annotations

import html

from qgis.core import QgsFeatureRequest, QgsPointXY, QgsRectangle
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import QPoint, QRect, Qt
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .qgis_io import py

STATUS_COLOR = {"proposed": "#1565c0", "alternate": "#5e92c9", "rejected": "#c62828"}
STATUS_LABEL = {"proposed": "proposed new park", "alternate": "backup site",
                "rejected": "rejected"}
MAX_PARCELS = 8


def _fmt(v, nd=2, suffix=""):
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{nd}f}{suffix}"
    return f"{v}{suffix}"


def zone_html(f, parcel_info: dict) -> str:
    """HTML for one zone feature. ``parcel_info``: parcel_id → dict(address, owner,
    use, zoning, public)."""
    g = {k: py(f[k]) for k in f.fields().names()}
    st = g.get("status") or "—"
    color = STATUS_COLOR.get(st, "#333")
    rank = f" · rank {g['rank']}" if g.get("rank") else ""
    e = html.escape
    out = [(f"<div style='font-size:13px'><b>Zone {e(str(g.get('zone_id') or '—'))}</b> "
           f"<span style='color:{color}; font-weight:bold'>{e(STATUS_LABEL.get(st, st))}</span>"
           f"<span style='color:#777'>{rank}</span></div>"),
           "<table cellspacing='0' cellpadding='1' style='margin-top:4px'>"]

    def row(k, v):
        out.append(f"<tr><td style='color:#666; padding-right:10px'>{k}</td><td>{v}</td></tr>")

    area = g.get("area_ha")
    row("Area", f"{_fmt(area)} ha" + (f" ({area * 2.471:.1f} acres)" if area else ""))
    row("Suitability score", _fmt(g.get("score")))
    row("Zoning", e(str(g.get("zoning") or "—")) +
        (f" <span style='color:#777'>({e(g['zoning_mix'])})</span>"
         if g.get("zoning_mix") and "," in g["zoning_mix"] else ""))
    row("Parcels", f"{g.get('n_parcels') or 0} ({g.get('n_public') or 0} publicly owned)")
    if g.get("n_absorbed"):
        n = int(g["n_absorbed"])
        row("Merged", f"includes {n} small zone{'s' if n != 1 else ''} next to it")
    row("Nearest existing park", _fmt(g.get("dist_to_park_m"), 0, " m"))
    row("Shape (compactness)", _fmt(g.get("compactness")))
    out.append("</table>")

    out.append("<div style='color:#999; font-size:11px; margin-top:2px'>Edges accurate to "
               "about ±5 m (planning-level data)</div>")
    issues = g.get("issues")
    if issues:
        out.append(f"<div style='color:#c62828; margin-top:4px'>✗ {e(issues)}</div>")
    else:
        out.append("<div style='color:#2e7d32; margin-top:4px'>✓ Passes every rule</div>")

    ids = [x for x in str(g.get("parcel_ids") or "").split(";") if x]
    if ids:
        out.append("<div style='margin-top:6px; color:#666'>Parcels in this zone</div>"
                   "<table cellspacing='0' cellpadding='1'>")
        for pid in ids[:MAX_PARCELS]:
            p = parcel_info.get(pid, {})
            addr = e(str(p.get("address") or pid))
            own = e(str(p.get("owner") or ""))
            use = e(str(p.get("use") or ""))
            pub = " <span style='color:#185fa5'>public</span>" if p.get("public") else ""
            detail = " · ".join(x for x in (use, own) if x)
            out.append(f"<tr><td style='padding-right:8px'>{addr}{pub}</td>"
                       f"<td style='color:#777'>{detail}</td></tr>")
        out.append("</table>")
        if len(ids) > MAX_PARCELS:
            out.append(f"<div style='color:#777'>+ {len(ids) - MAX_PARCELS} more parcels</div>")
    return "".join(out)


class ZonePopup(QFrame):
    """A card floating over the map canvas. It is placed beside the zone (never on top
    of it) and can be dragged anywhere by its top bar. Stays until closed or replaced."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setObjectName("HcdZonePopup")
        self.setStyleSheet("#HcdZonePopup{background:white; border:1px solid #bbb;"
                           "border-radius:6px} #HcdGrip{color:#999}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 8)
        top = QHBoxLayout()
        grip = QLabel("⠿  drag to move")
        grip.setObjectName("HcdGrip")
        grip.setCursor(Qt.CursorShape.OpenHandCursor)
        top.addWidget(grip)
        top.addStretch(1)
        close = QPushButton("×")
        close.setFlat(True)
        close.setFixedSize(20, 20)
        close.clicked.connect(self.hide)
        top.addWidget(close)
        lay.addLayout(top)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        self.label.setMinimumWidth(340)
        self.label.setMaximumWidth(440)
        lay.addWidget(self.label)
        self._drag = None
        self._moved_by_user = False
        self.hide()

    # dragging (press anywhere on the card except the close button)
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos() \
                if hasattr(e, "globalPosition") else e.globalPos() - self.pos()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            g = e.globalPosition().toPoint() if hasattr(e, "globalPosition") else e.globalPos()
            c = self.parentWidget()
            p = g - self._drag
            p.setX(min(max(p.x(), 0), c.width() - self.width()))
            p.setY(min(max(p.y(), 0), c.height() - self.height()))
            self.move(p)
            self._moved_by_user = True
            e.accept()

    def mouseReleaseEvent(self, e):
        self._drag = None

    def show_beside(self, html_text: str, avoid: QRect) -> None:
        """Show the card in whichever free side of the canvas does not cover ``avoid``
        (the zone's on-screen box). If the user dragged it before, keep their spot."""
        self.label.setText(html_text)
        self.adjustSize()
        c = self.parentWidget()
        W, H, w, h, m = c.width(), c.height(), self.width(), self.height(), 8
        if self.isVisible() and self._moved_by_user:
            self.raise_()
            return
        candidates = [
            QPoint(W - w - m, m),            # top-right
            QPoint(m, m),                    # top-left
            QPoint(W - w - m, H - h - m),    # bottom-right
            QPoint(m, H - h - m),            # bottom-left
        ]
        best = None
        for p in candidates:
            r = QRect(p.x(), p.y(), w, h)
            ov = r.intersected(avoid)
            area = 0 if ov.isEmpty() else ov.width() * ov.height()
            if best is None or area < best[0]:
                best = (area, p)
        p = best[1]
        self.move(max(p.x(), 0), max(p.y(), 0))
        self.show()
        self.raise_()

    def hideEvent(self, e):
        self._moved_by_user = False
        super().hideEvent(e)


class ZoneInspectTool(QgsMapTool):
    """Click a zone → popup with its details. Click empty map → popup closes."""

    def __init__(self, canvas, get_layer, on_pick):
        super().__init__(canvas)
        self.get_layer = get_layer
        self.on_pick = on_pick
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def canvasReleaseEvent(self, e):
        lyr = self.get_layer()
        if lyr is None:
            return
        pt = self.toLayerCoordinates(lyr, e.mapPoint())
        tol = self.canvas().mapUnitsPerPixel() * 3
        rect = QgsRectangle(pt.x() - tol, pt.y() - tol, pt.x() + tol, pt.y() + tol)
        req = QgsFeatureRequest().setFilterRect(rect)
        hit = None
        probe = QgsPointXY(pt.x(), pt.y())
        from qgis.core import QgsGeometry

        pg = QgsGeometry.fromPointXY(probe)
        for f in lyr.getFeatures(req):
            if f.geometry().intersects(pg) or f.geometry().distance(pg) <= tol:
                hit = f
                break
        self.on_pick(hit, e.pos())


class PickFeatureTool(QgsMapTool):
    """Click the map → ``on_pick(feature or None)`` for the polygon under the cursor in
    ``get_layer()``. Used to tick census tracts on the map (decision 0011)."""

    def __init__(self, canvas, get_layer, on_pick):
        super().__init__(canvas)
        self.get_layer = get_layer
        self.on_pick = on_pick
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def canvasReleaseEvent(self, e):
        from qgis.core import QgsGeometry

        lyr = self.get_layer()
        if lyr is None:
            return
        pt = self.toLayerCoordinates(lyr, e.mapPoint())
        pg = QgsGeometry.fromPointXY(QgsPointXY(pt.x(), pt.y()))
        req = QgsFeatureRequest().setFilterRect(QgsRectangle(pt.x(), pt.y(), pt.x(), pt.y()))
        hit = next((f for f in lyr.getFeatures(req) if f.geometry().intersects(pg)), None)
        self.on_pick(hit)
