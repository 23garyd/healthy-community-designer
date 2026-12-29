"""Layer styling. Qt5/Qt6 portable: only qgis.PyQt imports, fully scoped enums."""
from __future__ import annotations

from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsColorRampShader,
    QgsFillSymbol,
    QgsRasterShader,
    QgsRendererCategory,
    QgsSingleBandPseudoColorRenderer,
    QgsSingleSymbolRenderer,
)
from qgis.PyQt.QtGui import QColor

#: proposed = blue (new), existing parks = green, rejected = red
STATUS_STYLE = {
    "proposed": {"color": "30,136,229,200", "outline_color": "13,71,161,255",
                 "outline_width": "0.6", "label": "Proposed new park"},
    "alternate": {"color": "144,202,249,150", "outline_color": "30,136,229,255",
                  "outline_width": "0.4", "outline_style": "dash", "label": "Backup site"},
    "rejected": {"color": "229,57,53,110", "outline_color": "183,28,28,230",
                 "outline_width": "0.35", "label": "Rejected (fails a rule)"},
}
EXISTING_PARK = ("67,160,71,190", "27,94,32,255")

DISTRICT_COLORS = {
    "R1": "#fff3b0", "R2": "#ffe08a", "R3": "#ffc966", "R4": "#ffad4d", "R5": "#f58f3a",
    "MX-1": "#f4b6c2", "MX-2": "#ec8fa6", "MX-3": "#e0688b", "MX-4": "#c94973",
    "MX-5": "#a8325e", "OS": "#9ed39a", "IN": "#b9a8d9", "PDD": "#9fb7c9",
}


def _fill(**kw) -> QgsFillSymbol:
    return QgsFillSymbol.createSimple({k: v for k, v in kw.items() if k != "label"})


def style_zones(layer, edited=()) -> None:
    """``edited``: zones Claude reshaped (decision 0020). The design layer shows their new
    shape, so the original is not drawn underneath it."""
    cats = [QgsRendererCategory(k, _fill(**v), v["label"]) for k, v in STATUS_STYLE.items()]
    ids = ", ".join("'" + str(z).replace("'", "''") + "'" for z in sorted(edited))
    attr = f"CASE WHEN \"zone_id\" IN ({ids}) THEN 'edited' ELSE \"status\" END" if ids \
        else "status"
    layer.setRenderer(QgsCategorizedSymbolRenderer(attr, cats))
    # no labels: zone details open in a popup when a zone is clicked
    layer.setLabelsEnabled(False)
    layer.triggerRepaint()


def style_districts(layer, field: str = "district") -> None:
    vals = sorted({f[field] for f in layer.getFeatures() if f[field]})
    cats = []
    for v in vals:
        c = QColor(DISTRICT_COLORS.get(v, "#dddddd"))
        sym = _fill(color=f"{c.red()},{c.green()},{c.blue()},255",
                    outline_color="120,120,120,160", outline_width="0.1")
        cats.append(QgsRendererCategory(v, sym, v))
    layer.setRenderer(QgsCategorizedSymbolRenderer(field, cats))
    layer.setOpacity(0.45)
    layer.triggerRepaint()


def style_simple(layer, fill: str, outline: str, width: float = 0.2,
                 opacity: float = 1.0) -> None:
    layer.setRenderer(QgsSingleSymbolRenderer(
        _fill(color=fill, outline_color=outline, outline_width=str(width))))
    layer.setOpacity(opacity)
    layer.triggerRepaint()


def style_study_area(layer) -> None:
    style_simple(layer, "0,0,0,0", "20,20,20,255", 0.8)


RAMP = [(253, 231, 37), (94, 201, 98), (33, 145, 140), (59, 82, 139), (68, 1, 84)]  # viridis, hi→lo


def _ramp(t: float) -> QColor:
    """Colour for a score t in [0, 1] (1 = yellow/high, 0 = dark purple/low)."""
    t = min(max(t, 0.0), 1.0)
    pos = (1 - t) * (len(RAMP) - 1)
    i = min(int(pos), len(RAMP) - 2)
    f = pos - i
    c = [round(RAMP[i][k] + (RAMP[i + 1][k] - RAMP[i][k]) * f) for k in range(3)]
    return QColor(*c)


def style_suitability_raster(layer, threshold: float) -> None:
    """Every cell inside the city is coloured — no holes. Cells below the threshold take
    the low end of the ramp (dark purple, more transparent); cells at or above it spread
    over the full ramp, so the slider still previews what counts as suitable."""
    t = max(0.0, min(1.0, threshold))
    lo = _ramp(0.0)
    below = QColor(lo.red(), lo.green(), lo.blue(), 110)
    items = [QgsColorRampShader.ColorRampItem(0.0, below, "below threshold")]
    if t > 0:
        items.append(QgsColorRampShader.ColorRampItem(max(t - 1e-4, 0.0), below, ""))
    for k in range(5):
        v = t + (1 - t) * k / 4
        c = _ramp(k / 4)
        c.setAlpha(190)
        items.append(QgsColorRampShader.ColorRampItem(v, c, f"{v:.2f}"))
    fcn = QgsColorRampShader(0.0, 1.0)
    fcn.setColorRampItemList(items)
    shader = QgsRasterShader()
    shader.setRasterShaderFunction(fcn)
    r = QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, shader)
    r.setClassificationMin(0.0)
    r.setClassificationMax(1.0)
    layer.setRenderer(r)
    layer.triggerRepaint()


def style_suitability_polygons(layer, threshold: float, field: str = "score") -> None:
    cats = []
    vals = sorted({float(f[field]) for f in layer.getFeatures() if f[field] is not None})
    lo = _ramp(0.0)
    for v in vals:
        if v < threshold:
            sym = _fill(color=f"{lo.red()},{lo.green()},{lo.blue()},110", outline_color="0,0,0,0")
        else:
            c = _ramp((v - threshold) / max(1 - threshold, 1e-6))
            sym = _fill(color=f"{c.red()},{c.green()},{c.blue()},190", outline_color="0,0,0,0")
        cats.append(QgsRendererCategory(v, sym, f"{v:.2f}"))
    layer.setRenderer(QgsCategorizedSymbolRenderer(field, cats))
    layer.triggerRepaint()


def style_community(layer) -> None:
    """The community line: thick, so it reads over the city-limits outline."""
    style_simple(layer, "0,0,0,0", "230,81,0,255", 1.2)


def style_tracts(layer, field: str = "label") -> None:
    """Census tracts to pick from: thin dashed outlines, labelled with the tract number.
    Ticked tracts are shown through the layer selection (QGIS's selection colour)."""
    from qgis.core import (
        QgsPalLayerSettings,
        QgsTextFormat,
        QgsVectorLayerSimpleLabeling,
    )

    layer.setRenderer(QgsSingleSymbolRenderer(
        _fill(color="0,0,0,0", outline_color="230,81,0,200", outline_width="0.35",
              outline_style="dash")))
    s = QgsPalLayerSettings()
    s.fieldName = field
    fmt = QgsTextFormat()
    fmt.setSize(9)
    fmt.setColor(QColor(150, 50, 0))
    buf = fmt.buffer()
    buf.setEnabled(True)
    buf.setSize(1.0)
    buf.setColor(QColor(255, 255, 255))
    fmt.setBuffer(buf)
    s.setFormat(fmt)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(s))
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()
