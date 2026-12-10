# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : cell_search_dialog.py
 * Description : 搜索：在图层里按用户自选字段快速查找基站/小区，
 *               双击或点“定位”缩放到该要素并高亮选中。
 * Author      : GUYU
 * Created     : 2026-12-04
 * License     : GNU GPL v3+
 ***************************************************************************
"""

import math
import re

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QGuiApplication
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QListWidget, QListWidgetItem, QMessageBox,
    QMenu, QApplication,
)
from qgis.core import (
    QgsProject, QgsSettings, QgsRectangle,
    QgsPointXY, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsDistanceArea, Qgis, QgsFeatureRequest, QgsMessageLog, QgsExpression,
)
from qgis.gui import QgsVertexMarker

MAX_RESULTS = 500


class CellSearchDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self._layer_id = None
        # 勾选的图层 id（按列表顺序）；第一个勾选的为主图层
        self._layer_ids = []
        self.coord_marker = None
        # 手动在图层列表里勾选过图层后，固定用勾选的图层，不再跟随激活图层；点“刷新”恢复跟随
        self._layer_manual = False
        self.setWindowTitle("搜索")
        self.resize(440, 560)

        main_layout = QVBoxLayout(self)

        # 0. 搜索图层：可勾选一个、多个或全部图层
        row_layer = QHBoxLayout()
        row_layer.addWidget(QLabel("搜索图层："))
        self.btn_select_all = QPushButton("全选")
        self.btn_select_all.clicked.connect(self._select_all_layers)
        row_layer.addWidget(self.btn_select_all)
        self.btn_select_none = QPushButton("全不选")
        self.btn_select_none.clicked.connect(self._select_no_layers)
        row_layer.addWidget(self.btn_select_none)
        row_layer.addStretch(1)
        self.btn_refresh_layer = QPushButton("刷新")
        self.btn_refresh_layer.setToolTip("重新跟随当前激活图层")
        self.btn_refresh_layer.clicked.connect(self.refresh_layers)
        row_layer.addWidget(self.btn_refresh_layer)
        main_layout.addLayout(row_layer)

        self.list_layers = QListWidget()
        self.list_layers.setMaximumHeight(92)
        self.list_layers.itemChanged.connect(self._on_layer_item_changed)
        main_layout.addWidget(self.list_layers)

        # 1. 字段选择 + 关键词
        row_search = QHBoxLayout()
        row_search.addWidget(QLabel("查询字段："))
        self.cmb_field = QComboBox()
        self.cmb_field.setMinimumWidth(150)
        row_search.addWidget(self.cmb_field)

        self.txt_keyword = QLineEdit()
        self.txt_keyword.setPlaceholderText("输入关键词，回车搜索")
        self.txt_keyword.returnPressed.connect(self.run_search)
        row_search.addWidget(self.txt_keyword)

        self.btn_search = QPushButton("搜索")
        self.btn_search.clicked.connect(self.run_search)
        row_search.addWidget(self.btn_search)
        main_layout.addLayout(row_search)

        # 2. 匹配方式
        row_mode = QHBoxLayout()
        row_mode.addWidget(QLabel("匹配方式："))
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItems(["包含", "精确", "开头是"])
        row_mode.addWidget(self.cmb_mode)
        self.lbl_count = QLabel("就绪")
        row_mode.addWidget(self.lbl_count)
        row_mode.addStretch()
        main_layout.addLayout(row_mode)

        # 2.5 经纬度定位
        row_coord = QHBoxLayout()
        row_coord.addWidget(QLabel("经纬度："))
        self.txt_coord = QLineEdit()
        self.txt_coord.setPlaceholderText("如 91.065000 29.647250，支持逗号/空格分隔，经纬顺序自动识别")
        self.txt_coord.returnPressed.connect(self.run_coord_search)
        row_coord.addWidget(self.txt_coord)
        self.btn_coord = QPushButton("定位")
        self.btn_coord.clicked.connect(self.run_coord_search)
        row_coord.addWidget(self.btn_coord)
        main_layout.addLayout(row_coord)

        # 3. 结果列表
        self.list_results = QListWidget()
        self.list_results.itemDoubleClicked.connect(self.locate_selected)
        self.list_results.itemSelectionChanged.connect(self.on_selection_changed)
        self.list_results.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_results.customContextMenuRequested.connect(self._show_list_menu)
        main_layout.addWidget(self.list_results)

        # 4. 详情 + 按钮
        self.lbl_detail = QLabel("未选择")
        self.lbl_detail.setWordWrap(True)
        # 属性文本可用鼠标选中；右键菜单自己提供，点哪里都能复制，不用先拖选文字
        self.lbl_detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.lbl_detail.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.lbl_detail.customContextMenuRequested.connect(self._show_detail_menu)
        main_layout.addWidget(self.lbl_detail)

        row_btn = QHBoxLayout()
        self.btn_locate = QPushButton("定位到选中项")
        self.btn_locate.setFixedHeight(32)
        self.btn_locate.setStyleSheet("font-weight: bold;")
        self.btn_locate.clicked.connect(self.locate_selected)
        row_btn.addWidget(self.btn_locate)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        row_btn.addWidget(self.btn_close)
        main_layout.addLayout(row_btn)

        # 跟着 QGIS 当前激活图层走：图层面板里点哪个图层，搜索就查哪个
        try:
            self.iface.currentLayerChanged.connect(self.sync_to_active_layer)
        except Exception as e:
            QgsMessageLog.logMessage(
                f"搜索：跟随激活图层的信号连接失败（{e}），切换图层后搜索图层不再自动跟随。",
                "网优助手", Qgis.MessageLevel.Warning)

    def closeEvent(self, event):
        """关闭面板：移除经纬度定位留下的红十字标记。"""
        if self.coord_marker is not None:
            try:
                self.iface.mapCanvas().scene().removeItem(self.coord_marker)
            except Exception:  # nosec B110
                pass
            self.coord_marker = None
        super().closeEvent(event)

    # ------------------------------------------------------------------
    def refresh_layer(self):
        """每次打开时重新读取图层列表（wangyouzhushou.py 调用，保持兼容）。"""
        self.refresh_layers()

    def refresh_layers(self):
        """列出工程里全部矢量图层，恢复跟随当前激活图层（没有时用 Main_GCell，再没有用第一个图层）。
        用户手动勾选过多图层时，再打开面板只要图层集合没变就保留已有勾选，不再强制只勾激活图层。"""
        layers = [layer for layer in QgsProject.instance().mapLayers().values()
                  if layer.type() == Qgis.LayerType.Vector]
        new_ids = [layer.id() for layer in layers]
        if self._layer_manual and self.list_layers.count() > 0:
            old_ids = [self.list_layers.item(i).data(Qt.ItemDataRole.UserRole)
                       for i in range(self.list_layers.count())]
            if old_ids == new_ids:
                # 图层集合没变：只更新名称，保留已有勾选
                self.list_layers.blockSignals(True)
                for i, layer in enumerate(layers):
                    self.list_layers.item(i).setText(layer.name())
                self.list_layers.blockSignals(False)
                self._apply_layers()
                return
        # 图层集合变了（或第一次打开、或从未手动选过）：重建列表，默认只勾跟随的图层
        self._layer_manual = False
        self.list_layers.blockSignals(True)
        self.list_layers.clear()
        qgs_settings = QgsSettings()
        main_id = qgs_settings.value("WangYouZhuShou/main_gcell_layer_id", "")
        active = self.iface.activeLayer()
        active_id = active.id() if active and active.type() == Qgis.LayerType.Vector else ""
        layer_ids = [layer.id() for layer in layers]
        if active_id in layer_ids:
            default_id = active_id
        elif main_id in layer_ids:
            default_id = main_id
        elif layers:
            default_id = layers[0].id()
        else:
            default_id = ""
        for layer in layers:
            item = QListWidgetItem(layer.name())
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if layer.id() == default_id else Qt.CheckState.Unchecked
            )
            item.setData(Qt.ItemDataRole.UserRole, layer.id())
            self.list_layers.addItem(item)
        self.list_layers.blockSignals(False)
        self._apply_layers()

    def selected_layers(self):
        """返回勾选的图层对象（按 id 重新取，删了的图层自动跳过）。"""
        layers = []
        for lid in self._layer_ids:
            layer = QgsProject.instance().mapLayer(lid)
            if layer is not None and layer.type() == Qgis.LayerType.Vector:
                layers.append(layer)
        return layers

    def _item_layer_fid(self, item):
        """结果项里存的是 (图层 id, 要素 id)；返回 (图层对象, 要素 id)。
        旧格式的结果项没有存图层 id 时，按第一个勾选的图层 id 重新取（不缓存图层对象，图层删了就返回 None）。"""
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, (tuple, list)) and len(data) == 2:
            return QgsProject.instance().mapLayer(data[0]), data[1]
        layer = None
        if self._layer_ids:
            layer = QgsProject.instance().mapLayer(self._layer_ids[0])
        return layer, data

    def _select_all_layers(self):
        """全选：勾选列表里全部图层。"""
        self._layer_manual = True
        self.list_layers.blockSignals(True)
        for i in range(self.list_layers.count()):
            self.list_layers.item(i).setCheckState(Qt.CheckState.Checked)
        self.list_layers.blockSignals(False)
        self._apply_layers()

    def _select_no_layers(self):
        """全不选：取消全部勾选。"""
        self._layer_manual = True
        self.list_layers.blockSignals(True)
        for i in range(self.list_layers.count()):
            self.list_layers.item(i).setCheckState(Qt.CheckState.Unchecked)
        self.list_layers.blockSignals(False)
        self._apply_layers()

    def _on_layer_item_changed(self, item):
        """用户在图层列表里勾选/取消勾选：固定用勾选的图层，不再跟随激活图层。
        刚勾上的图层，图层面板也切过去，不用再去左侧手动点。"""
        self._layer_manual = True
        if item.checkState() == Qt.CheckState.Checked:
            layer = QgsProject.instance().mapLayer(item.data(Qt.ItemDataRole.UserRole))
            if layer:
                try:
                    active = self.iface.activeLayer()
                    if active is None or active.id() != layer.id():
                        self.iface.setActiveLayer(layer)
                except Exception:  # nosec B110
                    pass
        self._apply_layers()

    def _apply_layers(self):
        """按勾选设定搜索图层（第一个勾选的为主图层），并重填字段下拉框。"""
        self._layer_ids = []
        for i in range(self.list_layers.count()):
            item = self.list_layers.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                lid = item.data(Qt.ItemDataRole.UserRole)
                if lid:
                    self._layer_ids.append(lid)
        layers = self.selected_layers()
        self._layer_id = self._layer_ids[0] if self._layer_ids else None
        self._fill_field_combo()
        self.list_results.clear()
        self.lbl_detail.setText("未选择")
        if not layers:
            self.lbl_count.setText("未勾选图层，请先在上面勾选至少一个图层")
            return
        if len(layers) == 1:
            self.lbl_count.setText(f"图层：{layers[0].name()}（{layers[0].featureCount()} 个要素）")
        else:
            total = sum(layer.featureCount() for layer in layers)
            self.lbl_count.setText(f"已选 {len(layers)} 个图层（共 {total} 个要素）")

    def _fill_field_combo(self):
        """按勾选图层的字段并集重填字段下拉框，尽量保留之前选中的字段。"""
        previous = self.cmb_field.currentText()
        self.cmb_field.clear()
        layers = self.selected_layers()
        if not layers:
            return
        seen = []
        for layer in layers:
            for f in layer.fields():
                if f.name() not in seen:
                    seen.append(f.name())
        self.cmb_field.addItem("全部字段")
        self.cmb_field.addItems(seen)
        if previous and previous in seen:
            self.cmb_field.setCurrentText(previous)
            return
        if previous == "全部字段":
            self.cmb_field.setCurrentIndex(0)
            return
        # 默认优先选中小区名一列
        cellname_col = QgsSettings().value("WangYouZhuShou/field_cellname", "")
        if cellname_col and cellname_col in seen:
            self.cmb_field.setCurrentText(cellname_col)

    def sync_to_active_layer(self, *args):
        """QGIS 图层面板里切换激活图层时，搜索图层跟着切换（只跟矢量图层）。
        用户在列表里手动勾选过图层后不再自动跟随，点“刷新”恢复跟随。"""
        if self._layer_manual:
            return
        layer = self.iface.activeLayer()
        if not layer or layer.type() != Qgis.LayerType.Vector:
            return
        # 已经是勾选的唯一图层时不用动
        if self._layer_ids == [layer.id()]:
            return
        found = False
        self.list_layers.blockSignals(True)
        for i in range(self.list_layers.count()):
            item = self.list_layers.item(i)
            lid = item.data(Qt.ItemDataRole.UserRole)
            if lid == layer.id():
                found = True
                item.setCheckState(Qt.CheckState.Checked)
            else:
                item.setCheckState(Qt.CheckState.Unchecked)
        self.list_layers.blockSignals(False)
        if not found:
            # 新图层还没进列表（对话框打开后才新建的图层）：重建列表，默认跟到当前激活图层
            self.refresh_layers()
            return
        self._apply_layers()

    def _display_name(self, feat):
        qgs_settings = QgsSettings()
        cellname_col = qgs_settings.value("WangYouZhuShou/field_cellname", "")
        if cellname_col and cellname_col in [f.name() for f in feat.fields()]:
            val = feat[cellname_col]
            if val is not None and str(val).strip() != "":
                return str(val)
        return f"要素 {feat.id()}"

    def _matches(self, value, keyword, mode):
        text = "" if value is None else str(value)
        if mode == "精确":
            return text.lower() == keyword
        if mode == "开头是":
            return text.lower().startswith(keyword)
        return keyword in text.lower()

    def _search_expression(self, field, keyword_lower, mode):
        """指定字段搜索用的表达式：先在 C++ 层筛一遍，比逐要素 Python 比对快。
        用 strpos 做字面子串匹配——LIKE 的 % 和 _ 在小区名里很常见（LS_城关区_…），用 LIKE 会误匹配。
        返回表达式字符串；拼不出来返回 None（调用处回落全量扫描）。
        注意：浮点字段的转字符串格式与 Python str() 略有不同（如 120.0 在表达式里是 "120"），
        搜 "120.0" 这类写法可能漏配，搜 "120" 不受影响。"""
        try:
            field_quoted = '"' + field.replace('"', '""') + '"'
            keyword_sql = "'" + keyword_lower.replace("'", "''") + "'"
            value_expr = f"lower(to_string({field_quoted}))"
            if mode == "精确":
                return f"{value_expr} = {keyword_sql}"
            if mode == "开头是":
                return f"strpos({value_expr}, {keyword_sql}) = 0"
            return f"strpos({value_expr}, {keyword_sql}) >= 0"
        except Exception:
            return None

    def run_search(self):
        # 搜索时以当前激活图层为准，先同步一次
        self.sync_to_active_layer()
        layers = self.selected_layers()
        if not layers:
            QMessageBox.warning(self, "搜索", "请先勾选至少一个搜索图层。")
            return

        keyword = self.txt_keyword.text().strip()
        if not keyword:
            self.lbl_count.setText("请输入关键词")
            return
        keyword_lower = keyword.lower()
        mode = self.cmb_mode.currentText()
        field = self.cmb_field.currentText()
        multi = len(layers) > 1

        self.list_results.clear()
        count = 0
        truncated = False
        searched_layers = 0
        for layer in layers:
            if field != "全部字段" and not any(f.name() == field for f in layer.fields()):
                continue  # 这个图层没有所选字段，跳过
            searched_layers += 1
            if field == "全部字段":
                features = layer.getFeatures()
            else:
                # 指定字段：先用表达式在 C++ 层筛一遍，候选集再用 Python 精确比对一次（防表达式与 Python 在浮点转字符串上不一致导致多配）；
                # 表达式解析不过时回落全量扫描
                expression = self._search_expression(field, keyword_lower, mode)
                if expression and not QgsExpression(expression).hasParserError():
                    try:
                        features = layer.getFeatures(QgsFeatureRequest().setFilterExpression(expression))
                    except Exception:
                        features = layer.getFeatures()
                else:
                    features = layer.getFeatures()
            for feat in features:
                if field == "全部字段":
                    hit = any(
                        self._matches(val, keyword_lower, mode)
                        for val in feat.attributes()
                    )
                else:
                    hit = self._matches(feat[field], keyword_lower, mode)
                if not hit:
                    continue
                count += 1
                if count > MAX_RESULTS:
                    truncated = True
                    break
                if field == "全部字段":
                    label = self._display_name(feat)
                else:
                    label = f"{self._display_name(feat)}  |  {field}: {feat[field]}"
                if multi:
                    label = f"[{layer.name()}] {label}"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, (layer.id(), feat.id()))
                self.list_results.addItem(item)
            if truncated:
                break

        shown = self.list_results.count()
        msg = f"找到 {count} 个" if not truncated else f"找到 {count} 个以上，仅显示前 {MAX_RESULTS} 个"
        self.lbl_count.setText(msg + f"（共 {searched_layers} 个图层）")
        if shown == 0:
            self.lbl_detail.setText("没有匹配的结果，换个字段或关键词试试。")


    def _dock_near(self):
        """窗口紧挨着屏幕右侧、上下居中停放。取对话框所在的屏幕（QGIS 在副屏时跟过去），
        拿不到时用 QGIS 主窗口所在的屏幕，最后才回落主屏幕。"""
        screen = self.screen()
        if screen is None:
            try:
                screen = self.iface.mainWindow().screen()
            except Exception:
                screen = None
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        w, h = self.width(), self.height()
        # right() 是最后一个像素，+1 才是右边缘，窗口右边缘正好贴住屏幕右边缘
        x = avail.right() - w + 1
        y = avail.center().y() - h // 2
        x = max(avail.left(), min(x, avail.right() - w + 1))
        y = max(avail.top(), min(y, avail.bottom() - h))
        self.move(x, y)

    def _zoom_rect(self, rect, crs):
        """定位时的缩放范围：目标放得大一点，占满视图约八成；点要素给一个最小范围。"""
        if crs.isGeographic():
            min_half = 0.0015  # 约 170 米
        else:
            min_half = 60.0    # 60 米
        cx = rect.center().x()
        cy = rect.center().y()
        half_w = max(rect.width() * 0.5 * 1.2, min_half)
        half_h = max(rect.height() * 0.5 * 1.2, min_half)
        return QgsRectangle(cx - half_w, cy - half_h, cx + half_w, cy + half_h)

    def parse_lonlat(self, text):
        """解析经纬度：支持空格/逗号分隔，经度纬度任意顺序。返回 (lon, lat) 或 None。"""
        nums = re.findall(r"-?\d+(?:\.\d+)?", text)
        if len(nums) != 2:
            return None
        try:
            a, b = float(nums[0]), float(nums[1])
        except ValueError:
            return None
        # 纬度最大 90，大于 90 的那个一定是经度；都不大于 90 时默认经度在前
        if a > 90 and b <= 90:
            lon, lat = a, b
        elif b > 90 and a <= 90:
            lon, lat = b, a
        else:
            lon, lat = a, b
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            return None
        return lon, lat

    def _site_point(self, geom):
        """扇区起点（站址）：扇区多边形的第一个顶点就是基站位置；点要素取自身；
        其他几何取第一个顶点，取不到回落质心。"""
        if geom.isEmpty():
            return None
        try:
            pt = geom.vertexAt(0)
            if pt is not None and not pt.isEmpty():
                return QgsPointXY(pt)
        except Exception:  # nosec B110
            pass
        try:
            return geom.centroid().asPoint()
        except Exception:
            return None

    def run_coord_search(self):
        """经纬度定位：在地图上标出该点，并列出最近的 10 个小区。"""
        # 搜索时以当前激活图层为准，先同步一次
        self.sync_to_active_layer()
        layers = self.selected_layers()
        if not layers:
            QMessageBox.warning(self, "搜索", "请先勾选至少一个搜索图层。")
            return
        parsed = self.parse_lonlat(self.txt_coord.text())
        if not parsed:
            QMessageBox.warning(
                self, "经纬度定位",
                "解析失败。请输入两个数字，例如：\n91.065000 29.647250\n91.065000, 29.647250\n29.647250 91.065000",
            )
            return
        lon, lat = parsed
        pt_wgs = QgsPointXY(lon, lat)
        canvas = self.iface.mapCanvas()
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")

        # 在地图上标出该点并缩放到附近
        canvas_crs = canvas.mapSettings().destinationCrs()
        if canvas_crs != wgs84:
            try:
                pt_canvas = QgsCoordinateTransform(wgs84, canvas_crs, QgsProject.instance()).transform(pt_wgs)
            except Exception:
                QMessageBox.warning(self, "经纬度定位", "该坐标超出工程坐标系的有效范围，无法定位。")
                return
        else:
            pt_canvas = pt_wgs
        if self.coord_marker is not None:
            try:
                canvas.scene().removeItem(self.coord_marker)
            except Exception:  # nosec B110
                pass
        marker = QgsVertexMarker(canvas)
        marker.setCenter(pt_canvas)
        marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
        marker.setColor(QColor(255, 0, 0))
        marker.setIconSize(18)
        marker.setPenWidth(3)
        self.coord_marker = marker
        buf = 0.0015 if canvas_crs.isGeographic() else 60.0
        canvas.setExtent(QgsRectangle(pt_canvas.x() - buf, pt_canvas.y() - buf,
                                      pt_canvas.x() + buf, pt_canvas.y() + buf))
        canvas.refresh()
        self._dock_near()

        # 找最近的 10 个小区（按与站址的大地距离排序，站址取扇区起点的第一个顶点；多图层时放一起排）
        multi = len(layers) > 1
        da = QgsDistanceArea()
        da.setEllipsoid("WGS84")
        ranked = []
        seen = set()
        # 先用包围盒粗筛再精确算距离：半宽从 0.05°（约 5km）起，每次 ×5 扩大；
        # 只有第 10 个候选的距离小于包围盒半宽（米）时才停——否则包围盒外的要素仍可能更近。
        half_deg = 0.05
        while True:
            rect_wgs = QgsRectangle(lon - half_deg, lat - half_deg,
                                    lon + half_deg, lat + half_deg)
            # 包围盒半宽换算成米：取经向值（纬度方向是 half_deg * 111320 米，经向要乘 cos(lat)）
            half_m = half_deg * 111320.0 * abs(math.cos(math.radians(lat)))
            for layer in layers:
                layer_crs = layer.crs()
                if layer_crs == wgs84:
                    rect_layer = rect_wgs
                    to_wgs = None
                else:
                    try:
                        rect_layer = QgsCoordinateTransform(
                            wgs84, layer_crs, QgsProject.instance()
                        ).transformBoundingBox(rect_wgs)
                        to_wgs = QgsCoordinateTransform(
                            layer_crs, wgs84, QgsProject.instance())
                    except Exception:  # nosec B112
                        continue
                request = QgsFeatureRequest().setFilterRect(rect_layer)
                for feat in layer.getFeatures(request):
                    key = (layer.id(), feat.id())
                    if key in seen:
                        continue
                    seen.add(key)
                    geom = feat.geometry()
                    if geom.isEmpty():
                        continue
                    site = self._site_point(geom)
                    if site is None:
                        continue
                    if to_wgs is not None:
                        try:
                            site = to_wgs.transform(site)
                        except Exception:  # nosec B112
                            continue  # 该要素站址超出图层坐标系有效范围，跳过
                    ranked.append((da.measureLine(pt_wgs, site), layer.id(), feat.id(), feat, layer))
            ranked.sort(key=lambda item: item[0])
            if len(ranked) >= 10 and ranked[9][0] < half_m:
                break
            if half_deg >= 180:
                break
            half_deg *= 5
        ranked = ranked[:10]

        self.list_results.clear()
        for dist, layer_id, fid, feat, layer in ranked[:10]:
            label = f"{self._display_name(feat)}  |  {dist:.0f} 米"
            if multi:
                label = f"[{layer.name()}] {label}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, (layer_id, fid))
            self.list_results.addItem(item)
        self.lbl_count.setText(f"经度 {lon}，纬度 {lat}，最近 10 个小区（按距离排序）")
        self.lbl_detail.setText("双击列表项可定位到该小区。")

    def _show_detail_menu(self, pos):
        """属性摘要右键菜单：选了要素后直接右键就能复制，不用先拖选文字。"""
        menu = QMenu(self)
        if self.lbl_detail.hasSelectedText():
            act_sel = menu.addAction("复制选中文字")
            act_sel.triggered.connect(
                lambda: QApplication.clipboard().setText(self.lbl_detail.selectedText())
            )
        act_all = menu.addAction("复制全部属性")
        act_all.triggered.connect(self._copy_detail_attrs)
        menu.exec(self.lbl_detail.mapToGlobal(pos))

    def _copy_detail_attrs(self):
        """复制当前选中要素的全部属性（不限于摘要里显示的前 8 个字段）。"""
        lines = []
        items = self.list_results.selectedItems()
        if items:
            layer, fid = self._item_layer_fid(items[0])
            if layer:
                feat = layer.getFeature(fid)
                if feat.isValid():
                    lines = [
                        f"{f.alias() or f.name()}: {feat[f.name()]}"
                        for f in feat.fields()
                        if feat[f.name()] is not None and str(feat[f.name()]).strip() != ""
                    ]
        if not lines:
            lines = [self.lbl_detail.text()]
        QApplication.clipboard().setText("\n".join(lines))

    def _show_list_menu(self, pos):
        """结果列表右键菜单：复制该项文字。"""
        item = self.list_results.itemAt(pos)
        if item is None:
            return
        menu = QMenu(self)
        act = menu.addAction("复制该项")
        act.triggered.connect(lambda: QApplication.clipboard().setText(item.text()))
        menu.exec(self.list_results.mapToGlobal(pos))

    def on_selection_changed(self):
        items = self.list_results.selectedItems()
        if not items:
            return
        layer, fid = self._item_layer_fid(items[0])
        if not layer:
            return
        feat = layer.getFeature(fid)
        if not feat.isValid():
            return
        parts = []
        for f in feat.fields():
            val = feat[f.name()]
            if val is not None and str(val).strip() != "":
                parts.append(f"{f.alias() or f.name()}: {val}")
        self.lbl_detail.setText("  |  ".join(parts[:8]))

    def locate_selected(self):
        items = self.list_results.selectedItems()
        if not items:
            QMessageBox.information(self, "搜索", "请先在结果列表里选一项。")
            return
        layer, fid = self._item_layer_fid(items[0])
        if not layer:
            return
        feat = layer.getFeature(fid)
        if not feat.isValid() or feat.geometry().isEmpty():
            QMessageBox.warning(self, "搜索", "该要素没有几何图形，无法定位。")
            return

        canvas = self.iface.mapCanvas()
        rect = self._zoom_rect(feat.geometry().boundingBox(), layer.crs())
        # setExtent 要的是画布坐标系的范围：图层与工程坐标系不一致时先转过去，
        # 否则经纬度数值会被当成米用，地图跳到原点附近
        canvas_crs = canvas.mapSettings().destinationCrs()
        if layer.crs() != canvas_crs:
            try:
                rect = QgsCoordinateTransform(
                    layer.crs(), canvas_crs, QgsProject.instance()
                ).transformBoundingBox(rect)
            except Exception:
                QMessageBox.warning(self, "搜索", "该要素超出工程坐标系的有效范围，无法定位。")
                return
        canvas.setExtent(rect)
        canvas.refresh()

        try:
            layer.selectByIds([fid])
        except Exception as e:
            QgsMessageLog.logMessage(
                f"搜索：定位后选中要素失败（图层 {layer.name()}，要素 {fid}）：{e}",
                "网优助手", Qgis.MessageLevel.Warning)
        try:
            if hasattr(canvas, "flashFeatureIds"):
                canvas.flashFeatureIds(layer, [fid])
        except Exception:  # nosec B110
            pass
        self._dock_near()
        self.lbl_detail.setText(f"已定位：{self._display_name(feat)}")
