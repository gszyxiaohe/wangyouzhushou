# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : draw_layer_dialog.py
 * Description : 绘制 + 编辑工具条：按 GeoLibre 工具条的样子，点 / 线 / 面
 *               是三个大按钮，形状按钮在下边；点一下按钮就直接开始画，不
 *               用再点“开始绘制”。绘制目标是“绘制图层”下拉框里选的图层，
 *               或自动新建的“绘制点 / 绘制线 / 绘制面”图层——QGIS 一个图
 *               层只能有一种几何类型（原生添加要素工具会按图层几何类型检
 *               查，不匹配就拒绝），不像 GeoLibre 的 GeoJSON 草图层能混着
 *               放点线面；所以点 / 线 / 面各用一个图层，切按钮自动换图层、
 *               换工具。对话框保持打开当浮动工具条用；下面的编辑工具按
 *               GeoLibre 编辑条的做法，调 QGIS 自带的工具，作用于当前激活
 *               图层（旋转/缩放/重塑 QGIS 没开放给插件接口，从高级数字化
 *               工具栏里按名字找，找不到会提示）。形状（矩形/圆形/正多边
 *               形/椭圆）按 GeoLibre Geoman 的做法自己画：点一下定起点，
 *               移动鼠标看实时预览，再点一下成图、落到图层里，不调 QGIS
 *               的形状按钮（v39 的 iface action 和 v41 的形状工具栏按钮都
 *               画不了）。
 * Author      : GUYU
 * Created     : 2026-12-07
 * License     : GNU GPL v3+
 ***************************************************************************
"""

from qgis.PyQt.QtWidgets import (
    QButtonGroup, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QPushButton, QComboBox, QMessageBox, QSpinBox,
)
from qgis.core import (
    Qgis, QgsProject,
    QgsVectorLayer, QgsFeature, QgsGeometry, QgsWkbTypes, QgsMessageLog,
)

from .shape_draw_map_tool import ShapeDrawMapTool, LineDrawMapTool, SHAPE_NAMES

CATEGORIES = [
    # (按钮文字, 图层几何, 默认图层名）
    ("点", "Point", "绘制点"),
    ("线", "LineString", "绘制线"),
    ("面", "Polygon", "绘制面"),
]
CATEGORY_GEOM_TYPE = {
    "Point": Qgis.GeometryType.Point,
    "LineString": Qgis.GeometryType.Line,
    "Polygon": Qgis.GeometryType.Polygon,
}
CATEGORY_DEFAULT_NAME = {geom: name for _text, geom, name in CATEGORIES}
SHAPE_BUTTONS = [
    # (按钮文字, 形状 id：None 是普通面，用 QGIS 自带的添加要素工具画）
    ("普通面", None),
    ("矩形", "rectangle"),
    ("圆形", "circle"),
    ("正多边形", "regular_polygon"),
    ("椭圆", "ellipse"),
]
SHAPE_HINTS = {
    "rectangle": "点一下定第一个角，移动鼠标看预览，再点一下对角成图",
    "circle": "点一下定圆心，移动鼠标看预览，再点一下圆上成图",
    "regular_polygon": "点一下定中心，移动鼠标看预览，再点一下角上成图",
    "ellipse": "点一下定中心，移动鼠标看预览，再点一下边上成图",
}

# 画图模式按钮的样式：跟 GeoLibre 工具条一样，当前选中的模式蓝底白字
MODE_BTN_STYLE = """
QPushButton { background: #eef2f7; border: 1px solid #c8d3e0; border-radius: 4px; padding: 7px 0; }
QPushButton:checked { background: #1055A0; color: white; border-color: #1055A0; }
QPushButton:disabled { color: #9aa5b1; background: #f5f7fa; }
"""

# GeoLibre 画图的吸附做法：Geoman 的 snapDistance，默认 18 像素（1–100 可调），
# 顶点 + 线段吸附，鼠标落进顶点周围这个像素圈里就自动吸上去并显示吸附标记。
DEFAULT_SNAP_TOLERANCE_PX = 18


class DrawLayerDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self._shape_tool = None
        self._line_tool = None
        self._category = "Polygon"
        self._shape = None
        self._session_layers = {}
        self._picked_layers = {}
        self._mode_active = False
        self._pending_pick = None
        self._saved_snapping_config = None  # 开始画图前存的用户原有吸附配置，关面板时恢复
        self.setWindowTitle("绘制")
        self.resize(380, 700)

        main_layout = QVBoxLayout(self)

        # ---- 绘制图形：跟 GeoLibre 工具条一样，点 / 线 / 面三个大按钮，
        # 形状按钮在下边；绘制目标是下拉框里选的图层，不会每次新建图层 ----
        lbl_draw = QLabel("绘制图形")
        lbl_draw.setStyleSheet("font-weight: bold;")
        main_layout.addWidget(lbl_draw)

        row_category = QHBoxLayout()
        self._category_group = QButtonGroup(self)
        self._category_group.setExclusive(True)
        self._category_buttons = []
        for i, (text, _geom, _default) in enumerate(CATEGORIES):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setStyleSheet(MODE_BTN_STYLE)
            btn.setMinimumHeight(34)
            self._category_group.addButton(btn, i)
            row_category.addWidget(btn)
            self._category_buttons.append(btn)
        self._category_buttons[2].setChecked(True)
        self._category_group.idClicked.connect(self._on_category_changed)
        main_layout.addLayout(row_category)

        row_shape = QHBoxLayout()
        row_shape.addWidget(QLabel("形状："))
        self._shape_group = QButtonGroup(self)
        self._shape_group.setExclusive(True)
        self._shape_buttons = []
        for i, (text, _shape) in enumerate(SHAPE_BUTTONS):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setStyleSheet(MODE_BTN_STYLE)
            self._shape_group.addButton(btn, i)
            row_shape.addWidget(btn)
            self._shape_buttons.append(btn)
        self._shape_buttons[0].setChecked(True)
        self._shape_group.idClicked.connect(self._on_shape_changed)
        main_layout.addLayout(row_shape)

        row_sides = QHBoxLayout()
        row_sides.addWidget(QLabel("边数："))
        self.spin_sides = QSpinBox()
        self.spin_sides.setRange(3, 12)
        self.spin_sides.setValue(6)
        self.spin_sides.setToolTip("正多边形画几条边，默认 6 条；只有选了正多边形时能改")
        self.spin_sides.setEnabled(False)
        self.spin_sides.valueChanged.connect(self._on_sides_changed)
        row_sides.addWidget(self.spin_sides)
        row_sides.addWidget(QLabel("只用于正多边形"))
        row_sides.addStretch(1)
        main_layout.addLayout(row_sides)

        row_target = QHBoxLayout()
        row_target.addWidget(QLabel("绘制图层："))
        self.cmb_draw_layer = QComboBox()
        self.cmb_draw_layer.currentIndexChanged.connect(self._on_draw_layer_changed)
        row_target.addWidget(self.cmb_draw_layer, 1)
        self.btn_refresh_layers = QPushButton("刷新")
        self.btn_refresh_layers.setToolTip("重新读工程里的图层列表")
        self.btn_refresh_layers.clicked.connect(self._refresh_draw_layers)
        row_target.addWidget(self.btn_refresh_layers)
        self.btn_new_layer = QPushButton("新建图层")
        self.btn_new_layer.setToolTip("按当前类别新建一个绘制图层并切过去；不点就复用已有的会话图层")
        self.btn_new_layer.clicked.connect(self._on_new_layer_clicked)
        row_target.addWidget(self.btn_new_layer)
        main_layout.addLayout(row_target)

        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        self._crs_authid = crs.authid() or "EPSG:4326"
        self.lbl_crs = QLabel(f"坐标系：跟随当前工程（{self._crs_authid}）")
        main_layout.addWidget(self.lbl_crs)

        row_snap = QHBoxLayout()
        row_snap.addWidget(QLabel("吸附容差："))
        self.spin_snap = QSpinBox()
        self.spin_snap.setRange(1, 100)
        self.spin_snap.setValue(DEFAULT_SNAP_TOLERANCE_PX)
        self.spin_snap.setSuffix(" 像素")
        self.spin_snap.setToolTip("GeoLibre 的做法：顶点周围这个像素圈里就自动吸上去，默认 18 像素")
        self.spin_snap.valueChanged.connect(self._on_snap_tolerance_changed)
        row_snap.addWidget(self.spin_snap)
        row_snap.addWidget(QLabel("顶点 + 线段，全部图层"))
        row_snap.addStretch(1)
        main_layout.addLayout(row_snap)

        row_btn = QHBoxLayout()
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        row_btn.addWidget(self.btn_close)
        main_layout.addLayout(row_btn)

        self.lbl_status = QLabel("点一下上面的按钮就开始画：点、线、面或形状；画到“绘制图层”里选的图层上。")
        self.lbl_status.setWordWrap(True)
        main_layout.addWidget(self.lbl_status)

        # ---- 编辑工具（作用于当前激活图层）----
        lbl_tools = QLabel("编辑工具（作用于当前激活图层，点工具前图层会自动进入编辑状态）：")
        lbl_tools.setWordWrap(True)
        main_layout.addWidget(lbl_tools)
        grid = QGridLayout()
        tools = [
            ("选择要素", self.tool_select),
            ("套索选择", self.tool_lasso_select),
            ("移动要素", self.tool_move),
            ("改顶点", self.tool_vertex),
            ("旋转要素", self.tool_rotate),
            ("缩放要素", self.tool_scale),
            ("重塑要素", self.tool_reshape),
            ("分割要素", self.tool_split),
            ("简化要素", self.tool_simplify),
            ("合并选中", self.tool_merge),
            ("删除选中", self.tool_delete),
            ("复制要素", self.tool_copy),
            ("粘贴要素", self.tool_paste),
            ("加环", self.tool_add_ring),
            ("删环", self.tool_delete_ring),
            ("加部件", self.tool_add_part),
            ("删部件", self.tool_delete_part),
            ("撤销", self.tool_undo),
            ("重做", self.tool_redo),
            ("保存编辑", self.tool_save),
        ]
        for i, (label, fn) in enumerate(tools):
            btn = QPushButton(label)
            btn.clicked.connect(fn)
            grid.addWidget(btn, i // 4, i % 4)
        main_layout.addLayout(grid)

        row_snap_toggle = QHBoxLayout()
        self.btn_snap_toggle = QPushButton("吸附：开")
        self.btn_snap_toggle.setCheckable(True)
        self.btn_snap_toggle.setToolTip("开关 QGIS 工程吸附（跟 GeoLibre 工具条里那个磁铁开关一样）")
        self.btn_snap_toggle.toggled.connect(self._on_snap_toggled)
        row_snap_toggle.addWidget(self.btn_snap_toggle)
        row_snap_toggle.addStretch(1)
        main_layout.addLayout(row_snap_toggle)

        self._refresh_draw_layers()
        self.refresh_state()

    def closeEvent(self, event):
        self._mode_active = False
        self._cancel_pending_pick()
        # 恢复用户原有的工程吸附配置（本面板改过吸附设置才恢复，没改过不碰）
        if self._saved_snapping_config is not None:
            try:
                QgsProject.instance().setSnappingConfig(self._saved_snapping_config)
            except Exception:  # nosec B110
                pass
            self._saved_snapping_config = None
        # 关面板就把地图工具切回平移工具：不然画布还留在画图工具上，
        # 图层也还留在编辑状态，用户在地图上一点就继续往图层里画
        self._trigger(self.iface.actionPan())
        super().closeEvent(event)

    def showEvent(self, event):
        # 面板每次打开都刷新一遍状态（吸附开关、坐标系标签跟随当前工程）
        self.refresh_state()
        super().showEvent(event)

    # ------------------------------------------------------------------
    # 绘制图形：类别 / 形状 / 目标图层
    # ------------------------------------------------------------------
    def _on_category_changed(self, group_id):
        """点 / 线 / 面按钮：点一下就直接开始画，不用再点“开始绘制”。"""
        self._category = CATEGORIES[group_id][1]
        is_polygon = self._category == "Polygon"
        for btn in self._shape_buttons:
            btn.setEnabled(is_polygon)
        self.spin_sides.setEnabled(is_polygon and self._shape == "regular_polygon")
        self._refresh_draw_layers()
        self._start_mode()

    def _on_shape_changed(self, group_id):
        """形状按钮：点一下就直接开始画这个形状。"""
        self._shape = SHAPE_BUTTONS[group_id][1]
        self.spin_sides.setEnabled(self._shape == "regular_polygon")
        self._start_mode()

    def _on_draw_layer_changed(self, index):
        """用户在下拉框里换了目标图层：先记住这个选择；如果正在画，就立刻
        换到这个图层上画；没在画，下次点模式按钮时用它。"""
        self._cancel_pending_pick()
        previous = self._picked_layers.get(self._category)
        self._picked_layers[self._category] = self.cmb_draw_layer.currentData()
        if not self._mode_active:
            return
        layer = self._target_layer(self._category)
        if layer is None:
            return
        self.iface.setActiveLayer(layer)
        if not layer.isEditable() and not layer.startEditing():
            QMessageBox.warning(self, "绘制", "图层无法进入编辑状态。")
            # 换图层失败：把下拉框、记录和激活图层都恢复到切换前的图层，
            # 避免下拉框显示与实际绘制目标不一致；模式先停掉，等用户重新选
            self._mode_active = False
            self._picked_layers[self._category] = previous
            self.cmb_draw_layer.blockSignals(True)
            idx = self.cmb_draw_layer.findData(previous) if previous else 0
            self.cmb_draw_layer.setCurrentIndex(idx if idx >= 0 else 0)
            self.cmb_draw_layer.blockSignals(False)
            if previous:
                prev_layer = QgsProject.instance().mapLayer(previous)
                if prev_layer is not None:
                    try:
                        self.iface.setActiveLayer(prev_layer)
                    except Exception as exc:
                        QgsMessageLog.logMessage(
                            f"绘制：换图层失败后恢复原激活图层失败：{exc}", "网优助手")
            self.lbl_status.setText("换图层失败：图层无法进入编辑状态，请重新选一个图层再点模式按钮。")
            return
        self._activate_current_tool(layer)
        self.lbl_status.setText(f"已换到图层“{layer.name()}”上画。")

    def _refresh_draw_layers(self):
        """绘制图层下拉框：自动新建 + 工程里现有的同类几何图层；切类别时
        恢复这个类别上次选的图层（还在的话）。"""
        wanted = CATEGORY_GEOM_TYPE[self._category]
        previous = self._picked_layers.get(self._category)
        self.cmb_draw_layer.blockSignals(True)
        self.cmb_draw_layer.clear()
        self.cmb_draw_layer.addItem("自动新建", None)
        for layer in QgsProject.instance().mapLayers().values():
            if layer.type() == Qgis.LayerType.Vector and layer.geometryType() == wanted:
                self.cmb_draw_layer.addItem(layer.name(), layer.id())
        idx = self.cmb_draw_layer.findData(previous) if previous else -1
        self.cmb_draw_layer.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_draw_layer.blockSignals(False)

    def _on_new_layer_clicked(self):
        """“新建图层”按钮：按当前类别新建一个绘制图层并切过去。
        第一层可自动新建，后续新建都要点这个按钮；不点就复用会话图层。"""
        self._cancel_pending_pick()
        geom = self._category
        name = CATEGORY_DEFAULT_NAME[geom]
        existing = {lyr.name() for lyr in QgsProject.instance().mapLayers().values()}
        base = name
        n = 2
        while name in existing:
            name = f"{base} {n}"
            n += 1
        try:
            crs_authid = self.iface.mapCanvas().mapSettings().destinationCrs().authid() or "EPSG:4326"
        except Exception:
            crs_authid = "EPSG:4326"
        layer = QgsVectorLayer(f"{geom}?crs={crs_authid}", name, "memory")
        if not layer.isValid():
            QMessageBox.warning(self, "绘制", "新建图层失败，请检查工程坐标系。")
            return
        QgsProject.instance().addMapLayer(layer)
        self._session_layers[geom] = layer.id()
        self._picked_layers[geom] = layer.id()
        self._refresh_draw_layers()
        self.lbl_status.setText(f"已新建图层“{name}”，画到这个图层上。")
        if not self._mode_active:
            return
        # 正在画：立刻换到新图层上画
        self.iface.setActiveLayer(layer)
        if not layer.isEditable() and not layer.startEditing():
            QMessageBox.warning(self, "绘制", "图层无法进入编辑状态。")
            self._mode_active = False
            return
        self._apply_snapping()
        self._activate_current_tool(layer)

    def _target_layer(self, geom):
        """当前模式的目标图层：下拉框里选了已有图层就用它；选“自动新建”
        就用（没有就新建）“绘制点 / 绘制线 / 绘制面”那个图层。图层按 id
        每次从工程重取，被删了就重建（v40 的教训）。"""
        target_id = self.cmb_draw_layer.currentData()
        if target_id:
            layer = QgsProject.instance().mapLayer(target_id)
            if layer is None:
                self._refresh_draw_layers()
                QMessageBox.warning(self, "绘制", "选的图层已被删除，请重新选一个。")
                return None
            return layer
        layer_id = self._session_layers.get(geom)
        layer = QgsProject.instance().mapLayer(layer_id) if layer_id else None
        if layer is not None:
            return layer
        name = CATEGORY_DEFAULT_NAME[geom]
        existing = {lyr.name() for lyr in QgsProject.instance().mapLayers().values()}
        base = name
        n = 2
        while name in existing:
            name = f"{base} {n}"
            n += 1
        # 新建图层用当时的工程坐标系（每次现取：对话框是单例，工程坐标系可能
        # 在打开面板之后改过，不能用 __init__ 里记的旧值）
        try:
            crs_authid = self.iface.mapCanvas().mapSettings().destinationCrs().authid() or "EPSG:4326"
        except Exception:
            crs_authid = "EPSG:4326"
        layer = QgsVectorLayer(f"{geom}?crs={crs_authid}", name, "memory")
        if not layer.isValid():
            QMessageBox.warning(self, "绘制", "新建图层失败，请检查工程坐标系。")
            return None
        QgsProject.instance().addMapLayer(layer)
        self._session_layers[geom] = layer.id()
        self._refresh_draw_layers()
        idx = self.cmb_draw_layer.findData(layer.id())
        if idx >= 0:
            self.cmb_draw_layer.blockSignals(True)
            self.cmb_draw_layer.setCurrentIndex(idx)
            self.cmb_draw_layer.blockSignals(False)
        return layer

    def _start_mode(self):
        """点一下模式按钮就开始画：找目标图层，设为激活图层并进入编辑，
        激活对应的画图工具。不用再点“开始绘制”。"""
        self._cancel_pending_pick()
        geom = self._category
        layer = self._target_layer(geom)
        if layer is None:
            return
        self.iface.setActiveLayer(layer)
        if not layer.isEditable() and not layer.startEditing():
            QMessageBox.warning(self, "绘制", "图层无法进入编辑状态。")
            return
        snap_ok = self._apply_snapping()
        self.refresh_state()
        self._activate_current_tool(layer)
        self._mode_active = True
        label = {"Point": "点", "LineString": "线", "Polygon": "面"}[geom]
        if self._shape is not None:
            label = f"面（{SHAPE_NAMES[self._shape]}）"
        snap_text = f"吸附已开启（容差 {self.spin_snap.value()} 像素，顶点 + 线段）" if snap_ok else "吸附开启失败，QGIS 工程吸附设置没改上"
        if self._shape is not None:
            draw_text = SHAPE_HINTS[self._shape] + "；右键或 Esc 取消正在画的这个"
        elif geom == "LineString":
            draw_text = "在地图上点击画，终点靠近起点会自动吸到起点上、点一下起点就闭合；右键结束一条线"
        else:
            draw_text = "在地图上点击画，右键结束一个要素"
        self.lbl_status.setText(f"正在画：{layer.name()}（{label}）— {draw_text}；{snap_text}。")

    def _activate_current_tool(self, layer):
        """按当前选的类别 / 形状激活画图工具：点 / 普通面走 QGIS 添加
        要素，线走自己写的带自吸附的画线工具，矩形 / 圆形 / 正多边形 /
        椭圆走自己写的形状画图工具。"""
        self.iface.setActiveLayer(layer)
        if self._category == "LineString":
            self._start_line_tool(layer)
        elif self._category != "Polygon" or self._shape is None:
            self.iface.actionAddFeature().trigger()
        else:
            self._start_shape_tool(layer, self._shape)

    def refresh_state(self):
        """打开面板时刷新吸附开关状态和坐标系标签（跟随当前工程）。"""
        try:
            enabled = QgsProject.instance().snappingConfig().enabled()
        except Exception:
            enabled = False
        self.btn_snap_toggle.blockSignals(True)
        self.btn_snap_toggle.setChecked(enabled)
        self.btn_snap_toggle.setText("吸附：开" if enabled else "吸附：关")
        self.btn_snap_toggle.blockSignals(False)
        try:
            crs_authid = self.iface.mapCanvas().mapSettings().destinationCrs().authid() or "EPSG:4326"
        except Exception:
            crs_authid = "EPSG:4326"
        self._crs_authid = crs_authid
        try:
            self.lbl_crs.setText(f"坐标系：跟随当前工程（{crs_authid}）")
        except Exception:  # nosec B110
            pass

    def _on_snap_toggled(self, checked):
        """吸附开关：开就按面板的设置重开吸附，关就只关吸附。
        失败不再静默吞掉：弹提示告诉用户吸附没开/关上及原因；
        refresh_state() 会把按钮文字改回工程吸附的真实状态。"""
        ok = True
        err = ""
        try:
            if checked:
                if not self._apply_snapping():
                    ok = False
                    err = "工程吸附设置没改上"
            else:
                self._save_snapping_config()
                project = QgsProject.instance()
                config = project.snappingConfig()
                config.setEnabled(False)
                project.setSnappingConfig(config)
        except Exception as exc:
            ok = False
            err = str(exc) or "未知错误"
        if not ok:
            QMessageBox.warning(self, "绘制", f"吸附开关失败：{err}，吸附状态没有改变。")
        self.refresh_state()

    def _save_snapping_config(self):
        """第一次改工程吸附设置前，先把用户原有的配置存下来，关面板时恢复。
        只存一次：面板打开期间用户在 QGIS 里自己改的吸附设置不会被这份快照覆盖。"""
        if self._saved_snapping_config is not None:
            return
        try:
            self._saved_snapping_config = QgsProject.instance().snappingConfig()
        except Exception:
            self._saved_snapping_config = None

    def _apply_snapping(self):
        """按 GeoLibre 的做法开 QGIS 工程吸附：全部图层、顶点 + 线段、像素容差。
        之前画线不吸附，就是因为工程吸附根本没开。返回是否成功开启。
        第一次改之前先存下用户原有配置，关面板时恢复。"""
        self._save_snapping_config()
        project = QgsProject.instance()
        try:
            config = project.snappingConfig()
            config.setEnabled(True)
            config.setMode(Qgis.SnappingMode.AllLayers)
            config.setTypeFlag(Qgis.SnappingTypes(Qgis.SnappingType.Vertex | Qgis.SnappingType.Segment))
            config.setTolerance(float(self.spin_snap.value()))
            config.setUnits(Qgis.MapToolUnit.Pixels)
            project.setSnappingConfig(config)
            return True
        except Exception:
            return False

    def _start_line_tool(self, layer):
        """线走自己写的画线工具（带自吸附）：终点靠近起点自动吸到起点上，
        点一下起点就闭合收尾，适合用线画闭合区域。QGIS 自带的线工具没有
        自吸附，起点不在图层里吸不到。"""
        if self._line_tool is None:
            self._line_tool = LineDrawMapTool(self.iface.mapCanvas(), self.iface)
        self._line_tool.set_target(layer)
        self.iface.mapCanvas().setMapTool(self._line_tool)

    def _start_shape_tool(self, layer, shape):
        """按 GeoLibre Geoman 的做法自己画形状：点一下定起点，移动看预览，
        再点一下成图、落到图层里。不调 QGIS 的形状按钮。"""
        if self._shape_tool is None:
            self._shape_tool = ShapeDrawMapTool(self.iface.mapCanvas(), self.iface)
        self._shape_tool.set_target(layer, shape, self.spin_sides.value())
        self.iface.mapCanvas().setMapTool(self._shape_tool)

    def _on_sides_changed(self, value):
        """边数框改了：正多边形工具正激活时立刻换边数，不用重进模式。
        正在画的那个会取消重画。"""
        if self._shape_tool is None or self._shape != "regular_polygon":
            return
        try:
            layer = self._shape_tool.layer
        except Exception:
            layer = None
        if layer is None:
            return
        self._shape_tool.set_target(layer, self._shape, value)

    def _on_snap_tolerance_changed(self, _value):
        """吸附容差框改了：只改容差值，不动吸附开关状态。
        吸附关着时改容差也不应把它重新打开；吸附开着时只改容差，不动模式和类型。"""
        try:
            project = QgsProject.instance()
            config = project.snappingConfig()
            if not config.enabled():
                return
            self._save_snapping_config()
            config.setTolerance(float(self.spin_snap.value()))
            project.setSnappingConfig(config)
        except Exception as exc:
            QgsMessageLog.logMessage(f"绘制：改吸附容差失败：{exc}", "网优助手")
        self.refresh_state()

    # ------------------------------------------------------------------
    # 编辑工具：通用帮手
    # ------------------------------------------------------------------
    def _active_vector_layer(self):
        """当前激活的矢量图层，不可编辑时先进入编辑状态；没有时提示并返回 None。"""
        self._mode_active = False
        self._cancel_pending_pick()
        layer = self.iface.activeLayer()
        if not layer or layer.type() != Qgis.LayerType.Vector:
            QMessageBox.warning(self, "绘制", "请先在图层面板里点一个矢量图层。")
            return None
        if not layer.isEditable() and not layer.startEditing():
            QMessageBox.warning(self, "绘制", "该图层无法进入编辑状态。")
            return None
        return layer

    def _trigger(self, action):
        self._mode_active = False
        self._cancel_pending_pick()
        if action is None:
            return False
        try:
            action.trigger()
            return True
        except Exception:
            return False

    def _cancel_pending_pick(self):
        """取消“等用户选中要素后自动切工具”的待办（切别的工具、关面板时调）。"""
        if not self._pending_pick:
            return
        layer_id = self._pending_pick[0]
        self._pending_pick = None
        try:
            layer = QgsProject.instance().mapLayer(layer_id)
            if layer is not None:
                layer.selectionChanged.disconnect(self._on_pending_selection)
        except Exception:  # nosec B110
            pass

    def _on_pending_selection(self, *_args):
        """待办触发：用户选中要素后，自动切到之前点的那个工具。"""
        if not self._pending_pick:
            return
        layer_id, action, _name = self._pending_pick
        self._cancel_pending_pick()
        layer = QgsProject.instance().mapLayer(layer_id)
        if layer is None or not layer.selectedFeatureIds():
            return
        self._trigger(action)

    def _require_selection_or_pick(self, layer, action, action_name):
        """加环 / 删环 / 加部件 / 删部件都要先选中要素：有选中就直接触发；
        没选中就先切到选择工具，等用户在图上点中一个要素后自动切过去。"""
        if layer.selectedFeatureIds():
            self._trigger(action)
            return
        self._trigger(self.iface.actionSelect())
        self._pending_pick = (layer.id(), action, action_name)
        try:
            layer.selectionChanged.connect(self._on_pending_selection)
        except Exception:
            self._pending_pick = None
            return
        self.lbl_status.setText(f"请先在地图上点一下要{action_name}的要素，选中后自动切换到{action_name}。")
        self.iface.messageBar().pushMessage(
            "绘制", f"请先选中一个要素（在地图上点一下），选中后自动切换到{action_name}。",
            level=Qgis.MessageLevel.Info, duration=5,
        )

    def _trigger_toolbar_tool(self, keywords, not_found_text):
        """QGIS 没把旋转/缩放/重塑开放给插件接口，从高级数字化工具栏里按名字找。
        匹配要严格，不再拿关键字在 objectName / 文字 / 提示的拼接串里子串匹配：
        先找 objectName 含关键字（且含 Feature）且文字以关键字开头的，再找
        objectName 含关键字的（中文界面下文字是中文，开头匹配不上），最后找
        文字以关键字开头的（中文关键字走这条）；三轮都找不到才提示，绝不乱触发别的按钮。"""
        toolbar = None
        try:
            toolbar = self.iface.advancedDigitizeToolBar()
        except Exception:
            toolbar = None
        if toolbar is not None:
            actions = toolbar.actions()
            for keyword in keywords:
                kw = keyword.lower()
                for action in actions:
                    obj_name = (action.objectName() or "").lower()
                    text = (action.text() or "").replace("&", "").replace("...", "").strip().lower()
                    if kw in obj_name and "feature" in obj_name and text.startswith(kw):
                        action.trigger()
                        return
                for action in actions:
                    obj_name = (action.objectName() or "").lower()
                    if kw in obj_name:
                        action.trigger()
                        return
                for action in actions:
                    text = (action.text() or "").replace("&", "").replace("...", "").strip().lower()
                    if text.startswith(kw):
                        action.trigger()
                        return
        QMessageBox.information(self, "绘制", not_found_text)

    def _undo_stack(self):
        layer = self.iface.activeLayer()
        if not layer or layer.type() != Qgis.LayerType.Vector:
            return None
        try:
            buf = layer.editBuffer()
            return buf.undoStack() if buf is not None else None
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 编辑工具：选择 / 移动 / 顶点
    # ------------------------------------------------------------------
    def tool_select(self):
        self._trigger(self.iface.actionSelect())

    def tool_lasso_select(self):
        self._trigger(self.iface.actionSelectFreehand())

    def tool_move(self):
        if self._active_vector_layer() is None:
            return
        self._trigger(self.iface.actionMoveFeature())

    def tool_vertex(self):
        if self._active_vector_layer() is None:
            return
        self._trigger(self.iface.actionVertexTool())

    def tool_rotate(self):
        if self._active_vector_layer() is None:
            return
        self._trigger_toolbar_tool(
            ("Rotate", "旋转"),
            "QGIS 没把旋转工具开放给插件接口，请用 QGIS 自带的高级数字化工具栏里的旋转工具。",
        )

    def tool_scale(self):
        if self._active_vector_layer() is None:
            return
        self._trigger_toolbar_tool(
            ("Scale", "缩放"),
            "QGIS 没把缩放工具开放给插件接口，请用 QGIS 自带的高级数字化工具栏里的缩放工具。",
        )

    def tool_reshape(self):
        if self._active_vector_layer() is None:
            return
        self._trigger_toolbar_tool(
            ("Reshape", "重塑"),
            "QGIS 没把重塑工具开放给插件接口，请用 QGIS 自带的高级数字化工具栏里的重塑工具。",
        )

    # ------------------------------------------------------------------
    # 编辑工具：分割 / 简化 / 合并 / 删除 / 复制粘贴
    # ------------------------------------------------------------------
    def tool_split(self):
        if self._active_vector_layer() is None:
            return
        self._trigger(self.iface.actionSplitFeatures())

    def tool_simplify(self):
        if self._active_vector_layer() is None:
            return
        self._trigger(self.iface.actionSimplifyFeature())

    def tool_merge(self):
        """合并选中要素：几何取并集，属性取第一个选中要素的。"""
        self._cancel_pending_pick()
        layer = self._active_vector_layer()
        if layer is None:
            return
        ids = layer.selectedFeatureIds()
        if len(ids) < 2:
            QMessageBox.information(self, "绘制", "请先选中至少两个要素再合并。")
            return
        try:
            feats = [layer.getFeature(fid) for fid in ids]
            geoms = [f.geometry() for f in feats if f.hasGeometry() and not f.geometry().isEmpty()]
            if len(geoms) < 2:
                QMessageBox.warning(self, "绘制", "选中的要素没有足够的几何图形。")
                return
            combined = QgsGeometry.unaryUnion(geoms)
            if combined is None or combined.isEmpty():
                QMessageBox.warning(self, "绘制", "合并失败，几何图形无法合并。")
                return
            # 并集的几何类型要与图层兼容：两个不相接的多边形并集是 MultiPolygon，
            # 单面图层装不下；先拦截并明说原因，不要等 addFeature 失败才报笼统错误
            if QgsWkbTypes.isSingleType(layer.wkbType()) and combined.isMultipart():
                geom_name = {Qgis.GeometryType.Point: "点",
                             Qgis.GeometryType.Line: "线",
                             Qgis.GeometryType.Polygon: "面"}.get(layer.geometryType(), "要素")
                QMessageBox.warning(
                    self, "绘制",
                    f"所选{geom_name}不相接，无法合并为单个{geom_name}：并集是多个不相接的部分，"
                    "请选相接的要素再合并。")
                return
            new_feat = QgsFeature(layer.fields())
            new_feat.setGeometry(combined)
            new_feat.setAttributes(feats[0].attributes())
            layer.beginEditCommand("合并选中要素")
            if not layer.deleteFeatures(list(ids)):
                layer.destroyEditCommand()
                QMessageBox.warning(self, "绘制", "合并失败：无法删除原要素。")
                return
            if not layer.addFeature(new_feat):
                layer.destroyEditCommand()
                QMessageBox.warning(self, "绘制", "合并失败：无法添加合并后的要素（可能是几何类型不匹配或字段约束）。")
                return
            layer.endEditCommand()
            layer.removeSelection()
            layer.triggerRepaint()
        except Exception as exc:
            try:
                layer.destroyEditCommand()
            except Exception:  # nosec B110
                pass
            QMessageBox.warning(self, "绘制", f"合并失败：{exc}")

    def tool_delete(self):
        layer = self._active_vector_layer()
        if layer is None:
            return
        if not layer.selectedFeatureIds():
            QMessageBox.information(self, "绘制", "请先选中要删除的要素。")
            return
        self._trigger(self.iface.actionDeleteSelected())

    def tool_copy(self):
        layer = self.iface.activeLayer()
        if not layer or layer.type() != Qgis.LayerType.Vector or not layer.selectedFeatureIds():
            QMessageBox.information(self, "绘制", "请先选中要复制的要素。")
            return
        self._trigger(self.iface.actionCopyFeatures())

    def tool_paste(self):
        if self._active_vector_layer() is None:
            return
        self._trigger(self.iface.actionPasteFeatures())

    # ------------------------------------------------------------------
    # 编辑工具：环 / 部件
    # ------------------------------------------------------------------
    def tool_add_ring(self):
        layer = self._active_vector_layer()
        if layer is None:
            return
        if layer.geometryType() != Qgis.GeometryType.Polygon:
            QMessageBox.information(self, "绘制", "加环只对面图层有效，请先激活一个面图层。")
            return
        self._require_selection_or_pick(layer, self.iface.actionAddRing(), "加环")

    def tool_delete_ring(self):
        layer = self._active_vector_layer()
        if layer is None:
            return
        if layer.geometryType() != Qgis.GeometryType.Polygon:
            QMessageBox.information(self, "绘制", "删环只对面图层有效，请先激活一个面图层。")
            return
        self._require_selection_or_pick(layer, self.iface.actionDeleteRing(), "删环")

    def tool_add_part(self):
        layer = self._active_vector_layer()
        if layer is None:
            return
        self._require_selection_or_pick(layer, self.iface.actionAddPart(), "加部件")

    def tool_delete_part(self):
        layer = self._active_vector_layer()
        if layer is None:
            return
        self._require_selection_or_pick(layer, self.iface.actionDeletePart(), "删部件")

    # ------------------------------------------------------------------
    # 编辑工具：撤销 / 重做 / 保存
    # ------------------------------------------------------------------
    def tool_undo(self):
        self._cancel_pending_pick()
        stack = self._undo_stack()
        if stack is None:
            QMessageBox.information(self, "绘制", "当前图层没有可撤销的编辑。")
            return
        stack.undo()

    def tool_redo(self):
        self._cancel_pending_pick()
        stack = self._undo_stack()
        if stack is None:
            QMessageBox.information(self, "绘制", "当前图层没有可重做的编辑。")
            return
        stack.redo()

    def _drawing_target_layer(self):
        """当前正在画的目标图层（不新建）：只有面 + 形状模式时才用形状工具的
        图层；点 / 线模式（以及普通面）用下拉框选的图层 / 会话图层。
        形状工具对象画过形状后一直留着，不能无条件优先返回它，不然切到
        点 / 线画、点“保存编辑”会提交到旧面图层。没有正在画的模式时返回 None。"""
        if not self._mode_active:
            return None
        if self._category == "Polygon" and self._shape is not None and self._shape_tool is not None:
            try:
                layer = self._shape_tool.layer
            except Exception:
                layer = None
            if layer is not None:
                return layer
        target_id = self.cmb_draw_layer.currentData()
        if target_id:
            try:
                return QgsProject.instance().mapLayer(target_id)
            except Exception:
                return None
        layer_id = self._session_layers.get(self._category)
        if layer_id:
            try:
                return QgsProject.instance().mapLayer(layer_id)
            except Exception:
                return None
        return None

    def tool_save(self):
        """保存编辑：调 commitChanges() 提交并退出编辑模式，同时把地图工具切回
        选择工具（不在编辑状态了，留着画图工具点地图也画不上）。
        之前是 commitChanges(stopEditing=False)，保存后还留在编辑状态。
        保存的是正在画的目标图层（不是随便哪个激活图层）：对话框是浮动的，
        用户画图时可能在图层面板点到别的图层上。"""
        self._cancel_pending_pick()
        layer = self._drawing_target_layer()
        if layer is None:
            layer = self.iface.activeLayer()
        if not layer or layer.type() != Qgis.LayerType.Vector:
            QMessageBox.information(self, "绘制", "没有激活的矢量图层。")
            return
        if not layer.isEditable():
            QMessageBox.information(self, "绘制", f"图层“{layer.name()}”不在编辑状态，没有可保存的修改。")
            return
        try:
            modified = layer.isModified()
        except Exception:
            modified = True
        if not modified:
            QMessageBox.information(self, "绘制", f"图层“{layer.name()}”没有未保存的修改。")
            return
        if not layer.commitChanges():
            errors = "\n".join(layer.commitErrors())
            QMessageBox.warning(self, "绘制", f"保存失败：{errors or '未知错误'}")
            return
        # 提交成功，已退出编辑模式；把地图工具切回选择工具
        self._trigger(self.iface.actionSelect())
        memory_note = ""
        try:
            if layer.dataProvider().name() == "memory":
                memory_note = "（内存图层：修改只保存在工程里，关 QGIS 前记得保存工程，或用图层右键“另存为”存成文件）"
        except Exception:  # nosec B110
            pass
        self.iface.messageBar().pushMessage(
            "绘制", f"图层“{layer.name()}”的修改已保存，已退出编辑模式。要继续画，点一下点/线/面或形状按钮，会自动重新进入编辑。{memory_note}",
            level=Qgis.MessageLevel.Success, duration=6,
        )
        self.lbl_status.setText(f"已保存图层“{layer.name()}”的修改，已退出编辑模式。{memory_note}")
