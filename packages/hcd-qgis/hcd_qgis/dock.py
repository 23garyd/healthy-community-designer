"""The Healthy Community Designer dock — a step-by-step wizard (one page per step):

  city → study area (whole city or a community, decision 0011) → data check →
  suitability → eligible land → rules & target → search → results, edits & export →
  design with AI (Claude proposes edits, the planner applies them; decision 0014).

The page list is ``PAGES`` below; each page's widgets are built by its ``_page_*`` method
and its Next button is gated by its ``_ready_*`` check, so steps can be reordered or
regrouped without touching the logic.

Qt5/Qt6 portable (decision 0006): qgis.PyQt imports only, fully scoped enums.
"""
from __future__ import annotations

import html
import json
import os
import traceback

from hcd_core.models import cities
from hcd_core.models.community import PRESETS, presets_for
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapLayerProxyModel,
    QgsMessageLog,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import QPoint, QRect, Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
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
    QRadioButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import styles
from .ask_panel import AskPanel
from .assistant_panel import AssistantPanel
from .popup import PickFeatureTool, ZoneInspectTool, ZonePopup, zone_html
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
from .settings import DEFAULTS, TARGET_MODES, DockSettings
from .tasks import DelineateTask
from .wizard import Wizard, WizardPage, section

TAG = "HCD"
GROUP = "Healthy Community Designer"
RESIDENTIAL_MX = ("R", "MX")  # district-code prefixes for the "Res + MX" preset

#: The wizard, in order: (key, title, page builder, Next gate, on Next, on enter).
#: Reorder or regroup steps here; the methods named are on HcdDock.
PAGES = (
    ("city", "Choose a city", "_page_city", "_ready_city", "_load_if_needed", None),
    ("area", "Study area", "_page_area", "_ready_area", "_apply_area", "_enter_area"),
    ("data", "Data sources and accuracy", "_page_data", None, None, None),
    ("suit", "Suitability", "_page_suit", "_ready_suit", None, None),
    ("land", "Eligible land", "_page_land", "_ready_land", None, None),
    ("rules", "Zone rules and target", "_page_rules", None, None, None),
    ("search", "Search", "_page_search", "_ready_search", None, "_describe_settings"),
    ("review", "Results, edits and export", "_page_review", None, None, None),
    ("assist", "Design with AI", "_page_assist", "_ready_assist", None, "_enter_assist"),
)


#: features held back from the v0.1 interface (decision 0016); HCD_DEV_FEATURES=1 shows them
DEV_FEATURES = os.environ.get("HCD_DEV_FEATURES") == "1"


class NoWheelSpinBox(QDoubleSpinBox):
    """Spin box that ignores the scroll wheel / trackpad, so scrolling the panel never
    changes a value by accident. Type a value or use the arrows instead."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, e):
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
        self._results_area = None    # study-area key the shown results belong to
        self._custom_area = None     # community from a boundary layer (decision 0011)
        self._tracts_layer = None
        self._community_layer = None
        self._study_layer = None
        self._edited: dict = {}      # zone id → proposals standing for it now (0020)
        self._shown = None           # (zones, summary, impact) on the Results page
        self._build_ui()
        QgsProject.instance().layersAdded.connect(self._refresh_suit_layers)
        QgsProject.instance().layersRemoved.connect(self._on_layers_removed)

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        self.wizard = Wizard()
        for key, title, build, ready, on_next, on_enter in PAGES:
            widget = getattr(self, build)()
            self.wizard.add_page(WizardPage(
                key, title, widget,
                ready=getattr(self, ready) if ready else None,
                on_next=getattr(self, on_next) if on_next else None,
                on_enter=getattr(self, on_enter) if on_enter else None))
        self.ask = AskPanel(self)
        self.wizard.set_helper(self.ask)
        self.ask.resized.connect(self._fit_ask)
        self.wizard.finish()
        self.wizard.pageChanged.connect(self._on_page_changed)
        self._show_ask(self.wizard.index)
        self.setWidget(self.wizard)
        self.setMinimumWidth(360)
        self._refresh_suit_layers()
        self._refresh()

    # ------------------------------------------------------------ Ask Claude (0019)
    def _show_ask(self, i: int) -> None:
        key = self.wizard.pages[i].key
        self.ask.setVisible(key != "assist")   # step 9 is a chat itself
        if key != "assist":
            self.ask.show_step(key)

    def _fit_ask(self) -> None:
        """Give Ask Claude the room it needs: a strip of questions at first, up to half of
        the panel once there is an answer to read."""
        if not self.ask.isHidden():
            self.wizard.set_helper_height(self.ask.wanted_height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if getattr(self, "ask", None) is not None and not self.ask.has_answers:
            self._fit_ask()

    def take_to_design(self, request: str) -> str | None:
        """A change asked for on the Results page is carried out on step 9 (0020).
        → why not, if it can't be."""
        ok = self._ready_assist()
        if ok is not True:
            return str(ok)
        self.wizard.go_to("assist")
        self.assist.send(request)
        return None

    def show_edited_zones(self, edited: dict) -> None:
        """Zones reshaped on step 9: the design layer shows them, so the search's original
        is not drawn, and the zone card and export say what became of them."""
        self._edited = edited
        lyr = self._live(self.zones_layer)
        if lyr is not None and lyr.customProperty("hcd_edited", "") != ",".join(sorted(edited)):
            lyr.setCustomProperty("hcd_edited", ",".join(sorted(edited)))
            styles.style_zones(lyr, edited)
            self._redraw_map()

    def _redraw_map(self) -> None:
        """Draw every layer afresh. QGIS keeps a picture of each layer, and a redraw that
        was under way when a layer changed puts the *old* picture back when it finishes: so
        clear them now, and once more when the current redraw is done."""
        canvas = self.iface.mapCanvas()

        def again() -> None:
            try:
                canvas.mapCanvasRefreshed.disconnect(again)
            except (TypeError, RuntimeError):
                return
            canvas.clearCache()
            canvas.refresh()

        canvas.mapCanvasRefreshed.connect(again)
        canvas.clearCache()
        canvas.refresh()

    def _on_zone_selection(self, *_) -> None:
        if self.wizard.current.key == "review":
            self.ask.refresh_suggestions()

    def _refresh(self, *_) -> None:
        """Re-check whether Next is allowed (wired to every control that matters)."""
        w = getattr(self, "wizard", None)
        if w is not None and w.pages:
            w.refresh()

    @staticmethod
    def _small(text: str = "", color: str = "#888") -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setStyleSheet(f"color:{color}; font-size:12px")
        return lbl

    # 1 · city ------------------------------------------------------------------------
    def _page_city(self) -> QWidget:
        w, v = section("Parks and green spaces make neighbourhoods healthier. This tool finds "
                       "land where a new one would help most and could realistically be "
                       "built. Start by choosing a city.")
        self.state_combo = QComboBox()
        self.state_combo.addItems(cities.states())
        v.addWidget(self.state_combo)
        self.city_search = QLineEdit()
        self.city_search.setPlaceholderText("Search cities…")
        self.city_search.setClearButtonEnabled(True)
        v.addWidget(self.city_search)
        self.city_list = QListWidget()
        self.city_list.setMinimumHeight(140)
        self.city_list.setToolTip("Every US city is listed; cities with a verified study "
                                  "package can be selected. More cities are coming.")
        v.addWidget(self.city_list, 1)
        self.city_card = QLabel()
        self.city_card.setWordWrap(True)
        self.city_card.setTextFormat(Qt.TextFormat.RichText)
        self.city_card.setStyleSheet("background:#f4f4f4; color:#222; border-radius:4px; "
                                     "padding:8px")
        v.addWidget(self.city_card)
        self.basemap_chk = QCheckBox("OpenStreetMap basemap")
        self.basemap_chk.setChecked(True)
        v.addWidget(self.basemap_chk)
        self.pkg_info = self._small(color="#2e7d32")
        v.addWidget(self.pkg_info)
        self.state_combo.currentTextChanged.connect(self._refresh_cities)
        self.city_search.textChanged.connect(self._refresh_cities)
        self.city_list.currentItemChanged.connect(self._on_city_changed)
        self.state_combo.setCurrentText("New York")
        self._refresh_cities()
        return w

    def _ready_city(self):
        c = self._selected_city()
        if c is None or cities.support(c) is None:
            return "Choose a city. Only Syracuse, NY is available in this version."
        if not os.path.exists(self._package_path()):
            return "This city's study package is missing (see the note above)."
        return True

    def _load_if_needed(self) -> bool:
        """Next on the city page loads the city (once; going Back and Next again keeps
        the loaded layers)."""
        if self.ctx is None or self.package != self._package_path():
            self.load_package()
        return self.ctx is not None and self.package == self._package_path()

    # 2 · study area ------------------------------------------------------------------
    def _page_area(self) -> QWidget:
        w, v = section("Search the whole city, or a community inside it. A community of a "
                       "few census tracts is easier to study in detail, and searches take "
                       "seconds instead of a minute.")
        self.whole_rb = QRadioButton("Whole city")
        self.comm_rb = QRadioButton("A community")
        self.whole_rb.setChecked(True)
        v.addWidget(self.whole_rb)
        v.addWidget(self.comm_rb)

        self.comm_box = QWidget()
        c = QVBoxLayout(self.comm_box)
        c.setContentsMargins(18, 0, 0, 0)
        form = QFormLayout()
        self.preset_combo = QComboBox()
        self.preset_combo.setToolTip("A ready-made community, or your own set of tracts")
        form.addRow("Start from", self.preset_combo)
        self.comm_name = QLineEdit()
        self.comm_name.setPlaceholderText("Name shown on results, e.g. Near Westside")
        form.addRow("Name", self.comm_name)
        c.addLayout(form)
        self.preset_note = self._small()
        c.addWidget(self.preset_note)

        tl = QLabel("Census tracts — tick them here, or press Pick on map and click them")
        tl.setWordWrap(True)
        c.addWidget(tl)
        self.tract_tbl = QTableWidget(0, 3)
        self.tract_tbl.setHorizontalHeaderLabels(["Tract", "Residents", "km²"])
        self.tract_tbl.verticalHeader().setVisible(False)
        self.tract_tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tract_tbl.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        th = self.tract_tbl.horizontalHeader()
        th.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tract_tbl.setMinimumHeight(160)
        self.tract_tbl.itemChanged.connect(self._on_tract_changed)
        self.tract_tbl.itemClicked.connect(self._toggle_tract_row)
        c.addWidget(self.tract_tbl, 1)
        row = QHBoxLayout()
        self.pick_btn = QPushButton("Pick on map")
        self.pick_btn.setCheckable(True)
        self.pick_btn.setToolTip("Click tracts on the map to add or remove them")
        self.pick_btn.toggled.connect(self._toggle_pick)
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: self._set_tracts(()))
        row.addWidget(self.pick_btn)
        row.addWidget(clear)
        row.addStretch(1)
        c.addLayout(row)

        c.addWidget(self._small("Or use your own boundary — the selected features of a "
                                "polygon layer, e.g. a neighbourhood outline:"))
        row = QHBoxLayout()
        self.bound_combo = QgsMapLayerComboBox()
        lf = getattr(Qgis, "LayerFilter", None)
        self.bound_combo.setFilters(lf.PolygonLayer if lf is not None
                                    else QgsMapLayerProxyModel.Filter.PolygonLayer)
        self.bound_combo.setAllowEmptyLayer(True)
        self.bound_combo.setLayer(None)
        self.bound_btn = QPushButton("Use boundary")
        self.bound_btn.clicked.connect(self._use_boundary_layer)
        row.addWidget(self.bound_combo, 1)
        row.addWidget(self.bound_btn)
        c.addLayout(row)
        self.bound_lbl = self._small(color="#185fa5")
        c.addWidget(self.bound_lbl)
        v.addWidget(self.comm_box, 1)

        self.area_info = QLabel()
        self.area_info.setWordWrap(True)
        self.area_info.setTextFormat(Qt.TextFormat.RichText)
        self.area_info.setStyleSheet("background:#f4f4f4; color:#222; border-radius:4px; "
                                     "padding:8px")
        v.addWidget(self.area_info)
        self.comm_rb.toggled.connect(self._on_scope_changed)
        self.preset_combo.activated.connect(self._on_preset_chosen)
        self._on_scope_changed()
        return w

    def _ready_area(self):
        if not self.comm_rb.isChecked():
            return True
        if self._custom_area is not None or self._checked_tracts():
            return True
        return ("Tick at least one census tract (in the list or on the map), or use a "
                "boundary layer.")

    # 3 · data check ------------------------------------------------------------------
    def _page_data(self) -> QWidget:
        w, v = section("Where each layer comes from and how accurate it is. Results are "
                       "only as good as these inputs.")
        self.quality_lbl = QLabel("Load a city to see its data sources.")
        self.quality_lbl.setWordWrap(True)
        self.quality_lbl.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.quality_lbl)
        v.addStretch(1)
        return w

    # 4 · suitability -----------------------------------------------------------------
    def _page_suit(self) -> QWidget:
        w, v = section("Which land is suitable for a park, from 0 (not at all) to 1 (very). "
                       "Only cells at or above the threshold can become part of a zone.")
        f = QFormLayout()
        self.suit_combo = QComboBox()
        self.suit_combo.currentIndexChanged.connect(self._on_suit_changed)
        f.addRow("Layer", self.suit_combo)
        self.field_combo = QComboBox()
        f.addRow("Score field", self.field_combo)
        row = QHBoxLayout()
        self.thr_slider = QSlider(Qt.Orientation.Horizontal)
        self.thr_slider.setRange(0, 100)
        self.thr_slider.setValue(round(DEFAULTS.threshold * 100))
        self.thr_label = QLabel(f"{DEFAULTS.threshold:.2f}")
        self.thr_label.setFixedWidth(34)
        self.thr_slider.valueChanged.connect(
            lambda x: self.thr_label.setText(f"{x / 100:.2f}"))
        self.thr_slider.sliderReleased.connect(self._preview_threshold)
        row.addWidget(self.thr_slider)
        row.addWidget(self.thr_label)
        f.addRow("Threshold", row)
        v.addLayout(f)
        v.addWidget(self._small("Cells below the threshold are shown dark purple on the map. "
                                "The sample surface is a PLACEHOLDER until the scoring "
                                "project delivers. In a community, scores keep their "
                                "whole-city meaning.", "#a86d00"))
        v.addStretch(1)
        return w

    def _ready_suit(self):
        return True if self._suit_layer() is not None else \
            "Choose a suitability layer (add a raster or a polygon layer with a score)."

    # 5 · eligible land ---------------------------------------------------------------
    def _page_land(self) -> QWidget:
        w, v = section("Which land may become a park. Untick zoning districts to leave "
                       "them out.")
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
        self.district_list.itemClicked.connect(self._toggle_district_row)
        self.district_list.itemChanged.connect(self._refresh)
        v.addWidget(self.district_list, 1)
        self.zoning_src = self._small()
        self.zoning_src.setOpenExternalLinks(True)
        v.addWidget(self.zoning_src)
        row = QHBoxLayout()
        for label, fn in (("All", lambda: self._check_districts(None)),
                          ("None", lambda: self._check_districts(())),
                          ("Res + MX", lambda: self._check_districts(RESIDENTIAL_MX))):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        self.acq_chk = QCheckBox("Acquirable parcels only")
        self.acq_chk.setChecked(DEFAULTS.acquirable_only)
        self.acq_chk.setToolTip("Vacant, not built on, not housing and not already a park "
                                "(criterion 4).")
        v.addWidget(self.acq_chk)
        self.public_chk = QCheckBox("Publicly owned land only")
        self.public_chk.setToolTip("Only parcels owned by a public body (city, county, state, "
                                   "land bank) — the easiest land to "
                                   "turn into a park, because no purchase from a private owner "
                                   "is needed.")
        self.public_chk.setChecked(DEFAULTS.public_only)
        v.addWidget(self.public_chk)
        self.parks_chk = QCheckBox("Exclude existing parks")
        self.parks_chk.setChecked(DEFAULTS.exclude_existing_parks)
        v.addWidget(self.parks_chk)
        return w

    def _ready_land(self):
        items = self._district_items()
        if items and not any(it.checkState() == Qt.CheckState.Checked for it in items):
            return "Tick at least one zoning district."
        return True

    # 6 · rules & target --------------------------------------------------------------
    def _page_rules(self) -> QWidget:
        w, v = section("Every zone must pass these rules (the validation gate), and the "
                       "search stops once the target is reached.")
        g4 = QGroupBox("Zone rules")
        f4 = QFormLayout(g4)
        f4.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        d = DEFAULTS
        self.min_ha = self._dspin(0.05, 20, d.min_zone_ha, 0.05, " ha")
        self.min_w = self._dspin(0, 200, d.min_width_m, 1, " m")
        self.setback = self._dspin(0, 50, d.building_setback_m, 0.5, " m")
        self.road_setback = self._dspin(0, 50, d.road_setback_m, 0.5, " m")
        self.road_setback.setToolTip("Distance kept from the street: measured from the "
                                     "parcel edges that face a street (the right-of-way "
                                     "line), not from the road centreline.")
        self.absorb_gap = self._dspin(0, 100, d.absorb_gap_m, 1, " m")
        self.absorb_gap.setToolTip("A zone below the minimum size is merged into a larger "
                                   "zone up to this far away, across eligible land only — "
                                   "never across a street or through a building. 0 = off.")
        self.smooth = self._dspin(0, 30, d.smooth_m, 0.5, " m")
        self.compact = self._dspin(0, 1, d.min_compactness, 0.05, "")
        f4.addRow("Minimum zone size", self.min_ha)
        f4.addRow("Minimum width", self.min_w)
        f4.addRow("Building setback", self.setback)
        f4.addRow("Road setback", self.road_setback)
        if DEV_FEATURES:   # held back in v0.1: it had no effect on real data (0016)
            f4.addRow("Merge small zones within", self.absorb_gap)
        else:
            self.absorb_gap.setVisible(False)
        f4.addRow("Edge smoothing", self.smooth)
        f4.addRow("Minimum compactness", self.compact)
        v.addWidget(g4)
        g5 = QGroupBox("Target")
        f5 = QHBoxLayout(g5)
        self.target_mode = QComboBox()
        self.target_mode.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.target_mode.setMinimumContentsLength(12)
        self.target_mode.addItems(["Every valid zone", "Add area (ha)",
                                   "Increase park area by (%)"])
        self.target_val = self._dspin(0, 1000, DEFAULTS.target_value, 0.5, "")
        self.target_mode.setCurrentIndex(TARGET_MODES.index(DEFAULTS.target_mode))
        self.target_val.setEnabled(self.target_mode.currentIndex() > 0)
        self.target_mode.currentIndexChanged.connect(
            lambda i: self.target_val.setEnabled(i > 0))
        f5.addWidget(self.target_mode, 2)
        f5.addWidget(self.target_val, 1)
        v.addWidget(g5)
        v.addStretch(1)
        return w

    # 7 · search ----------------------------------------------------------------------
    def _page_search(self) -> QWidget:
        w, v = section("Check the settings, then search. You can go Back to change any of "
                       "them.")
        self.settings_lbl = QLabel()
        self.settings_lbl.setWordWrap(True)
        self.settings_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.settings_lbl.setStyleSheet("background:#f4f4f4; color:#222; border-radius:4px; "
                                        "padding:8px")
        v.addWidget(self.settings_lbl)
        self.run_btn = QPushButton("Search")
        self.run_btn.setToolTip("Search the study area for greenspace zones that pass every "
                                "rule")
        self.run_btn.setStyleSheet("QPushButton{background:#2e7d32;color:white;"
                                   "font-weight:bold;padding:8px}"
                                   "QPushButton:disabled{background:#9e9e9e}")
        self.run_btn.clicked.connect(lambda *_: self.run())   # not clicked(bool) → navigate
        v.addWidget(self.run_btn)
        reuse = QPushButton("Reuse settings from an export…")
        reuse.setFlat(True)
        reuse.setStyleSheet("color:#185fa5; text-align:left")
        reuse.setToolTip("Load the settings saved next to an exported proposal (.json)")
        reuse.clicked.connect(self._load_settings_file)
        v.addWidget(reuse)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        v.addWidget(self.progress)
        v.addStretch(1)
        return w

    def _ready_search(self):
        if self._task is not None:
            return "Searching…"
        if self.last_task is None or self._results_area != self._area_key():
            return "Press Search. The results open when it finishes."
        return True

    # 8 · review & export -------------------------------------------------------------
    def _page_review(self) -> QWidget:
        w, v = section(None)
        self.summary = QLabel("Press Search to find candidate greenspace zones.")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.summary)
        self.show_rej = QCheckBox("Show rejected zones")
        self.show_rej.toggled.connect(self._apply_filter)
        v.addWidget(self.show_rej)
        v.addWidget(self._small("Click a zone on the map, or a row below, to see its details "
                                "and parcels.", "#185fa5"))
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
        v.addWidget(self.table, 1)

        g = QGroupBox("Edit and check")
        e = QVBoxLayout(g)
        e.addWidget(self._small("Reshape zones or draw new ones with QGIS's editing tools, "
                                "then re-validate: every zone is re-checked against the same "
                                "rules."))
        row = QHBoxLayout()
        self.edit_btn = QPushButton("Edit zones")
        self.edit_btn.setToolTip("Turn on editing for the zones layer")
        self.edit_btn.clicked.connect(self._start_editing)
        self.reval_btn = QPushButton("Re-validate edits")
        self.reval_btn.setToolTip("Commit edits to the zones layer, recompute attributes "
                                  "and re-run the validation gate. New polygons you draw "
                                  "get IDs and attributes too.")
        self.reval_btn.clicked.connect(self.revalidate)
        self.ba_btn = QPushButton("Before / After")
        self.ba_btn.setCheckable(True)
        self.ba_btn.setChecked(True)
        self.ba_btn.toggled.connect(self._toggle_after)
        for b in (self.edit_btn, self.reval_btn):
            row.addWidget(b)
        e.addLayout(row)
        v.addWidget(g)
        row = QHBoxLayout()
        row.addWidget(self.ba_btn)
        row.addStretch(1)
        self.export_btn = QPushButton("Export…")
        self.export_btn.clicked.connect(self.export)
        row.addWidget(self.export_btn)
        v.addLayout(row)
        for b in (self.edit_btn, self.reval_btn, self.ba_btn, self.export_btn):
            b.setEnabled(False)
        return w

    def _page_assist(self) -> QWidget:
        self.assist = AssistantPanel(self)
        return self.assist

    def _ready_assist(self):
        if self.ctx is None:
            return "Load a city first."
        if not self.ctx.is_community and not DEV_FEATURES:
            # held back in v0.1 (decision 0016): city-wide dry runs take ~30 s and stall QGIS
            return ("Design with AI works on a community. Go back to step 2 (Study area), "
                    "choose “A community”, and search again.")
        return True

    def _enter_assist(self) -> None:
        self.assist.on_enter()

    @staticmethod
    def _dspin(lo, hi, val, step, suffix) -> QDoubleSpinBox:
        s = NoWheelSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(2)
        s.setSingleStep(step)
        s.setValue(val)
        s.setSuffix(suffix)
        return s

    def _on_page_changed(self, i: int) -> None:
        if self.wizard.pages[i].key != "area" and getattr(self, "pick_btn", None) is not None:
            self.pick_btn.setChecked(False)  # hand the map back to the user
        self._show_ask(i)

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
            self._refresh()
            return
        path = self._package_path()
        have = os.path.exists(path)
        warn = ("" if have else "<br><span style='color:#a85c00'>Study package missing — run "
                "scripts/fetch_city_sample.py and scripts/make_sample_data.py</span>")
        loaded = self.ctx is not None and self.package == path
        nxt = ("<br><span style='color:#2e7d32'>Loaded.</span>" if loaded else
               "<br><span style='color:#666'>Press Next to load it.</span>" if have else "")
        self.city_card.setText(
            f"<b>{c.name}, {c.state}</b><br><span style='color:#666'>Population "
            f"{c.population:,} · official city limits</span>{warn}{nxt}")
        self._refresh()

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
                        "The plugin ZIP from the GitHub release includes it — reinstall "
                        "from that ZIP. (In a code checkout: unzip "
                        "hcd-sample-data-syracuse.zip into data/samples.)")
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
        self._custom_area = None
        self._tracts_layer = self._community_layer = None
        self._show_quality(sibling_quality(path))
        self._parcel_info = self._build_parcel_info()
        self._add_package_layers(path)
        self._fill_districts()
        self._clear_results("Press Search to find candidate greenspace zones.")
        self.bound_lbl.setText("")
        self.whole_rb.setChecked(True)
        self._fill_tracts()
        p = self.ctx.layers["parcels"]
        acq = int(p["is_acquirable"].fillna(False).astype(bool).sum()) \
            if "is_acquirable" in p else 0
        name = self._selected_city().name if self._selected_city() else "City"
        self.pkg_info.setText(f"✓ {name} loaded · {len(p):,} parcels, {acq:,} could become "
                              "parks")
        self._on_city_changed()
        if getattr(self, "wizard", None) is not None:
            self.wizard.reset_progress(0)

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
        self._context_group = context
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
            lyr = self._add(vec("study_area", "City limits"), context)
            if lyr:
                styles.style_study_area(lyr)
                self._study_layer = lyr
        self._add_tracts_layer(context)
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
        """One row per zoning district, with its parcel count in the current study area.
        Ticks survive a refill (e.g. after switching to a community)."""
        tbl = self.district_list
        before = {it.data(Qt.ItemDataRole.UserRole): it.checkState()
                  for it in self._district_items()}
        tbl.blockSignals(True)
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
            it.setCheckState(before.get(d, Qt.CheckState.Checked))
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
        tbl.blockSignals(False)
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

    # ------------------------------------------------------------- study area (0011)
    def _area_key(self):
        return self.ctx.study_area_key if self.ctx is not None else None

    def _city_area(self):
        return self.ctx.whole_city.area if self.ctx is not None else None

    def _fill_tracts(self) -> None:
        tbl = self.tract_tbl
        tbl.blockSignals(True)
        tbl.setRowCount(0)
        t = self.ctx.tracts() if self.ctx is not None else None
        if t is not None:
            for _, r in t.iterrows():
                i = tbl.rowCount()
                tbl.insertRow(i)
                tip = (f"{r['name']}: {int(r['n_block_groups'])} block groups, "
                       f"{100 * r['share_in_city']:.0f}% inside the city limits")
                it = QTableWidgetItem(r["name"])
                it.setData(Qt.ItemDataRole.UserRole, r["tract"])
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Unchecked)
                pop = QTableWidgetItem(f"{int(r['population']):,}")
                km2 = QTableWidgetItem(f"{r['area_km2']:.2f}")
                for x in (pop, km2):
                    x.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    x.setFlags(Qt.ItemFlag.ItemIsEnabled)
                for x in (it, pop, km2):
                    x.setToolTip(tip)
                tbl.setItem(i, 0, it)
                tbl.setItem(i, 1, pop)
                tbl.setItem(i, 2, km2)
        tbl.blockSignals(False)
        self.preset_combo.clear()
        city = self._city_area()
        for p in presets_for(city.key if city else None):
            self.preset_combo.addItem(p.label, p.key)
        self.preset_combo.addItem("Custom selection", None)
        ok = t is not None and len(t) > 0 and city is not None
        self.comm_rb.setEnabled(ok)
        self.comm_rb.setToolTip("" if ok else "This study package has no census tracts.")
        self.preset_combo.setCurrentIndex(0)
        self._on_preset_chosen()

    def _tract_items(self):
        return [self.tract_tbl.item(r, 0) for r in range(self.tract_tbl.rowCount())]

    def _checked_tracts(self) -> list[str]:
        return [it.data(Qt.ItemDataRole.UserRole) for it in self._tract_items()
                if it.checkState() == Qt.CheckState.Checked]

    def _set_tracts(self, codes) -> None:
        codes = set(codes)
        self.tract_tbl.blockSignals(True)
        for it in self._tract_items():
            on = it.data(Qt.ItemDataRole.UserRole) in codes
            it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.tract_tbl.blockSignals(False)
        self._on_tracts_updated()

    def _on_preset_chosen(self, *_) -> None:
        key = self.preset_combo.currentData()
        if key:
            pre = PRESETS[key]
            self._custom_area = None
            self.bound_lbl.setText("")
            self._set_tracts(pre.tracts)
            self.comm_name.setText(pre.label)
            self.preset_note.setText(pre.source)
        else:
            self.preset_note.setText("Tick the tracts you want, or use a boundary layer.")
            self._on_tracts_updated()

    def _on_tract_changed(self, item) -> None:
        if item.column() != 0:
            return
        if self._custom_area is not None:  # ticking a tract switches back to tracts
            self._custom_area = None
            self.bound_lbl.setText("")
        key = self.preset_combo.currentData()
        if key and set(self._checked_tracts()) != set(PRESETS[key].tracts):
            self.preset_combo.setCurrentIndex(self.preset_combo.count() - 1)  # custom
            self.preset_note.setText("Tick the tracts you want, or use a boundary layer.")
        self._on_tracts_updated()

    def _toggle_tract_row(self, item) -> None:
        if item.column() == 0:
            return  # the checkbox handles itself
        box = self.tract_tbl.item(item.row(), 0)
        box.setCheckState(Qt.CheckState.Unchecked if box.checkState() == Qt.CheckState.Checked
                          else Qt.CheckState.Checked)

    def _on_tract_picked(self, f) -> None:
        if f is None:
            return
        code = py(f["tract"])
        for it in self._tract_items():
            if it.data(Qt.ItemDataRole.UserRole) == code:
                self._toggle_tract_row(self.tract_tbl.item(it.row(), 1))
                self.tract_tbl.scrollToItem(it)
                return

    def _on_tracts_updated(self) -> None:
        lyr = self._live(self._tracts_layer)
        if lyr is not None:
            codes = self._checked_tracts()
            if codes and self._custom_area is None:
                lyr.selectByExpression('"tract" IN (' + ",".join(f"'{c}'" for c in codes) + ")")
            else:
                lyr.removeSelection()
        self._show_area_summary()
        self._refresh()

    def _on_scope_changed(self, *_) -> None:
        comm = self.comm_rb.isChecked()
        self.comm_box.setEnabled(comm)
        if not comm:
            self.pick_btn.setChecked(False)
        self._set_visible(self._tracts_layer, comm)
        self._show_area_summary()
        self._refresh()

    def _enter_area(self) -> None:
        self._set_visible(self._tracts_layer, self.comm_rb.isChecked())
        self._show_area_summary()

    def _toggle_pick(self, on: bool) -> None:
        canvas = self.iface.mapCanvas()
        if on:
            if self._live(self._tracts_layer) is None:
                self.pick_btn.setChecked(False)
                return
            self._set_visible(self._tracts_layer, True)
            if getattr(self, "_pick_tool", None) is None:
                self._pick_tool = PickFeatureTool(canvas, lambda: self._live(self._tracts_layer),
                                                  self._on_tract_picked)
            canvas.setMapTool(self._pick_tool)
        elif getattr(self, "_pick_tool", None) is not None and canvas.mapTool() is self._pick_tool:
            canvas.unsetMapTool(self._pick_tool)

    def _use_boundary_layer(self) -> None:
        import shapely

        lyr = self.bound_combo.currentLayer()
        city = self._city_area()
        if lyr is None or city is None:
            self._error("Choose a polygon layer for the boundary first.")
            return
        feats = lyr.selectedFeatures() if lyr.selectedFeatureCount() else list(lyr.getFeatures())
        geoms = [shapely.from_wkb(bytes(f.geometry().asWkb())) for f in feats
                 if f.geometry() and not f.geometry().isNull()]
        if not geoms:
            self._error(f"“{lyr.name()}” has no polygons to use.")
            return
        from hcd_core.models.community import community_area

        try:
            area = community_area(city, shapely.union_all(geoms),
                                  lyr.crs().authid() or lyr.crs().toWkt(),
                                  key=f"{city.key}__boundary", label=lyr.name())
        except ValueError as e:
            self._error(str(e))
            return
        self._custom_area = area
        self._set_tracts(())  # the boundary replaces any ticked tracts
        self._custom_area = area  # (_set_tracts → _on_tracts_updated keeps it)
        self.preset_combo.setCurrentIndex(self.preset_combo.count() - 1)
        self.preset_note.setText("")
        which = "selected" if lyr.selectedFeatureCount() else "all"
        self.bound_lbl.setText(f"Using {which} {len(geoms)} feature(s) of “{lyr.name()}” · "
                               f"{area.area_km2:.2f} km² inside the city")
        if not self.comm_name.text().strip():
            self.comm_name.setText(lyr.name())
        self._on_tracts_updated()

    def _build_area(self):
        """The StudyArea the next search will use (None = whole city)."""
        if not self.comm_rb.isChecked():
            return None
        import dataclasses

        city = self._city_area()
        name = self.comm_name.text().strip()
        city_name = city.label.split(" — ")[0]
        if self._custom_area is not None:
            label = f"{city_name} — {name or self._custom_area.label}"
            h = self._custom_area.fingerprint
            return dataclasses.replace(self._custom_area, label=label,
                                       key=f"{city.key}__boundary_{h}")
        from hcd_core.models.community import community_from_tracts

        return community_from_tracts(city, self.ctx.tracts(), self._checked_tracts(),
                                     label=f"{city_name} — {name}" if name else None)

    def _show_area_summary(self) -> None:
        if self.ctx is None:
            self.area_info.setText("Load a city first.")
            return
        city = self.ctx.whole_city
        t = city.tracts()
        if not self.comm_rb.isChecked():
            pop = int(t["population"].sum()) if t is not None else 0
            km2 = city.area.area_km2 if city.area else 0
            self.area_info.setText(f"<b>Whole city</b> · {km2:.1f} km² · {pop:,} residents · "
                                   f"{len(city.layers['parcels']):,} parcels")
            return
        if self._custom_area is not None:
            self.area_info.setText(f"<b>{html.escape(self.comm_name.text() or 'Community')}</b>"
                                   f" · {self._custom_area.area_km2:.2f} km² from a boundary "
                                   "layer")
            return
        codes = self._checked_tracts()
        if not codes or t is None:
            self.area_info.setText("<b>No tracts ticked yet.</b>")
            return
        sel = t[t["tract"].isin(codes)]
        self.area_info.setText(
            f"<b>{html.escape(self.comm_name.text() or 'Community')}</b> · {len(sel)} tract"
            f"{'s' if len(sel) != 1 else ''} · {sel['area_km2'].sum():.2f} km² · "
            f"{int(sel['population'].sum()):,} residents")

    def _apply_area(self) -> bool:
        """Next on the study-area page: cut the city's layers down to the community."""
        try:
            area = self._build_area()
        except ValueError as e:
            self._error(str(e))
            return False
        city = self.ctx.whole_city
        cur = self.ctx.known_study_area
        same = (area is None and not self.ctx.is_community) or (
            area is not None and cur is not None and area.key == cur.key
            and area.label == cur.label)
        if same:
            return True
        try:
            QgsApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self.ctx = city.subset(area)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._error(f"Could not cut the city to this community: {e}")
            return False
        finally:
            QgsApplication.restoreOverrideCursor()
        self._show_community_layer(area)
        self._fill_districts()
        self._clear_results("The study area changed — press Search again.")
        p = self.ctx.layers["parcels"]
        acq = int(p["is_acquirable"].fillna(False).astype(bool).sum()) \
            if "is_acquirable" in p else 0
        where = area.label.split(" — ")[-1] if area is not None else "Whole city"
        self.pkg_info.setText(f"✓ {where} · {len(p):,} parcels, {acq:,} could become parks")
        return True

    def _show_community_layer(self, area) -> None:
        old = self._live(self._community_layer)
        if old is not None:
            QgsProject.instance().removeMapLayer(old.id())
        self._community_layer = None
        self._set_visible(self._tracts_layer, False)
        self.pick_btn.setChecked(False)
        if area is None:
            if getattr(self, "_study_layer", None) is not None:
                self._zoom_to_layer(self._study_layer)
            return
        import time

        import geopandas as gpd

        path = os.path.join(runs_dir(), f"community_{time.strftime('%Y%m%d_%H%M%S')}.gpkg")
        gpd.GeoDataFrame({"label": [area.label]}, geometry=[area.polygon],
                         crs="EPSG:4326").to_crs(self.ctx.crs).to_file(path, layer="community")
        lyr = QgsVectorLayer(f"{path}|layername=community",
                             f"Community: {area.label.split(' — ')[-1]}", "ogr")
        grp = self._live_group(getattr(self, "_context_group", None))
        if grp is not None and lyr.isValid():
            QgsProject.instance().addMapLayer(lyr, False)
            grp.insertLayer(0, lyr)
            styles.style_community(lyr)
            self._community_layer = lyr
            self._zoom_to_layer(lyr)

    def _add_tracts_layer(self, group) -> None:
        self._tracts_layer = None
        t = self.ctx.tracts() if self.ctx is not None else None
        if t is None or not len(t):
            return
        import time

        from hcd_core.models.community import tract_label

        t = t.copy()
        t["label"] = t["tract"].map(tract_label)
        path = os.path.join(runs_dir(), f"tracts_{time.strftime('%Y%m%d_%H%M%S')}.gpkg")
        t.to_file(path, layer="tracts")
        lyr = self._add(QgsVectorLayer(f"{path}|layername=tracts", "Census tracts", "ogr"),
                        group, visible=False)
        if lyr is not None:
            styles.style_tracts(lyr)
            self._tracts_layer = lyr

    def _clear_results(self, msg: str) -> None:
        self.last_task = None
        self._results_area = None
        self.zones_layer = None
        self._shown = None
        self.table.setRowCount(0)
        self.summary.setText(msg)
        for b in (self.edit_btn, self.reval_btn, self.ba_btn, self.export_btn):
            b.setEnabled(False)
        if getattr(self, "_popup", None) is not None:
            self._popup.hide()

    @staticmethod
    def _live(layer):
        """``layer`` if its C++ object still exists (the user may have removed it)."""
        if layer is None:
            return None
        try:
            layer.id()
        except RuntimeError:
            return None
        return layer if QgsProject.instance().mapLayer(layer.id()) is not None else None

    @staticmethod
    def _live_group(group):
        if group is None:
            return None
        try:
            group.name()
        except RuntimeError:
            return None
        return group

    def _set_visible(self, layer, on: bool) -> None:
        lyr = self._live(layer)
        if lyr is None:
            return
        node = QgsProject.instance().layerTreeRoot().findLayer(lyr.id())
        if node is not None:
            node.setItemVisibilityChecked(on)

    def _describe_settings(self) -> None:
        """Search page: one card with every choice made on the earlier pages."""
        if self.ctx is None:
            self.settings_lbl.setText("Load a city first.")
            return
        sa = self.ctx.known_study_area
        where = html.escape(sa.label if sa else "study package")
        st = self.settings()
        n_d = len(self._district_items()) if st.districts is None else len(st.districts)
        land = ["acquirable only" if st.acquirable_only else "any parcel"]
        if st.public_only:
            land.append("publicly owned")
        if st.exclude_existing_parks:
            land.append("not existing parks")
        target = {"all": "Every valid zone", "add_ha": f"Add {st.target_value:g} ha",
                  "add_pct": f"Increase park area by {st.target_value:g}%"}[st.target_mode]
        suit = html.escape(st.suitability_layer or "—")
        rules = (f"≥ {st.min_zone_ha:g} ha, ≥ {st.min_width_m:g} m wide, "
                 f"{st.building_setback_m:g} m from buildings, {st.road_setback_m:g} m from "
                 f"the street, compactness ≥ {st.min_compactness:g}"
                 + (f"; small zones merged within {st.absorb_gap_m:g} m"
                    if st.absorb_gap_m > 0 else ""))
        rows = [("Study area", where),
                ("Suitability", f"{suit} ≥ {st.threshold:.2f}"),
                ("Land", f"{n_d} zoning district{'s' if n_d != 1 else ''}; "
                         + ", ".join(land)),
                ("Rules", rules),
                ("Target", html.escape(target))]
        self.settings_lbl.setText("<table cellspacing='0'>" + "".join(
            f"<tr><td style='color:#666; padding:2px 10px 2px 0; vertical-align:top'>{k}</td>"
            f"<td style='padding:2px 0'>{v}</td></tr>" for k, v in rows) + "</table>")

    def _start_editing(self) -> None:
        lyr = self.zones_layer
        if lyr is None:
            return
        self.iface.setActiveLayer(lyr)
        if not lyr.isEditable():
            lyr.startEditing()
        self.iface.messageBar().pushMessage(
            TAG, "Editing is on: reshape a zone with the Vertex tool or draw one with Add "
                 "Polygon, then press Re-validate edits.", level=Qgis.MessageLevel.Info,
            duration=8)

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
                    and lyr.name() not in ("Study area", "City limits", "Existing parks",
                                           "Buildings", "Parcels", "Zoning districts",
                                           "Census tracts")
                    and not lyr.name().startswith(("Greenspace zones", "Community:"))):
                self.suit_combo.addItem(f"◇ {lyr.name()}", lyr.id())
        i = self.suit_combo.findData(cur) if cur else 0
        self.suit_combo.setCurrentIndex(max(i, 0))
        self.suit_combo.blockSignals(False)
        self._on_suit_changed()
        self._refresh()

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
            raise ValueError("Choose a suitability layer (the Suitability step).")
        # read everything here, on the GUI thread; the background task only computes
        if lyr.type() == Qgis.LayerType.Raster:
            from hcd_core.engine.zoning import read_suitability_raster

            return ("raster", read_suitability_raster(lyr.source()))
        field = self.field_combo.currentText()
        if field not in [f.name() for f in lyr.fields()]:
            field = None
        return ("polygons_gdf", layer_to_gdf(lyr), field)

    # ------------------------------------------------------------- params
    # ------------------------------------------------------------- settings
    def settings(self) -> DockSettings:
        """Read every choice on every page into one object (see settings.py)."""
        c = self._selected_city()
        if self.comm_rb.isChecked():
            scope = "boundary" if self._custom_area is not None else "tracts"
        else:
            scope = "city"
        lyr = self._suit_layer()
        field = self.field_combo.currentText()
        fields_ = [f.name() for f in lyr.fields()] if lyr is not None and \
            lyr.type() == Qgis.LayerType.Vector else []
        return DockSettings(
            city_geoid=c.geoid if c is not None else None,
            scope=scope,
            tracts=tuple(self._checked_tracts()) if scope == "tracts" else (),
            community_name=self.comm_name.text().strip(),
            suitability_layer=lyr.name() if lyr is not None else None,
            score_field=field if field in fields_ else None,
            threshold=self.thr_slider.value() / 100,
            districts=self._checked_districts(),
            acquirable_only=self.acq_chk.isChecked(),
            public_only=self.public_chk.isChecked(),
            exclude_existing_parks=self.parks_chk.isChecked(),
            min_zone_ha=self.min_ha.value(),
            min_width_m=self.min_w.value(),
            building_setback_m=self.setback.value(),
            road_setback_m=self.road_setback.value(),
            absorb_gap_m=self.absorb_gap.value(),
            smooth_m=self.smooth.value(),
            min_compactness=self.compact.value(),
            target_mode=TARGET_MODES[self.target_mode.currentIndex()],
            target_value=self.target_val.value(),
        )

    def apply_settings(self, st: DockSettings) -> None:
        """Write a DockSettings back into the pages. The city and a boundary-layer
        community are not restored (they need a load / a layer); tracts are."""
        if st.scope == "tracts" and st.tracts and self.ctx is not None:
            self.comm_rb.setChecked(True)
            self.preset_combo.setCurrentIndex(self.preset_combo.count() - 1)
            self._custom_area = None
            self._set_tracts(st.tracts)
        elif st.scope == "city":
            self.whole_rb.setChecked(True)
        self.comm_name.setText(st.community_name)
        if st.suitability_layer:
            i = next((k for k in range(self.suit_combo.count())
                      if self.suit_combo.itemText(k)[2:] == st.suitability_layer), -1)
            if i >= 0:
                self.suit_combo.setCurrentIndex(i)
        if st.score_field and self.field_combo.findText(st.score_field) >= 0:
            self.field_combo.setCurrentText(st.score_field)
        self.thr_slider.setValue(round(st.threshold * 100))
        self._check_districts(None)
        if st.districts is not None:
            keep = set(st.districts)
            for it in self._district_items():
                it.setCheckState(Qt.CheckState.Checked if it.data(Qt.ItemDataRole.UserRole)
                                 in keep else Qt.CheckState.Unchecked)
        self.acq_chk.setChecked(st.acquirable_only)
        self.public_chk.setChecked(st.public_only)
        self.parks_chk.setChecked(st.exclude_existing_parks)
        for w, v in ((self.min_ha, st.min_zone_ha), (self.min_w, st.min_width_m),
                     (self.setback, st.building_setback_m),
                     (self.road_setback, st.road_setback_m),
                     (self.absorb_gap, st.absorb_gap_m), (self.smooth, st.smooth_m),
                     (self.compact, st.min_compactness), (self.target_val, st.target_value)):
            w.setValue(v)
        self.target_mode.setCurrentIndex(TARGET_MODES.index(st.target_mode))
        self._preview_threshold()
        self._refresh()

    def _load_settings_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Reuse settings", os.path.expanduser("~"),
                                              "HCD export (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                meta = json.load(f)
            st = DockSettings.from_dict(meta.get("settings") or {})
        except (OSError, ValueError) as e:
            self._error(f"Could not read settings: {e}")
            return
        if not meta.get("settings"):
            self._error("That file has no saved settings (exported before v0.3).")
            return
        self.apply_settings(st)
        self._describe_settings()
        self.iface.messageBar().pushMessage(TAG, f"Settings loaded from {path}",
                                            level=Qgis.MessageLevel.Success, duration=5)

    def params(self):
        """The engine's ZoneParams for the current settings."""
        st = self.settings()
        base = self._baseline_park_ha() if st.target_mode == "add_pct" and self.ctx else None
        return st.zone_params(base)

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
    def set_zone_rules(self, changes: dict) -> None:
        """Write search settings (``ZoneParams`` names) into the pages' widgets; used
        when the planner applies a settings proposal from the design assistant."""
        widgets = {"min_zone_ha": self.min_ha, "min_width_m": self.min_w,
                   "building_setback_m": self.setback, "road_setback_m": self.road_setback}
        for k, v in changes.items():
            if k == "threshold":
                self.thr_slider.setValue(round(float(v) * 100))
            elif k in widgets:
                widgets[k].setValue(float(v))
            else:
                raise ValueError(f"no dock setting {k!r}")
        self._preview_threshold()
        self._describe_settings()

    def run(self, navigate: bool = True, after=None) -> None:
        """Start the zone search. ``navigate``: open the Results page when it is done;
        ``after(ok)`` is called when it finishes (or cannot start)."""
        self._after, self._navigate = after, navigate
        if self.ctx is None or self.package != self._package_path():
            self.load_package()
            if self.ctx is None:
                self._finish_run(False)
                return
        try:
            spec = self._suit_spec()
            p = self.params()
        except Exception as e:  # noqa: BLE001
            self._error(str(e))
            self._finish_run(False)
            return
        self.run_btn.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self._task = DelineateTask(self.ctx, spec, p, runs_dir(), self._done)
        self._task.progressChanged.connect(self._on_progress)
        self.wizard.busy = True
        self._refresh()
        if self.ctx.is_community:
            # A community searches in about a second, so it runs here on the GUI thread.
            # pyproj is not safe on QGIS's pooled task threads (decision 0015: it crashed
            # the assistant there); only the whole city still searches in the background.
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                QApplication.processEvents()          # show the progress bar first
                ok = self._task.run()
            finally:
                QApplication.restoreOverrideCursor()
            task, self._task.on_done = self._task, None
            self._done(task, ok)
            return
        QgsApplication.taskManager().addTask(self._task)

    def _finish_run(self, ok: bool) -> None:
        cb, self._after = getattr(self, "_after", None), None
        if cb is not None:
            try:
                cb(ok)
            except Exception:  # noqa: BLE001 — a caller's callback must not break the dock
                log(traceback.format_exc(), Qgis.MessageLevel.Critical)

    def _on_progress(self, x) -> None:
        try:
            self.progress.setValue(int(x))
        except RuntimeError:  # dock already deleted (plugin reloaded mid-run)
            pass

    def _done(self, task: DelineateTask, ok: bool) -> None:
        self.run_btn.setEnabled(True)
        self.progress.setVisible(False)
        self._task = None
        self.wizard.busy = False
        self._refresh()
        if not ok:
            if task.error:
                log(task.error, Qgis.MessageLevel.Critical)
                self._error(task.error.strip().splitlines()[-1] +
                            "  (full trace: View ▸ Panels ▸ Log Messages ▸ HCD)")
            self._finish_run(False)
            return
        try:
            task.write_outputs()
        except Exception:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.MessageLevel.Critical)
            self._error("Could not save the search results (see Log Messages ▸ HCD)")
            self._finish_run(False)
            return
        self.last_task = task
        self.last_suitable = task.suitable
        self._results_area = task.ctx.study_area_key
        self._run_n += 1
        sa = task.ctx.known_study_area
        where = sa.label.split(" — ")[-1] if sa is not None and task.ctx.is_community else ""
        name = f"Greenspace zones · run {self._run_n}" + (f" · {where}" if where else "")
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
        self._edited = {}
        lyr.selectionChanged.connect(self._on_zone_selection)
        self.ask.forget("review")       # answers about the previous search
        self._apply_filter()
        for b in (self.edit_btn, self.reval_btn, self.ba_btn, self.export_btn):
            b.setEnabled(True)
        self.ba_btn.setChecked(True)
        self._show_results(task.result.zones, task.result.summary, task.impact)
        if getattr(self, "_navigate", True):
            self.wizard.go_to("review")
        self._activate_inspect()
        log(f"run {self._run_n}: {task.elapsed:.1f}s → {task.out_path}")
        self.iface.messageBar().pushMessage(
            TAG, f"{task.result.summary['n_proposed']} zones proposed "
                 f"({task.result.summary['proposed_ha']} ha) in {task.elapsed:.1f} s",
            level=Qgis.MessageLevel.Success, duration=5)
        self._finish_run(True)

    # ------------------------------------------------------------- results
    def _show_results(self, zones, summary, impact) -> None:
        s = summary
        self._shown = (zones, summary, impact)   # what a question about the results reads
        rows = []

        def row(label, value, note=""):
            note = f"<br><span style='color:#888; font-size:12px'>{note}</span>" if note else ""
            rows.append(f"<tr><td style='color:#666; padding:3px 12px 3px 0; "
                        f"vertical-align:top'>{label}</td><td style='padding:3px 0'>{value}"
                        f"{note}</td></tr>")

        sa = self.ctx.known_study_area if self.ctx is not None else None
        if sa is not None:
            row("Study area", html.escape(sa.label))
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
            pct = impact.get("pct_change")
            row("Park within 400 m of home",
                f"{impact['park_ha_within_400m_before']:.2f} → "
                f"<b>{impact['park_ha_within_400m_after']:.2f} ha</b> on average"
                + (f" (<b>+{pct:.0f}%</b>)" if pct else ""),
                f"{impact['residents_gaining_park_area']:,} of {impact['pop_in_study_area']:,} "
                "residents get more park within reach (straight line, parks of any size)")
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
        out.append("</table><p style='color:#888'>Checks were measured for the whole city. "
                   "Planning-level screening data — zone edges "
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
        now = self._edited.get(py(f["zone_id"]))
        note = "" if not now else (
            "<div style='background:#fff3e0; padding:3px 5px; margin-bottom:4px'>Reshaped on "
            "step 9: now " + ", ".join(f"<b>{p.area_ha:.2f} ha</b> ({p.proposal_id})"
                                       for p in now) + ". Below: as the search drew it.</div>")
        self._popup.show_beside(note + zone_html(f, getattr(self, "_parcel_info", {})), avoid)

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
        for attr in ("_tracts_layer", "_community_layer", "_study_layer"):
            if self._live(getattr(self, attr, None)) is None:
                setattr(self, attr, None)
        if self._tracts_layer is None and getattr(self, "pick_btn", None) is not None:
            self.pick_btn.setChecked(False)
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
                               eligible_districts=p.eligible_districts,
                               parcels=ctx.layers["parcels"])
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
        session = getattr(self.assist, "session", None)
        design = session.ws.design_layer(("applied",)) if session is not None else ()
        if len(design):                  # reshaped and new parks from step 9 go along
            design.to_file(path, layer="design", driver="GPKG")
        sa = self.ctx.known_study_area if self.ctx is not None else None
        meta = {"package": self.package, "settings": self.settings().to_dict(),
                "params": self.params().to_dict(),
                "study_area": {"key": getattr(sa, "key", None),
                               "label": getattr(sa, "label", None),
                               "parent": getattr(sa, "parent", None),
                               "tracts": self._checked_tracts()
                               if self.ctx is not None and self.ctx.is_community
                               and self._custom_area is None else None},
                "summary_html": self.summary.text()}
        with open(path.replace(".gpkg", ".json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, default=str)
        self.iface.messageBar().pushMessage(TAG, f"Exported to {path}" + (
            " (layer “design” holds the changes made on step 9)" if len(design) else ""),
                                            level=Qgis.MessageLevel.Success, duration=6)

    # ------------------------------------------------------------- misc
    def _error(self, msg: str) -> None:
        self.iface.messageBar().pushMessage(TAG, msg, level=Qgis.MessageLevel.Critical,
                                            duration=10)

    def closeEvent(self, e):
        super().closeEvent(e)

    def cleanup(self) -> None:
        """Called on plugin unload/reload: leave nothing behind that points at this dock."""
        if getattr(self, "ask", None) is not None:
            self.ask.cleanup()
        if getattr(self, "assist", None) is not None:
            self.assist.cleanup()
        if self._task is not None:
            self._task.on_done = None
            try:
                self._task.progressChanged.disconnect(self._on_progress)
            except (TypeError, RuntimeError):
                pass
            self._task.cancel()
            self._task = None
        for name in ("_inspect_tool", "_pick_tool"):
            tool = getattr(self, name, None)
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
