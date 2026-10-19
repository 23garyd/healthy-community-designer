"""The Healthy Community Designer dock: study package → suitability → zoning & rules →
target → run → review / edit / re-validate → export.

Qt5/Qt6 portable (decision 0006): qgis.PyQt imports only, fully scoped enums.
"""
from __future__ import annotations

import json
import os
import traceback

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMessageLog,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)
from qgis.gui import QgsCollapsibleGroupBox
from qgis.PyQt.QtCore import QPoint, QRect, Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hcd_core.models import cities

from . import styles
from .popup import ZoneInspectTool, ZonePopup, zone_html
from .qgis_io import (
    layer_to_gdf,
    load_context,
    py,
    runs_dir,
    sample_package,
    sibling_quality,
    sibling_raster,
    sibling_zoning_codes,
)
from .tasks import DelineateTask

TAG = "HCD"
GROUP = "Healthy Community Designer"
RESIDENTIAL_MX = ("R", "MX")  # district-code prefixes for the "Res + MX" preset


class NoWheelSpinBox(QDoubleSpinBox):
    """Spin box that ignores the scroll wheel / trackpad, so scrolling the panel never
    changes a value by accident. Type a value or use the arrows instead."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, e):  # noqa: N802
        e.ignore()  # pass the scroll to the panel


def log(msg: str, level=Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(msg, TAG, level)


class HcdDock(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("Healthy Community Designer", parent)
        self.iface = iface
        self.setObjectName("HcdDock")
        self.ctx = None
        self.package = None
        self.zones_layer = None
        self.last_task = None
        self.last_suitable = None
        self._task = None
        self._run_n = 0
        self._build_ui()
        QgsProject.instance().layersAdded.connect(self._refresh_suit_layers)
        QgsProject.instance().layersRemoved.connect(self._on_layers_removed)

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(8, 8, 8, 8)

        intro = QLabel("Parks and green spaces make neighbourhoods healthier; this tool finds "
                       "land in a city where a new one would help most and could realistically "
                       "be built.")
        intro.setWordWrap(True)
        intro.setStyleSheet("color:white")
        v.addWidget(intro)

        # 1 study area — city picker (same pattern as RoundaboutDesigner)
        g1 = QGroupBox("1 · Study area")
        f1 = QVBoxLayout(g1)
        self.state_combo = QComboBox()
        self.state_combo.addItems(cities.states())
        f1.addWidget(self.state_combo)
        self.city_search = QLineEdit()
        self.city_search.setPlaceholderText("Search cities…")
        self.city_search.setClearButtonEnabled(True)
        f1.addWidget(self.city_search)
        self.city_list = QListWidget()
        self.city_list.setMaximumHeight(150)
        self.city_list.setToolTip("Every US city is listed; cities with a verified study "
                                  "package can be selected. More cities are coming.")
        f1.addWidget(self.city_list)
        self.city_card = QLabel()
        self.city_card.setWordWrap(True)
        self.city_card.setTextFormat(Qt.TextFormat.RichText)
        self.city_card.setStyleSheet("background:#f4f4f4; border-radius:4px; padding:8px")
        f1.addWidget(self.city_card)
        row = QHBoxLayout()
        self.basemap_chk = QCheckBox("OSM basemap")
        self.basemap_chk.setChecked(True)
        self.load_btn = QPushButton("Load")
        self.load_btn.clicked.connect(self.load_package)
        row.addWidget(self.basemap_chk)
        row.addStretch(1)
        row.addWidget(self.load_btn)
        f1.addLayout(row)
        self.pkg_info = QLabel("")
        self.pkg_info.setTextFormat(Qt.TextFormat.PlainText)
        self.pkg_info.setWordWrap(True)
        self.pkg_info.setStyleSheet("color:#555")
        f1.addWidget(self.pkg_info)
        v.addWidget(g1)

        # data sources & accuracy (filled when a city loads)
        self.quality_box = QgsCollapsibleGroupBox("Data sources && accuracy")
        self.quality_box.setCollapsed(True)
        fq = QVBoxLayout(self.quality_box)
        self.quality_lbl = QLabel("Load a city to see where each layer comes from and how "
                                  "accurate it is.")
        self.quality_lbl.setWordWrap(True)
        self.quality_lbl.setTextFormat(Qt.TextFormat.RichText)
        fq.addWidget(self.quality_lbl)
        v.addWidget(self.quality_box)
        self.state_combo.currentTextChanged.connect(self._refresh_cities)
        self.city_search.textChanged.connect(self._refresh_cities)
        self.city_list.currentItemChanged.connect(self._on_city_changed)
        self.state_combo.setCurrentText("New York")
        self._refresh_cities()

        # 2 suitability
        g2 = QGroupBox("2 · Suitability surface")
        f2 = QFormLayout(g2)
        self.suit_combo = QComboBox()
        self.suit_combo.currentIndexChanged.connect(self._on_suit_changed)
        f2.addRow("Layer", self.suit_combo)
        self.field_combo = QComboBox()
        f2.addRow("Score field", self.field_combo)
        row = QHBoxLayout()
        self.thr_slider = QSlider(Qt.Orientation.Horizontal)
        self.thr_slider.setRange(0, 100)
        self.thr_slider.setValue(30)
        self.thr_label = QLabel("0.30")
        self.thr_label.setFixedWidth(34)
        self.thr_slider.valueChanged.connect(
            lambda x: self.thr_label.setText(f"{x / 100:.2f}"))
        self.thr_slider.sliderReleased.connect(self._preview_threshold)
        row.addWidget(self.thr_slider)
        row.addWidget(self.thr_label)
        f2.addRow("Threshold", row)
        note = QLabel("Cells below the threshold are shown dark purple. "
                      "Sample surface is a PLACEHOLDER until the scoring project delivers.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a6d00; font-size:11px")
        f2.addRow(note)
        v.addWidget(g2)

        # 3 eligible land
        g3 = QGroupBox("3 · Eligible land")
        f3 = QVBoxLayout(g3)
        f3.addWidget(QLabel("Zoning districts"))
        # one table = the checklist and what each code means
        self.district_list = QTableWidget(0, 3)
        self.district_list.setHorizontalHeaderLabels(["Code", "What it means", "Parcels"])
        self.district_list.verticalHeader().setVisible(False)
        self.district_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.district_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.district_list.setWordWrap(True)
        dh = self.district_list.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        dh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.district_list.setMinimumHeight(200)
        self.district_list.setMaximumHeight(260)
        self.district_list.itemClicked.connect(self._toggle_district_row)
        f3.addWidget(self.district_list)
        self.zoning_src = QLabel("")
        self.zoning_src.setWordWrap(True)
        self.zoning_src.setOpenExternalLinks(True)
        self.zoning_src.setTextFormat(Qt.TextFormat.RichText)
        self.zoning_src.setStyleSheet("color:#888; font-size:11px")
        f3.addWidget(self.zoning_src)
        row = QHBoxLayout()
        for label, fn in (("All", lambda: self._check_districts(None)),
                          ("None", lambda: self._check_districts(())),
                          ("Res + MX", lambda: self._check_districts(RESIDENTIAL_MX))):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        f3.addLayout(row)
        self.acq_chk = QCheckBox("Acquirable parcels only (vacant / not built / not park)")
        self.acq_chk.setChecked(True)
        f3.addWidget(self.acq_chk)
        self.public_chk = QCheckBox("Publicly owned land only (city, county, state, land bank)")
        self.public_chk.setToolTip("Only parcels owned by a public body — the easiest land to "
                                   "turn into a park, because no purchase from a private owner "
                                   "is needed.")
        f3.addWidget(self.public_chk)
        self.parks_chk = QCheckBox("Exclude existing parks")
        self.parks_chk.setChecked(True)
        f3.addWidget(self.parks_chk)
        v.addWidget(g3)

        # 4 rules
        g4 = QGroupBox("4 · Zone rules (validation gate)")
        f4 = QFormLayout(g4)
        self.min_ha = self._dspin(0.05, 20, 0.2, 0.05, " ha")
        self.min_w = self._dspin(0, 200, 15, 1, " m")
        self.setback = self._dspin(0, 50, 3, 0.5, " m")
        self.smooth = self._dspin(0, 30, 4, 0.5, " m")
        self.compact = self._dspin(0, 1, 0.15, 0.05, "")
        f4.addRow("Minimum zone size", self.min_ha)
        f4.addRow("Minimum width", self.min_w)
        f4.addRow("Building setback", self.setback)
        f4.addRow("Edge smoothing", self.smooth)
        f4.addRow("Minimum compactness", self.compact)
        v.addWidget(g4)

        # 5 target
        g5 = QGroupBox("5 · Target")
        f5 = QHBoxLayout(g5)
        self.target_mode = QComboBox()
        self.target_mode.addItems(["Every valid zone", "Add area (ha)",
                                   "Increase park area by (%)"])
        self.target_val = self._dspin(0, 1000, 3, 0.5, "")
        self.target_val.setEnabled(False)
        self.target_mode.currentIndexChanged.connect(
            lambda i: self.target_val.setEnabled(i > 0))
        f5.addWidget(self.target_mode, 2)
        f5.addWidget(self.target_val, 1)
        v.addWidget(g5)

        # run
        row = QHBoxLayout()
        self.run_btn = QPushButton("Search")
        self.run_btn.setToolTip("Search the city for greenspace zones that pass every rule")
        self.run_btn.setStyleSheet("QPushButton{background:#2e7d32;color:white;"
                                   "font-weight:bold;padding:6px}"
                                   "QPushButton:disabled{background:#9e9e9e}")
        self.run_btn.clicked.connect(self.run)
        row.addWidget(self.run_btn)
        v.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        v.addWidget(self.progress)

        # results
        g6 = QGroupBox("Results")
        f6 = QVBoxLayout(g6)
        self.summary = QLabel("Press Search to find candidate greenspace zones.")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        f6.addWidget(self.summary)
        self.show_rej = QCheckBox("Show rejected zones")
        self.show_rej.toggled.connect(self._apply_filter)
        f6.addWidget(self.show_rej)
        hint = QLabel("Click a zone on the map, or a row below, to see its details and "
                      "parcels.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#185fa5")
        f6.addWidget(hint)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Zone", "Status", "ha", "Score", "Zoning",
                                              "Why rejected"])
        self.table.setColumnHidden(5, True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        for i in range(5):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(180)
        self.table.itemSelectionChanged.connect(self._zoom_to_selected)
        f6.addWidget(self.table)
        row = QHBoxLayout()
        self.reval_btn = QPushButton("Re-validate edits")
        self.reval_btn.setToolTip("Commit edits to the zones layer, recompute attributes "
                                  "and re-run the validation gate. New polygons you draw "
                                  "get IDs and attributes too.")
        self.reval_btn.clicked.connect(self.revalidate)
        self.ba_btn = QPushButton("Before / After")
        self.ba_btn.setCheckable(True)
        self.ba_btn.setChecked(True)
        self.ba_btn.toggled.connect(self._toggle_after)
        self.export_btn = QPushButton("Export…")
        self.export_btn.clicked.connect(self.export)
        for b in (self.reval_btn, self.ba_btn, self.export_btn):
            b.setEnabled(False)
            row.addWidget(b)
        f6.addLayout(row)
        v.addWidget(g6)
        v.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        self.setWidget(scroll)
        self.setMinimumWidth(360)
        self._refresh_suit_layers()

    @staticmethod
    def _dspin(lo, hi, val, step, suffix) -> QDoubleSpinBox:
        s = NoWheelSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(2)
        s.setSingleStep(step)
        s.setValue(val)
        s.setSuffix(suffix)
        return s

    # ------------------------------------------------------------- study package
    def _refresh_cities(self, *_) -> None:
        keep = self._selected_city()
        self.city_list.blockSignals(True)
        self.city_list.clear()
        first_ok = None
        for c in cities.cities(self.state_combo.currentText(), self.city_search.text()):
            ok = cities.support(c) is not None
            tier = f"  · {c.size_tier}" if c.size_tier else ""
            tag = "" if ok else "   — coming soon"
            it = QListWidgetItem(f"{c.name}    {c.population:,}{tier}{tag}")
            it.setData(Qt.ItemDataRole.UserRole, c)
            if not ok:  # listed but not selectable yet
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsSelectable
                            & ~Qt.ItemFlag.ItemIsEnabled)
            else:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
                first_ok = first_ok or it
            self.city_list.addItem(it)
            if ok and keep is not None and c == keep:
                self.city_list.setCurrentItem(it)
        if self.city_list.currentItem() is None and first_ok is not None:
            self.city_list.setCurrentItem(first_ok)
        self.city_list.blockSignals(False)
        self._on_city_changed()

    def _selected_city(self):
        it = self.city_list.currentItem() if hasattr(self, "city_list") else None
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else None

    def _on_city_changed(self, *_) -> None:
        c = self._selected_city()
        sup = cities.support(c) if c else None
        if c is None or sup is None:
            self.city_card.setText("<b>No city selected</b><br><span style='color:#666'>"
                                   "Only Syracuse, NY is available in this version.</span>")
            self.load_btn.setEnabled(False)
            return
        path = self._package_path()
        have = os.path.exists(path)
        warn = ("" if have else "<br><span style='color:#a85c00'>Study package missing — run "
                "scripts/fetch_city_sample.py and scripts/make_sample_data.py</span>")
        self.city_card.setText(
            f"<b>{c.name}, {c.state}</b><br><span style='color:#666'>Population "
            f"{c.population:,} · official city limits</span>{warn}")
        self.load_btn.setEnabled(have)
        self.load_btn.setText("Load")

    def _package_path(self) -> str:
        c = self._selected_city()
        sup = cities.support(c) if c else None
        if sup is None:
            return ""
        return os.path.join(os.path.dirname(sample_package()), sup.package)

    def load_package(self) -> None:
        path = self._package_path()
        if not path or not os.path.exists(path):
            self._error(f"Study package not found: {path}\n"
                        "Run scripts/make_sample_data.py first.")
            return
        try:
            QgsApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self.ctx = load_context(path)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._error(str(e))
            return
        finally:
            QgsApplication.restoreOverrideCursor()
        self.package = path
        self._show_quality(sibling_quality(path))
        self._parcel_info = self._build_parcel_info()
        self._add_package_layers(path)
        self._fill_districts()
        p = self.ctx.layers["parcels"]
        acq = int(p["is_acquirable"].fillna(False).astype(bool).sum()) \
            if "is_acquirable" in p else 0
        name = self._selected_city().name if self._selected_city() else "City"
        self.pkg_info.setText(f"✓ {name} loaded · {len(p):,} parcels, {acq:,} could become "
                              "parks")

    def _group(self, name: str, parent=None):
        root = parent or QgsProject.instance().layerTreeRoot()
        g = root.findGroup(name)
        if g is None:
            g = root.insertGroup(0, name) if parent is None else root.addGroup(name)
        return g

    def _add(self, layer, group, visible=True):
        if not layer.isValid():
            log(f"could not load {layer.name()}: {layer.source()}", Qgis.MessageLevel.Warning)
            return None
        QgsProject.instance().addMapLayer(layer, False)
        node = group.addLayer(layer)
        node.setItemVisibilityChecked(visible)
        return layer

    def _add_package_layers(self, path: str) -> None:
        proj = QgsProject.instance()
        root = proj.layerTreeRoot()
        old = root.findGroup(GROUP)
        if old is not None:
            for lyr in old.findLayers():
                proj.removeMapLayer(lyr.layerId())
            root.removeChildNode(old)
        top = root.insertGroup(0, GROUP)
        results = top.addGroup("Results")
        inputs = top.addGroup("Suitability")
        context = top.addGroup("Context")
        self._results_group = results
        crs = QgsCoordinateReferenceSystem(self.ctx.crs)
        self._pin_transforms(crs)
        # analysis runs in the city's metre CRS; the map is shown in Web Mercator when the
        # OSM basemap is on, so the tiles are drawn unwarped (vectors reproject exactly)
        proj.setCrs(QgsCoordinateReferenceSystem("EPSG:3857")
                    if self.basemap_chk.isChecked() else crs)
        self._study_layer = None

        def vec(name, title):
            return QgsVectorLayer(f"{path}|layername={name}", title, "ogr")

        names = set(self.ctx.layers)
        if "study_area" in names:
            lyr = self._add(vec("study_area", "Study area"), context)
            if lyr:
                styles.style_study_area(lyr)
                self._study_layer = lyr
        lyr = self._add(vec("parks", "Existing parks"), context)
        if lyr:
            lyr.setSubsetString('"is_baseline" = 1')
            styles.style_simple(lyr, *styles.EXISTING_PARK, 0.3)
        lyr = self._add(vec("buildings", "Buildings"), context)
        if lyr:
            styles.style_simple(lyr, "120,120,120,170", "90,90,90,200", 0.05)
        lyr = self._add(vec("parcels", "Parcels"), context, visible=False)
        if lyr:
            styles.style_simple(lyr, "0,0,0,0", "150,150,150,200", 0.1)
        if "zoning_districts" in names:
            lyr = self._add(vec("zoning_districts", "Zoning districts"), context)
            if lyr:
                styles.style_districts(lyr)

        thr = self.thr_slider.value() / 100
        tif = sibling_raster(path)
        if tif:
            r = self._add(QgsRasterLayer(tif, "Suitability (placeholder raster)"), inputs)
            if r:
                styles.style_suitability_raster(r, thr)
        if "suitability_polygons" in names:
            lyr = self._add(vec("suitability_polygons", "Suitability (placeholder polygons)"),
                            inputs, visible=False)
            if lyr:
                styles.style_suitability_polygons(lyr, thr)

        has_basemap = any(lyr.name() == "OpenStreetMap"
                          for lyr in proj.mapLayers().values())
        if self.basemap_chk.isChecked() and not has_basemap:  # add it once, ever
            url = ("type=xyz&url=https://tile.openstreetmap.org/{z}/{x}/{y}.png"
                   "&zmax=19&zmin=0")
            bm = QgsRasterLayer(url, "OpenStreetMap", "wms")
            if bm.isValid():
                proj.addMapLayer(bm, False)
                root.addLayer(bm)  # bottom of the tree
        self._refresh_suit_layers()
        if getattr(self, "_study_layer", None):
            self._zoom_to_layer(self._study_layer)

    def _fill_districts(self) -> None:
        tbl = self.district_list
        tbl.setRowCount(0)
        p = self.ctx.layers["parcels"]
        counts = p["zoning"].value_counts() if "zoning" in p else {}
        info = sibling_zoning_codes(self.package or "")
        codes = info.get("codes", {})
        for d in self.ctx.districts:
            r = tbl.rowCount()
            tbl.insertRow(r)
            c = codes.get(d, {})
            it = QTableWidgetItem(d)
            it.setData(Qt.ItemDataRole.UserRole, d)
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            meaning = c.get("name", "—")
            tip = f"{meaning} ({c['class']}): {c['summary']}" if c else "No description."
            m = QTableWidgetItem(meaning)
            n = QTableWidgetItem(f"{int(counts.get(d, 0)):,}")
            n.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for x in (it, m, n):
                x.setToolTip(tip)
            m.setFlags(Qt.ItemFlag.ItemIsEnabled)
            n.setFlags(Qt.ItemFlag.ItemIsEnabled)
            tbl.setItem(r, 0, it)
            tbl.setItem(r, 1, m)
            tbl.setItem(r, 2, n)
        tbl.resizeRowsToContents()
        if info.get("source"):
            url = info.get("source_url")
            link = f" <a href='{url}'>Ordinance</a>" if url else ""
            self.zoning_src.setText(f"{info['source']}{link} · hover a row for details")
        else:
            self.zoning_src.setText("")

    def _toggle_district_row(self, item) -> None:
        """Clicking anywhere on a row (not just the box) ticks/unticks it."""
        if item.column() == 0:
            return  # the checkbox handles itself
        box = self.district_list.item(item.row(), 0)
        box.setCheckState(Qt.CheckState.Unchecked if box.checkState() == Qt.CheckState.Checked
                          else Qt.CheckState.Checked)

    def _district_items(self):
        return [self.district_list.item(r, 0) for r in range(self.district_list.rowCount())]

    def _check_districts(self, which) -> None:
        for it in self._district_items():
            d = it.data(Qt.ItemDataRole.UserRole)
            on = which is None or (bool(which) and str(d).startswith(tuple(which)))
            it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _checked_districts(self):
        items = self._district_items()
        out = [it.data(Qt.ItemDataRole.UserRole) for it in items
               if it.checkState() == Qt.CheckState.Checked]
        if items and len(out) == len(items):
            return None  # all districts — also keeps parcels with no zoning
        return tuple(out)

    # ------------------------------------------------------------- suitability
    def _refresh_suit_layers(self, *_):
        cur = self.suit_combo.currentData()
        self.suit_combo.blockSignals(True)
        self.suit_combo.clear()
        layers = list(QgsProject.instance().mapLayers().values())
        for lyr in layers:
            if lyr.type() == Qgis.LayerType.Raster and lyr.providerType() == "gdal":
                self.suit_combo.addItem(f"▦ {lyr.name()}", lyr.id())
        for lyr in layers:
            if (lyr.type() == Qgis.LayerType.Vector
                  and lyr.geometryType() == Qgis.GeometryType.Polygon
                  and lyr.name().lower().startswith("suitab")):
                self.suit_combo.addItem(f"◆ {lyr.name()}", lyr.id())
        # any other polygon layer with a numeric field can be a suitability input too
        for lyr in layers:
            if (lyr.type() == Qgis.LayerType.Vector
                    and lyr.geometryType() == Qgis.GeometryType.Polygon
                    and not lyr.name().lower().startswith("suitab")
                    and lyr.name() not in ("Study area", "Existing parks", "Buildings",
                                           "Parcels", "Zoning districts")
                    and not lyr.name().startswith("Greenspace zones")):
                self.suit_combo.addItem(f"◇ {lyr.name()}", lyr.id())
        i = self.suit_combo.findData(cur) if cur else 0
        self.suit_combo.setCurrentIndex(max(i, 0))
        self.suit_combo.blockSignals(False)
        self._on_suit_changed()

    def _suit_layer(self):
        lid = self.suit_combo.currentData()
        return QgsProject.instance().mapLayer(lid) if lid else None

    def _on_suit_changed(self, *_):
        lyr = self._suit_layer()
        self.field_combo.clear()
        if lyr is not None and lyr.type() == Qgis.LayerType.Vector:
            names = [f.name() for f in lyr.fields() if f.isNumeric()]
            self.field_combo.addItems(names or ["(none — all suitable)"])
            if "score" in names:
                self.field_combo.setCurrentText("score")
            self.field_combo.setEnabled(True)
        else:
            self.field_combo.addItem("band 1")
            self.field_combo.setEnabled(False)

    def _preview_threshold(self) -> None:
        lyr = self._suit_layer()
        t = self.thr_slider.value() / 100
        if lyr is None:
            return
        if lyr.type() == Qgis.LayerType.Raster:
            styles.style_suitability_raster(lyr, t)
        elif self.field_combo.currentText() in [f.name() for f in lyr.fields()]:
            styles.style_suitability_polygons(lyr, t, self.field_combo.currentText())

    def _suit_spec(self):
        lyr = self._suit_layer()
        if lyr is None:
            raise ValueError("Choose a suitability layer (step 2).")
        # read everything here, on the GUI thread; the background task only computes
        if lyr.type() == Qgis.LayerType.Raster:
            from hcd_core.engine.zoning import read_suitability_raster

            return ("raster", read_suitability_raster(lyr.source()))
        field = self.field_combo.currentText()
        if field not in [f.name() for f in lyr.fields()]:
            field = None
        return ("polygons_gdf", layer_to_gdf(lyr), field)

    # ------------------------------------------------------------- params
    def params(self):
        from hcd_core.engine.zoning import ZoneParams

        target = None
        mode, val = self.target_mode.currentIndex(), self.target_val.value()
        if mode == 1:
            target = val
        elif mode == 2 and self.ctx is not None:
            base = self._baseline_park_ha()
            target = base * val / 100 if base else None
        return ZoneParams(
            threshold=self.thr_slider.value() / 100,
            eligible_districts=self._checked_districts(),
            acquirable_only=self.acq_chk.isChecked(),
            exclude_existing_parks=self.parks_chk.isChecked(),
            public_only=self.public_chk.isChecked(),
            building_setback_m=self.setback.value(),
            smooth_m=self.smooth.value(),
            min_zone_ha=self.min_ha.value(),
            min_width_m=self.min_w.value(),
            min_compactness=self.compact.value(),
            target_ha=target,
        )

    def _baseline_park_ha(self) -> float:
        import shapely

        p = self.ctx.layers["parks"]
        if "is_baseline" in p:
            p = p[p["is_baseline"].fillna(False).astype(bool)]
        if "in_study_area" in p:
            p = p[p["in_study_area"].fillna(False).astype(bool)]
        p = p.to_crs(self.ctx.crs)
        return float(shapely.union_all(p.geometry.to_numpy()).area / 1e4) if len(p) else 0.0

    # ------------------------------------------------------------- run
    def run(self) -> None:
        if self.ctx is None or self.package != self._package_path():
            self.load_package()
            if self.ctx is None:
                return
        try:
            spec = self._suit_spec()
            p = self.params()
        except Exception as e:  # noqa: BLE001
            self._error(str(e))
            return
        self.run_btn.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self._task = DelineateTask(self.ctx, spec, p, runs_dir(), self._done)
        self._task.progressChanged.connect(self._on_progress)
        QgsApplication.taskManager().addTask(self._task)

    def _on_progress(self, x) -> None:
        try:
            self.progress.setValue(int(x))
        except RuntimeError:  # dock already deleted (plugin reloaded mid-run)
            pass

    def _done(self, task: DelineateTask, ok: bool) -> None:
        self.run_btn.setEnabled(True)
        self.progress.setVisible(False)
        self._task = None
        if not ok:
            if task.error:
                log(task.error, Qgis.MessageLevel.Critical)
                self._error(task.error.strip().splitlines()[-1] +
                            "  (full trace: View ▸ Panels ▸ Log Messages ▸ HCD)")
            return
        try:
            task.write_outputs()
        except Exception:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._error("Could not save the search results (see Log Messages ▸ HCD)")
            return
        self.last_task = task
        self.last_suitable = task.suitable
        self._run_n += 1
        name = f"Greenspace zones · run {self._run_n}"
        lyr = QgsVectorLayer(f"{task.out_path}|layername=zones", name, "ogr")
        grp = getattr(self, "_results_group", None)
        try:
            grp.name()
        except (AttributeError, RuntimeError):
            grp = self._group(GROUP)
        # keep only the newest run visible
        for node in grp.findLayers():
            node.setItemVisibilityChecked(False)
        QgsProject.instance().addMapLayer(lyr, False)
        grp.insertLayer(0, lyr)
        styles.style_zones(lyr)
        self.zones_layer = lyr
        self._apply_filter()
        for b in (self.reval_btn, self.ba_btn, self.export_btn):
            b.setEnabled(True)
        self.ba_btn.setChecked(True)
        self._show_results(task.result.zones, task.result.summary, task.impact)
        self._activate_inspect()
        log(f"run {self._run_n}: {task.elapsed:.1f}s → {task.out_path}")
        self.iface.messageBar().pushMessage(
            TAG, f"{task.result.summary['n_proposed']} zones proposed "
                 f"({task.result.summary['proposed_ha']} ha) in {task.elapsed:.1f} s",
            level=Qgis.MessageLevel.Success, duration=5)

    # ------------------------------------------------------------- results
    def _show_results(self, zones, summary, impact) -> None:
        s = summary
        rows = []

        def row(label, value, note=""):
            note = f"<br><span style='color:#888; font-size:11px'>{note}</span>" if note else ""
            rows.append(f"<tr><td style='color:#666; padding:3px 12px 3px 0; "
                        f"vertical-align:top'>{label}</td><td style='padding:3px 0'>{value}"
                        f"{note}</td></tr>")

        row("New parks", f"<b style='color:#1565c0; font-size:14px'>{s['n_proposed']}</b> "
                         f"zones · <b>{s['proposed_ha']:.1f} ha</b>")
        if s.get("target_ha"):
            ok = s.get("target_met")
            row("Target", f"{s['target_ha']:.1f} ha · " +
                ("<span style='color:#2e7d32'>met</span>" if ok
                 else "<span style='color:#c62828'>not met</span>"))
        row("Park area", f"{s['baseline_park_ha']:.0f} ha → "
                         f"<b>+{(s.get('pct_increase') or 0):.0f}%</b>")
        if impact:
            row("Live ≤ 400 m from a park",
                f"{impact['pct_within_400m_before']:.0f}% → "
                f"<b>{impact['pct_within_400m_after']:.0f}%</b>",
                f"+{impact['residents_gaining_access']:,} residents (straight-line, best case)")
        if s.get("n_alternate"):
            row("Backups", f"{s['n_alternate']} zones",
                "pass every rule but weren't needed to reach the target")
        reasons = sorted(s.get("rejection_reasons", {}).items(), key=lambda kv: -kv[1])
        if s.get("n_rejected"):
            top = reasons[0][0] if reasons else ""
            row("Rejected", f"<span style='color:#c62828'>{s['n_rejected']} zones</span>",
                f"mostly: {top}" if top else "")
        self.summary.setText("<table cellspacing='0'>" + "".join(rows) + "</table>")
        self._fill_table()

    def _fill_table(self) -> None:
        lyr = self.zones_layer
        self.table.setRowCount(0)
        if lyr is None:
            return
        show_rej = self.show_rej.isChecked()
        feats = sorted(lyr.getFeatures(), key=lambda f: (
            {"proposed": 0, "alternate": 1}.get(py(f["status"]), 2), py(f["rank"]) or 9999,
            -(py(f["area_ha"]) or 0)))
        for f in feats:
            st = py(f["status"])
            if st == "rejected" and not show_rej:
                continue
            r = self.table.rowCount()
            self.table.insertRow(r)
            label = {"alternate": "backup"}.get(st, st)
            vals = [py(f["zone_id"]), label, py(f["area_ha"]), py(f["score"]),
                    py(f["zoning"]), py(f["issues"])]
            for c, val in enumerate(vals):
                if isinstance(val, float):
                    txt = f"{val:.2f}"
                else:
                    txt = "" if val is None else str(val)
                it = QTableWidgetItem(txt)
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, f.id())
                if c == 1:
                    color = {"proposed": "#1565c0", "alternate": "#5e92c9",
                             "rejected": "#c62828"}.get(st, "#000")
                    from qgis.PyQt.QtGui import QBrush, QColor

                    it.setForeground(QBrush(QColor(color)))
                if c == 4 and py(f["zoning_mix"]):
                    it.setToolTip(py(f["zoning_mix"]))
                if c == 5 and txt:
                    it.setToolTip(txt)
                self.table.setItem(r, c, it)

    def _apply_filter(self, *_):
        lyr = self.zones_layer
        if lyr is None:
            return
        lyr.setSubsetString("" if self.show_rej.isChecked() else "\"status\" != 'rejected'")
        self.table.setColumnHidden(5, not self.show_rej.isChecked())
        self._fill_table()

    def _zoom_to_selected(self) -> None:
        rows = {i.row() for i in self.table.selectedItems()}
        if not rows or self.zones_layer is None:
            return
        fids = [self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows]
        if len(fids) == 1:  # same as clicking the zone on the map
            self._activate_inspect()
            self._show_popup(self.zones_layer.getFeature(fids[0]), None)
            return
        self.zones_layer.selectByIds(fids)
        canvas = self.iface.mapCanvas()
        xf = QgsCoordinateTransform(self.zones_layer.crs(),
                                    canvas.mapSettings().destinationCrs(),
                                    QgsProject.instance())
        ext = xf.transformBoundingBox(self.zones_layer.boundingBoxOfSelected())
        ext.scale(1.5)
        canvas.setExtent(ext)
        canvas.refresh()

    def _pin_transforms(self, crs) -> None:
        """Tell QGIS which datum conversion to use between the city's CRS and the
        basemap's (WGS 84 / Web Mercator), so it never stops to ask. We pin the same
        operation PROJ/pyproj used when the study package was built (the first available
        one), so the basemap and our layers line up exactly as they did when prepared."""
        from qgis.core import QgsDatumTransform

        proj = QgsProject.instance()
        ctx = proj.transformContext()
        for other in ("EPSG:4326", "EPSG:3857"):
            src = QgsCoordinateReferenceSystem(other)
            for a, b in ((src, crs), (crs, src)):
                ops = [o for o in QgsDatumTransform.operations(a, b) if o.isAvailable]
                if ops:
                    ctx.addCoordinateOperation(a, b, ops[0].proj)
        proj.setTransformContext(ctx)

    def _show_quality(self, rows) -> None:
        if not rows:
            self.quality_lbl.setText("No accuracy report found for this study package.")
            return
        out = ["<table cellspacing='0'>"]
        for r in rows:
            out.append(
                f"<tr><td style='padding:4px 10px 4px 0; vertical-align:top'><b>{r['layer']}"
                f"</b></td><td style='padding:4px 0'>{r['source']}<br>"
                f"<span style='color:#888'>Position: {r['position']}</span><br>"
                f"{r['check']}</td></tr>")
        out.append("</table><p style='color:#888'>Planning-level screening data — zone edges "
                   "can differ from the basemap by a few metres. Check sites on the ground "
                   "or against survey data before acting.</p>")
        self.quality_lbl.setText("".join(out))

    # ------------------------------------------------------------- click popup
    def _build_parcel_info(self) -> dict:
        p = self.ctx.layers.get("parcels")
        if p is None or "parcel_id" not in p:
            return {}

        def col(c):
            return [py(v) for v in p[c]] if c in p else [None] * len(p)

        return {str(pid): {"address": a, "owner": o, "use": u, "public": bool(pub)}
                for pid, a, o, u, pub in zip(p["parcel_id"], col("address"), col("owner"),
                                             col("use_desc"), col("owner_is_public"),
                                             strict=False)}

    def _activate_inspect(self) -> None:
        canvas = self.iface.mapCanvas()
        if getattr(self, "_popup", None) is None:
            self._popup = ZonePopup(canvas)
            self._inspect_tool = ZoneInspectTool(canvas, lambda: self.zones_layer,
                                                 self._show_popup)
        canvas.setMapTool(self._inspect_tool)

    def _show_popup(self, f, pos) -> None:
        if getattr(self, "_popup", None) is None:
            self._activate_inspect()
        if f is None:
            self._popup.hide()
            if self.zones_layer is not None:
                self.zones_layer.removeSelection()
            return
        self.zones_layer.selectByIds([f.id()])
        avoid = self._zoom_to_feature(f)
        self._popup.show_beside(zone_html(f, getattr(self, "_parcel_info", {})), avoid)

    def _zoom_to_feature(self, f) -> QRect:
        """Zoom so the zone fills the middle of the map, leaving room for the card on
        the right; return the zone's on-screen box so the card can avoid it."""
        canvas = self.iface.mapCanvas()
        xf = QgsCoordinateTransform(self.zones_layer.crs(),
                                    canvas.mapSettings().destinationCrs(),
                                    QgsProject.instance())
        bb = xf.transformBoundingBox(f.geometry().boundingBox())
        pad = max(bb.width(), bb.height()) * 0.6 + 30
        ext = QgsRectangle(bb.xMinimum() - pad, bb.yMinimum() - pad,
                           bb.xMaximum() + pad, bb.yMaximum() + pad)
        # shift the view so the zone sits left of centre (the card goes top-right)
        ext = QgsRectangle(ext.xMinimum() + ext.width() * 0.22, ext.yMinimum(),
                           ext.xMaximum() + ext.width() * 0.22, ext.yMaximum())
        canvas.setExtent(ext)
        canvas.refresh()
        m2p = canvas.getCoordinateTransform()
        a = m2p.transform(bb.xMinimum(), bb.yMaximum())
        b = m2p.transform(bb.xMaximum(), bb.yMinimum())
        return QRect(QPoint(int(a.x()), int(a.y())), QPoint(int(b.x()), int(b.y()))).normalized()

    def _zoom_to_layer(self, lyr) -> None:
        canvas = self.iface.mapCanvas()
        xf = QgsCoordinateTransform(lyr.crs(), canvas.mapSettings().destinationCrs(),
                                    QgsProject.instance())
        ext = xf.transformBoundingBox(lyr.extent())
        ext.scale(1.05)
        canvas.setExtent(ext)
        canvas.refresh()

    def _toggle_after(self, on: bool) -> None:
        if self.zones_layer is None:
            return
        node = QgsProject.instance().layerTreeRoot().findLayer(self.zones_layer.id())
        if node:
            node.setItemVisibilityChecked(on)
        self.ba_btn.setText("Showing: After" if on else "Showing: Before")

    def _on_layers_removed(self, ids) -> None:
        if self.zones_layer is not None:
            try:
                if self.zones_layer.id() in ids:
                    self.zones_layer = None
                    self.table.setRowCount(0)
            except RuntimeError:  # C++ object already deleted
                self.zones_layer = None
        self._refresh_suit_layers()

    # ------------------------------------------------------------- edit loop
    def revalidate(self) -> None:
        """Hand edits → recompute attributes → validation gate → write back."""
        from hcd_core.engine.zoning.delineate import (
            _baseline_parks,
            attribute_zones,
            validate_zones,
        )

        lyr, ctx = self.zones_layer, self.ctx
        if lyr is None or ctx is None:
            return
        if lyr.isEditable() and not lyr.commitChanges():
            self._error("Could not save edits: " + "; ".join(lyr.commitErrors()))
            return
        subset = lyr.subsetString()
        lyr.setSubsetString("")
        try:
            p = self.params()
            gdf = layer_to_gdf(lyr)
            if len(gdf) == 0:
                return
            gdf = gdf[gdf.geometry.notna()]
            gdf = gdf.to_crs(ctx.crs)
            prk = _baseline_parks(ctx.layers.get("parks"), ctx.crs)
            z = attribute_zones(gdf, self.last_suitable, ctx.layers["parcels"].to_crs(ctx.crs),
                                prk)
            z = validate_zones(z, p, buildings=ctx.layers.get("buildings"), parks=prk,
                               study_area=ctx.study_area_wgs84, crs=ctx.crs,
                               eligible_districts=p.eligible_districts)
            # ids for new polygons; status follows the gate, ranks are left as they were
            used = [int(str(x)[1:]) for x in z["zone_id"].dropna()
                    if str(x).startswith("N") and str(x)[1:].isdigit()]
            nxt = max(used, default=0) + 1
            for fid in z.index[z["zone_id"].isna()]:
                z.at[fid, "zone_id"] = f"N{nxt:02d}"  # hand-drawn
                nxt += 1
            prev = z["status"].fillna("")
            z["status"] = [("rejected" if not ok else (s if s in ("proposed", "alternate")
                            else "proposed")) for ok, s in zip(z["valid"], prev, strict=True)]
            z["area_ha"] = z["area_ha"].round(3)
            z["compactness"] = z["compactness"].round(2)

            fields = lyr.fields()
            cols = ["zone_id", "status", "area_ha", "score", "zoning", "zoning_mix",
                    "n_parcels", "n_public", "parcel_ids", "compactness", "min_width_ok",
                    "dist_to_park_m", "valid", "issues"]
            changes = {}
            for fid, row in z.iterrows():
                changes[int(fid)] = {fields.indexOf(c): py(row[c]) for c in cols
                                     if fields.indexOf(c) >= 0}
            if not lyr.dataProvider().changeAttributeValues(changes):
                raise RuntimeError("provider refused attribute update")
            lyr.reload()
            # summary + access
            from hcd_core.engine.zoning.delineate import summarise

            s = summarise(z, prk, p)
            impact = None
            sa = ctx.known_study_area
            if sa is not None and "demographics" in ctx.layers:
                from hcd_core.engine.zoning.impact import access_before_after

                impact = access_before_after(ctx.layers["parks"], z, ctx.layers["demographics"],
                                             sa)
            lyr.setSubsetString(subset)
            self._show_results(z, s, impact)
            bad = int((~z["valid"]).sum())
            self.iface.messageBar().pushMessage(
                TAG, f"Re-validated {len(z)} zones — {bad} fail the gate",
                level=Qgis.MessageLevel.Warning if bad else Qgis.MessageLevel.Success,
                duration=5)
        except Exception:  # noqa: BLE001
            lyr.setSubsetString(subset)
            log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._error("Re-validation failed (see Log Messages ▸ HCD)")

    # ------------------------------------------------------------- export
    def export(self) -> None:
        lyr = self.zones_layer
        if lyr is None:
            return
        default = os.path.join(os.path.expanduser("~"), "hcd_proposal.gpkg")
        path, _ = QFileDialog.getSaveFileName(self, "Export proposal", default,
                                              "GeoPackage (*.gpkg)")
        if not path:
            return
        if not path.endswith(".gpkg"):
            path += ".gpkg"
        subset = lyr.subsetString()
        lyr.setSubsetString("")
        try:
            gdf = layer_to_gdf(lyr)
        finally:
            lyr.setSubsetString(subset)
        if os.path.exists(path):
            os.remove(path)
        gdf[gdf["status"] == "proposed"].to_file(path, layer="proposed_zones", driver="GPKG")
        gdf.to_file(path, layer="all_zones", driver="GPKG")
        meta = {"package": self.package, "params": self.params().to_dict(),
                "summary_html": self.summary.text()}
        with open(path.replace(".gpkg", ".json"), "w") as f:
            json.dump(meta, f, indent=2, default=str)
        self.iface.messageBar().pushMessage(TAG, f"Exported to {path}",
                                            level=Qgis.MessageLevel.Success, duration=6)

    # ------------------------------------------------------------- misc
    def _error(self, msg: str) -> None:
        self.iface.messageBar().pushMessage(TAG, msg, level=Qgis.MessageLevel.Critical,
                                            duration=10)

    def closeEvent(self, e):
        super().closeEvent(e)

    def cleanup(self) -> None:
        """Called on plugin unload/reload: leave nothing behind that points at this dock."""
        if self._task is not None:
            self._task.on_done = None
            try:
                self._task.progressChanged.disconnect(self._on_progress)
            except (TypeError, RuntimeError):
                pass
            self._task.cancel()
            self._task = None
        tool = getattr(self, "_inspect_tool", None)
        if tool is not None and self.iface.mapCanvas().mapTool() is tool:
            self.iface.mapCanvas().unsetMapTool(tool)
        if getattr(self, "_popup", None) is not None:
            self._popup.deleteLater()
            self._popup = None
        for sig, slot in ((QgsProject.instance().layersAdded, self._refresh_suit_layers),
                          (QgsProject.instance().layersRemoved, self._on_layers_removed)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
