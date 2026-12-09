# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : fast_identify_dialog.py
 * Description : 要素识别结果面板：按 GeoLibre 识别的做法——单图层 / 全部可见
 *               图层两种模式，只查已渲染的要素（空间索引缓存），结果按图
 *               层分组显示；悬停只看要素名，属性表用字段别名，栅格可读像元值。
 * Author      : GUYU
 * Created     : 2026-12-07
 * License     : GNU GPL v3+
 ***************************************************************************
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QGuiApplication, QKeySequence, QShortcut
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QTreeWidget, QTreeWidgetItem, QTableWidget,
    QTableWidgetItem, QHeaderView, QMessageBox, QApplication,
    QMenu, QAbstractItemView, QCheckBox,
)
from qgis.gui import QgsMapToolPan
from qgis.core import (
    QgsProject, QgsSettings, QgsRectangle, QgsCoordinateTransform,
    QgsExpression, QgsExpressionContext, QgsExpressionContextUtils, Qgis,
    QgsMessageLog,
)


class FastIdentifyDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self._layer = None
        self._layer_id = None
        # 用户自选的显示名称字段（"" = 默认，按图层显示表达式/小区名字段）
        self._display_field = ""
        # (图层 id, 要素 id) -> 要素；栅格像元值另存 _raster_values
        self._features = {}
        self._feature_layers = {}
        self._raster_values = {}
        # 本对话框高亮过的图层 id（持久记着，换图层点下一个时也要清掉上一个的高亮）
        self._highlighted_layer_ids = set()
        self.setWindowTitle("要素识别")
        self.resize(460, 520)

        main_layout = QVBoxLayout(self)

        # 图层选择
        row_layer = QHBoxLayout()
        row_layer.addWidget(QLabel("识别图层："))
        self.cmb_layer = QComboBox()
        self.cmb_layer.currentIndexChanged.connect(self._on_layer_changed)
        row_layer.addWidget(self.cmb_layer)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh_layers)
        row_layer.addWidget(self.btn_refresh)
        main_layout.addLayout(row_layer)

        # 显示名称：用户自选一个字段当要素名
        row_name = QHBoxLayout()
        row_name.addWidget(QLabel("显示名称："))
        self.cmb_display_name = QComboBox()
        self.cmb_display_name.currentIndexChanged.connect(self._on_display_name_changed)
        row_name.addWidget(self.cmb_display_name)
        row_name.addStretch(1)
        main_layout.addLayout(row_name)

        # 全图层模式 + 分组展开/折叠
        row_mode = QHBoxLayout()
        self.chk_all = QCheckBox("识别所有可见图层")
        self.chk_all.toggled.connect(self._on_all_toggled)
        row_mode.addWidget(self.chk_all)
        row_mode.addStretch(1)
        self.btn_expand_all = QPushButton("全部展开")
        self.btn_expand_all.clicked.connect(self._expand_all_groups)
        row_mode.addWidget(self.btn_expand_all)
        self.btn_collapse_all = QPushButton("全部折叠")
        self.btn_collapse_all.clicked.connect(self._collapse_all_groups)
        row_mode.addWidget(self.btn_collapse_all)
        main_layout.addLayout(row_mode)

        self.lbl_hint = QLabel("点击地图上的要素查看属性（只查上面选定的图层）；重叠处重复点击可逐个切换；鼠标悬停只看名字。")
        self.lbl_hint.setWordWrap(True)
        main_layout.addWidget(self.lbl_hint)

        # 命中结果：按图层分组，可展开/折叠（一点可能压着多个扇区）
        self.tree_results = QTreeWidget()
        self.tree_results.setHeaderHidden(True)
        self.tree_results.setColumnCount(1)
        self.tree_results.itemSelectionChanged.connect(self._on_result_selected)
        self.tree_results.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree_results.customContextMenuRequested.connect(self._show_list_menu)
        main_layout.addWidget(self.tree_results)

        # 属性表
        self.table_attrs = QTableWidget(0, 2)
        self.table_attrs.setHorizontalHeaderLabels(["字段", "值"])
        self.table_attrs.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table_attrs.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        # 拖选复制：按住鼠标拖过多个格子可选中一片，右键或 Ctrl+C 复制
        self.table_attrs.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table_attrs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        copy_shortcut = QShortcut(QKeySequence.StandardKey.Copy, self.table_attrs)
        copy_shortcut.activated.connect(self._copy_selected_cells)
        self.table_attrs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_attrs.customContextMenuRequested.connect(self._show_table_menu)
        main_layout.addWidget(self.table_attrs)

        row_btn = QHBoxLayout()
        self.btn_zoom = QPushButton("定位到要素")
        self.btn_zoom.setStyleSheet("font-weight: bold;")
        self.btn_zoom.clicked.connect(self.zoom_to_selected)
        row_btn.addWidget(self.btn_zoom)
        self.btn_copy = QPushButton("复制属性")
        self.btn_copy.clicked.connect(self.copy_attrs)
        row_btn.addWidget(self.btn_copy)
        self.btn_edit_geom = QPushButton("编辑几何")
        self.btn_edit_geom.clicked.connect(self.edit_geometry)
        row_btn.addWidget(self.btn_edit_geom)
        self.btn_edit_attrs = QPushButton("编辑属性")
        self.btn_edit_attrs.clicked.connect(self.edit_attributes)
        row_btn.addWidget(self.btn_edit_attrs)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        row_btn.addWidget(self.btn_close)
        main_layout.addLayout(row_btn)

        self.refresh_layers()
        # 跟着 QGIS 当前激活图层走：图层面板里点哪个图层，识别就查哪个
        try:
            self.iface.currentLayerChanged.connect(self.sync_to_active_layer)
        except Exception as e:
            QgsMessageLog.logMessage(
                f"要素识别：跟随激活图层的信号连接失败（{e}），切换图层后识别图层不再自动跟随。",
                "网优助手", Qgis.MessageLevel.Warning)
        # 图层被删时清掉该图层的结果和缓存（地图工具那边只清自己的索引缓存）
        try:
            QgsProject.instance().layersRemoved.connect(self._on_layers_removed)
        except Exception as e:
            QgsMessageLog.logMessage(
                f"要素识别：图层删除信号连接失败（{e}），图层被删后识别面板可能残留旧结果。",
                "网优助手", Qgis.MessageLevel.Warning)

    def showEvent(self, event):
        """每次面板显示时，把当前选中要素的属性表按最新数据重刷一遍：
        要素表单是非模态的，编辑完关表单后不会自动通知这里，靠下次显示时刷新兜底。"""
        super().showEvent(event)
        try:
            self._refresh_selected_feature()
        except Exception:  # nosec B110
            pass

    def _refresh_selected_feature(self):
        """按最新数据重取当前选中要素并重刷属性表（不重新高亮、不闪烁）。"""
        key = self._selected_item_key()
        if key is None or key[1] == -1:
            return
        layer = QgsProject.instance().mapLayer(key[0])
        if layer is None:
            return
        fresh = layer.getFeature(key[1])
        if not fresh.isValid():
            return
        self._features[key] = fresh
        self._render_attr_table(fresh)

    def _render_attr_table(self, feat):
        """把一个要素的属性按 _attr_rows 画进属性表。"""
        rows = self._attr_rows(feat)
        self.table_attrs.setRowCount(len(rows))
        for row, (name, val) in enumerate(rows):
            self.table_attrs.setItem(row, 0, QTableWidgetItem(str(name)))
            self.table_attrs.setItem(row, 1, QTableWidgetItem(str(val)))

    def _on_layers_removed(self, layer_ids):
        """图层被删时清掉该图层的结果和缓存：结果集、栅格像元值、高亮记录、树里的分组。"""
        removed = set(layer_ids)
        for key in [k for k in self._features if k[0] in removed]:
            del self._features[key]
        for key in [k for k in self._feature_layers if k[0] in removed]:
            del self._feature_layers[key]
        for lid in [lid for lid in self._raster_values if lid in removed]:
            del self._raster_values[lid]
        self._highlighted_layer_ids -= removed
        for i in range(self.tree_results.topLevelItemCount() - 1, -1, -1):
            group = self.tree_results.topLevelItem(i)
            for j in range(group.childCount() - 1, -1, -1):
                child = group.child(j)
                if child.data(0, Qt.ItemDataRole.UserRole + 1) in removed:
                    group.removeChild(child)
            if group.childCount() == 0:
                self.tree_results.takeTopLevelItem(i)
        key = self._selected_item_key()
        if key is not None and key[0] in removed:
            self.table_attrs.setRowCount(0)
        if self._layer_id in removed:
            # 当前识别图层被删了：从下拉框里去掉，换第一个剩下的图层。
            # 这里不走 _on_layer_changed（它会清空整棵结果树，把其他图层的结果也清掉），
            # 直接换当前图层并更新提示。
            old_id = self._layer_id
            self._layer = None
            self._layer_id = None
            idx = self.cmb_layer.findData(old_id)
            self.cmb_layer.blockSignals(True)
            if idx != -1:
                self.cmb_layer.removeItem(idx)
            if self.cmb_layer.count() > 0:
                self.cmb_layer.setCurrentIndex(0)
                new_id = self.cmb_layer.currentData()
                self._layer_id = new_id
                self._layer = QgsProject.instance().mapLayer(new_id) if new_id else None
            self.cmb_layer.blockSignals(False)
            if self._layer is not None:
                self.lbl_hint.setText(f"当前识别图层：{self._layer.name()}，点击地图上的要素查看属性；重叠处重复点击可逐个切换；鼠标悬停只看名字。")
                self._fill_display_name_combo()
            else:
                self.lbl_hint.setText("工程里没有矢量图层。")

    def closeEvent(self, event):
        """关闭面板：清掉识别高亮，地图工具切回平移工具。"""
        try:
            self.clear_identify_selection()
        except Exception:  # nosec B110
            pass
        try:
            self.iface.actionPan().trigger()
        except Exception:
            # actionPan 触发失败时直接换地图工具兜底，别悄悄留在识别工具上
            try:
                self.iface.mapCanvas().setMapTool(QgsMapToolPan(self.iface.mapCanvas()))
            except Exception:  # nosec B110
                pass
        super().closeEvent(event)

    # ------------------------------------------------------------------
    def refresh_layers(self):
        """列出工程里全部矢量图层，默认当前激活的矢量图层，没有时才用 Main_GCell。"""
        self.cmb_layer.blockSignals(True)
        self.cmb_layer.clear()
        qgs_settings = QgsSettings()
        main_id = qgs_settings.value("WangYouZhuShou/main_gcell_layer_id", "")
        default_idx = 0
        active = self.iface.activeLayer()
        active_id = active.id() if active and active.type() == Qgis.LayerType.Vector else ""
        for idx, layer in enumerate(QgsProject.instance().mapLayers().values()):
            if layer.type() != Qgis.LayerType.Vector:
                continue
            self.cmb_layer.addItem(layer.name(), layer.id())
            if layer.id() == active_id:
                default_idx = self.cmb_layer.count() - 1
            elif not active_id and layer.id() == main_id:
                default_idx = self.cmb_layer.count() - 1
        if self.cmb_layer.count() > 0:
            self.cmb_layer.setCurrentIndex(default_idx)
        self.cmb_layer.blockSignals(False)
        if self.cmb_layer.count() > 0:
            # 刷新只是跟随当前激活图层，不反向改激活图层
            self._on_layer_changed(set_active=False)
        else:
            self._layer = None
            self._layer_id = None
            self.lbl_hint.setText("工程里没有矢量图层。")

    def identify_all_layers(self):
        """是否处于“识别所有可见图层”模式。"""
        return self.chk_all.isChecked()

    def visible_layers_for_identify(self):
        """全图层模式用的图层：图层面板里可见的矢量/栅格图层，按面板从上到下排序。
        可见性要沿父链检查：父分组隐藏了，里面的图层也不算可见。"""
        root = QgsProject.instance().layerTreeRoot()
        layers = []
        try:
            nodes = root.findLayers()
        except Exception:
            nodes = []
        for node in nodes:
            layer = node.layer()
            if layer is None or not layer.isValid():
                continue
            if layer.type() not in (Qgis.LayerType.Vector, Qgis.LayerType.Raster):
                continue
            if self._node_visible_in_tree(node):
                layers.append(layer)
        # 没有可见图层时返回空（不回落到全部图层，否则“识别所有可见图层”会查到隐藏图层）
        return layers

    def _node_visible_in_tree(self, node):
        """图层树节点是否真正可见：自己和所有父分组都勾选了才算可见。"""
        n = node
        while n is not None:
            try:
                if not n.isVisible():
                    return False
            except Exception:  # nosec B110
                pass
            n = n.parent()
        return True

    def _on_all_toggled(self, checked):
        self.cmb_layer.setEnabled(not checked)
        self.tree_results.clear()
        self.table_attrs.setRowCount(0)
        if checked:
            self.lbl_hint.setText("当前识别所有可见图层：点击地图，一点查全部可见图层，分组显示；鼠标悬停只看名字。")
        else:
            # 取消勾选后重新跟到当前激活图层，别停在勾选前那个旧图层上；
            # 这里不反向改激活图层，等 sync_to_active_layer 去跟
            self._on_layer_changed(set_active=False)
            self.sync_to_active_layer()

    def _expand_all_groups(self):
        self.tree_results.expandAll()

    def _collapse_all_groups(self):
        self.tree_results.collapseAll()

    def sync_to_active_layer(self, *args):
        """QGIS 图层面板里切换激活图层时，识别图层跟着切换（只跟矢量图层；全图层模式下不跟）。"""
        if self.identify_all_layers():
            return
        layer = self.iface.activeLayer()
        if not layer or layer.type() != Qgis.LayerType.Vector:
            return
        idx = self.cmb_layer.findData(layer.id())
        if idx == -1:
            # 新图层还没进下拉框（对话框打开后才新建的图层）：重建列表，默认跟到当前激活图层
            self.refresh_layers()
            return
        if idx != self.cmb_layer.currentIndex():
            self.cmb_layer.setCurrentIndex(idx)
        else:
            self._layer = layer
            self._layer_id = layer.id()

    def _on_layer_changed(self, index=None, set_active=True):
        layer_id = self.cmb_layer.currentData()
        self._layer = QgsProject.instance().mapLayer(layer_id) if layer_id else None
        self._layer_id = layer_id
        self.tree_results.clear()
        self.table_attrs.setRowCount(0)
        if self._layer:
            if set_active:
                # 下拉框里选了图层，图层面板也跟着切过去，不用再去左侧手动点；
                # 已是激活图层时不重复设置。刷新列表和取消“全部可见图层”时
                # 传 set_active=False，走跟随逻辑，不反向改激活图层。
                try:
                    active = self.iface.activeLayer()
                    if active is None or active.id() != self._layer.id():
                        self.iface.setActiveLayer(self._layer)
                except Exception:  # nosec B110
                    pass
            self.lbl_hint.setText(f"当前识别图层：{self._layer.name()}，点击地图上的要素查看属性；重叠处重复点击可逐个切换；鼠标悬停只看名字。")
        self._fill_display_name_combo()

    def _fill_display_name_combo(self):
        """按当前图层的字段重填“显示名称”下拉框；之前选的字段还在就保留，否则回默认。"""
        previous = getattr(self, "_display_field", "")
        layer = self.current_layer()
        self.cmb_display_name.blockSignals(True)
        self.cmb_display_name.clear()
        self.cmb_display_name.addItem("默认")
        if layer is not None:
            for f in layer.fields():
                self.cmb_display_name.addItem(f.name())
        if previous and self.cmb_display_name.findText(previous) != -1:
            self.cmb_display_name.setCurrentText(previous)
        else:
            self.cmb_display_name.setCurrentIndex(0)
            self._display_field = ""
        self.cmb_display_name.blockSignals(False)

    def _on_display_name_changed(self):
        """用户自选了显示名称字段：记下来，并把当前列表里的名字按新字段重算一遍。"""
        text = self.cmb_display_name.currentText()
        self._display_field = "" if text == "默认" else text
        self._refresh_result_names()

    def _refresh_result_names(self):
        """显示名称字段改了之后，把当前命中列表里的名字按新字段重算一遍（不重建列表，保留选中和展开状态）。"""
        for i in range(self.tree_results.topLevelItemCount()):
            group = self.tree_results.topLevelItem(i)
            for j in range(group.childCount()):
                child = group.child(j)
                fid = child.data(0, Qt.ItemDataRole.UserRole)
                layer_id = child.data(0, Qt.ItemDataRole.UserRole + 1)
                if fid is None or fid == -1 or layer_id is None:
                    continue  # 栅格像元值，不改
                key = (layer_id, fid)
                feat = self._features.get(key)
                layer = self._feature_layers.get(key)
                if feat is not None:
                    child.setText(0, self.display_name(feat, layer))

    def current_layer(self):
        """每次按 id 重新从工程里取：图层删了就返回 None，不会拿着已删除的旧对象。"""
        if not self._layer_id:
            return None
        layer = QgsProject.instance().mapLayer(self._layer_id)
        if layer is None:
            self._layer = None
        return layer

    def _highlight(self, ids, layer=None):
        """在地图上高亮要素：图层选中（黄色）+ 闪烁一次，并重绘。
        先清掉本对话框以前高亮过的所有图层上的选中（持久记在 _highlighted_layer_ids 里，
        换图层点下一个时上一个图层的高亮也不会残留），只留当前这一个。"""
        layer = layer or self._layer
        if not layer or not ids:
            return
        try:
            layer_id = layer.id()
        except RuntimeError:
            return  # 图层已被删，C++ 对象失效
        layer = QgsProject.instance().mapLayer(layer_id)
        if layer is None:
            return
        # 当前对话框图层也记进来，一起清
        cur = self.current_layer()
        if cur is not None:
            self._highlighted_layer_ids.add(cur.id())
        self._highlighted_layer_ids.add(layer_id)
        for other_id in list(self._highlighted_layer_ids):
            if other_id == layer_id:
                continue
            other = QgsProject.instance().mapLayer(other_id)
            if other is None:
                self._highlighted_layer_ids.discard(other_id)
                continue
            try:
                other.removeSelection()
            except Exception:  # nosec B110
                pass
        try:
            layer.selectByIds(list(ids))
        except Exception as e:
            QgsMessageLog.logMessage(
                f"要素识别：高亮选中要素失败（图层 {layer.name()}）：{e}",
                "网优助手", Qgis.MessageLevel.Warning)
        canvas = self.iface.mapCanvas()
        try:
            if hasattr(canvas, "flashFeatureIds"):
                canvas.flashFeatureIds(layer, list(ids))
        except Exception:  # nosec B110
            pass
        canvas.refresh()

    def clear_identify_selection(self):
        """点空/关闭时清掉识别产生的选中（本对话框高亮过的所有图层 + 当前结果集里的图层）。"""
        layer_ids = set(self._highlighted_layer_ids)
        layer_ids.update(key[0] for key in self._feature_layers.keys())
        cur = self.current_layer()
        if cur is not None:
            layer_ids.add(cur.id())
        for layer_id in layer_ids:
            layer = QgsProject.instance().mapLayer(layer_id)
            if layer is None:
                continue
            try:
                layer.removeSelection()
            except Exception:  # nosec B110
                pass
        self._highlighted_layer_ids.clear()
        self.iface.mapCanvas().refresh()

    def display_name(self, feat, layer=None):
        """要素在列表里显示的名字：先用用户自选的显示名称字段，再用图层配的显示表达式，再用小区名字段，都没有才显示“要素 id”。"""
        # 用户在“显示名称”里自选的字段优先；这个图层没有该字段时回落到默认逻辑
        field = getattr(self, "_display_field", "")
        if field:
            try:
                val = feat[field]
            except Exception:
                val = None
            if val is not None and str(val).strip() != "":
                return str(val)
        layer = layer or self._layer
        if layer is not None:
            try:
                expr_str = layer.displayExpression()
            except Exception:
                expr_str = ""
            if expr_str:
                try:
                    exp = QgsExpression(expr_str)
                    if not exp.hasParserError():
                        ctx = QgsExpressionContext()
                        ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
                        ctx.setFeature(feat)
                        val = exp.evaluate(ctx)
                        if val is not None and str(val).strip() != "":
                            return str(val)
                except Exception:  # nosec B110
                    pass
        qgs_settings = QgsSettings()
        cellname_col = qgs_settings.value("WangYouZhuShou/field_cellname", "")
        if cellname_col and cellname_col in [f.name() for f in feat.fields()]:
            val = feat[cellname_col]
            if val is not None and str(val).strip() != "":
                return str(val)
        return f"要素 {feat.id()}"

    def _attr_rows(self, feat):
        """属性表行：首行是 id，其余字段用别名（图层里配了别名就显示别名），空值跳过。"""
        rows = [("id", feat.id())]
        for f in feat.fields():
            val = feat[f.name()]
            if val is None or str(val).strip() == "":
                continue
            label = f.alias() or f.name()
            rows.append((label, val))
        return rows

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

    def show_results(self, entries, select_index=0):
        """把一次点击命中的结果列出来，选中第 select_index 个并高亮它。
        entries 是 [(图层, 要素, 栅格像元值)]，要素为 None 时是栅格像元值；
        结果按图层分组，重叠时 select_index 由地图工具循环递进。"""
        self._features = {}
        self._feature_layers = {}
        self._raster_values = {}
        self.tree_results.clear()
        self.table_attrs.setRowCount(0)
        if not entries:
            self.lbl_hint.setText("该位置没有要素。")
            return
        groups = []
        by_id = {}
        for layer, feat, raster_values in entries:
            if layer.id() not in by_id:
                by_id[layer.id()] = len(groups)
                groups.append((layer, []))
            groups[by_id[layer.id()]][1].append((feat, raster_values))
        flat_items = []
        total_feats = 0
        for layer, items in groups:
            group_item = QTreeWidgetItem(self.tree_results)
            group_item.setText(0, f"{layer.name()}（{len(items)} 个）")
            group_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            group_item.setExpanded(True)
            for feat, raster_values in items:
                if feat is not None:
                    total_feats += 1
                    key = (layer.id(), feat.id())
                    self._features[key] = feat
                    self._feature_layers[key] = layer
                    child = QTreeWidgetItem(group_item)
                    child.setText(0, self.display_name(feat, layer))
                    child.setData(0, Qt.ItemDataRole.UserRole, feat.id())
                    child.setData(0, Qt.ItemDataRole.UserRole + 1, layer.id())
                else:
                    self._raster_values[layer.id()] = raster_values
                    child = QTreeWidgetItem(group_item)
                    child.setText(0, "像元值")
                    child.setData(0, Qt.ItemDataRole.UserRole, -1)
                    child.setData(0, Qt.ItemDataRole.UserRole + 1, layer.id())
                flat_items.append(child)
        n = len(flat_items)
        if n > 1:
            self.lbl_hint.setText(
                f"命中 {total_feats} 个要素（共 {len(groups)} 个图层，第 {select_index + 1} 个），"
                "重叠处再点一下换下一个，或直接点列表项。"
            )
        else:
            self.lbl_hint.setText("命中 1 个结果。")
        select_index = max(0, min(select_index, n - 1))
        child = flat_items[select_index]
        # 阻塞信号再设置当前项，避免 setCurrentItem 触发一次、下面显式调用又跑一次
        self.tree_results.blockSignals(True)
        self.tree_results.setCurrentItem(child)
        self.tree_results.blockSignals(False)
        self.tree_results.scrollToItem(child)
        self._on_result_selected()

    def _show_list_menu(self, pos):
        """命中列表右键菜单：复制该项文字 / 复制该要素全部属性（栅格则是全部像元值）。"""
        item = self.tree_results.itemAt(pos)
        if item is None or item.parent() is None:
            return
        menu = QMenu(self)
        act_name = menu.addAction("复制该项")
        act_name.triggered.connect(
            lambda: QApplication.clipboard().setText(item.text(0))
        )
        fid = item.data(0, Qt.ItemDataRole.UserRole)
        layer_id = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if fid == -1:
            act_vals = menu.addAction("复制全部像元值")

            def copy_raster():
                lines = [f"{name}：{val}" for name, val in self._raster_values.get(layer_id, [])]
                QApplication.clipboard().setText("\n".join(lines))

            act_vals.triggered.connect(copy_raster)
        else:
            feat = self._features.get((layer_id, fid))
            if feat is not None:
                act_attrs = menu.addAction("复制该要素全部属性")

                def copy_feat_attrs():
                    lines = [f"{name}：{val}" for name, val in self._attr_rows(feat)]
                    QApplication.clipboard().setText("\n".join(lines))

                act_attrs.triggered.connect(copy_feat_attrs)
        menu.exec(self.tree_results.mapToGlobal(pos))

    def _selected_item_key(self):
        items = self.tree_results.selectedItems()
        if not items:
            return None
        item = items[0]
        fid = item.data(0, Qt.ItemDataRole.UserRole)
        layer_id = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if fid is None or layer_id is None:
            return None
        return layer_id, fid

    def _on_result_selected(self):
        key = self._selected_item_key()
        if key is None:
            return
        layer_id, fid = key
        if fid == -1:
            rows = self._raster_values.get(layer_id, [])
            self.table_attrs.setRowCount(len(rows))
            for row, (name, val) in enumerate(rows):
                self.table_attrs.setItem(row, 0, QTableWidgetItem(str(name)))
                self.table_attrs.setItem(row, 1, QTableWidgetItem(str(val)))
            return
        layer = self._feature_layers.get(key)
        feat = self._features.get(key)
        if feat is None or layer is None:
            return
        self._highlight([feat.id()], layer)
        if not feat.geometry().isEmpty():
            self._dock_near()
        self._render_attr_table(feat)

    def _selected_feature(self):
        key = self._selected_item_key()
        if key is None or key[1] == -1:
            return None
        return self._features.get(key)

    def _selected_layer(self):
        """选中要素所在的图层：每次按 id 从工程里重取，图层删了就返回 None，
        不拿缓存的对象（缓存对象在图层删后会抛 RuntimeError）。"""
        key = self._selected_item_key()
        if key is None:
            return self.current_layer()
        return QgsProject.instance().mapLayer(key[0])

    def edit_geometry(self):
        """编辑几何：开启图层编辑，选中该要素，激活 QGIS 自带顶点工具。"""
        feat = self._selected_feature()
        layer = self._selected_layer()
        if feat is None or not layer:
            QMessageBox.information(self, "要素识别", "请先在列表里选一个要素。")
            return
        if not layer.isEditable() and not layer.startEditing():
            QMessageBox.warning(self, "要素识别", "该图层无法进入编辑状态。")
            return
        self.iface.setActiveLayer(layer)
        self._highlight([feat.id()], layer)
        self.iface.actionVertexTool().trigger()

    def edit_attributes(self):
        """编辑属性：开启图层编辑，打开 QGIS 自带要素表单；关表单后刷新属性表。
        要素表单是非模态的：拿到它返回的对话框就接 finished 信号，关表单时刷新；
        拿不到信号时，靠面板每次 showEvent 时刷新当前选中要素兜底。"""
        feat = self._selected_feature()
        layer = self._selected_layer()
        if feat is None or not layer:
            QMessageBox.information(self, "要素识别", "请先在列表里选一个要素。")
            return
        if not layer.isEditable() and not layer.startEditing():
            QMessageBox.warning(self, "要素识别", "该图层无法进入编辑状态。")
            return
        self.iface.setActiveLayer(layer)
        form_dlg = self.iface.openFeatureForm(layer, feat)
        try:
            finished = getattr(form_dlg, "finished", None)
            if callable(finished):
                finished.connect(self._refresh_selected_feature)
        except Exception:  # nosec B110
            pass

    def zoom_to_selected(self):
        feat = self._selected_feature()
        layer = self._selected_layer()
        if feat is None or not layer:
            QMessageBox.information(self, "要素识别", "请先在列表里选一个要素。")
            return
        geom = feat.geometry()
        if geom.isEmpty():
            return
        canvas = self.iface.mapCanvas()
        rect = geom.boundingBox()
        buf = 0.01 if layer.crs().isGeographic() else 300.0
        rect = QgsRectangle(rect.xMinimum() - buf, rect.yMinimum() - buf,
                            rect.xMaximum() + buf, rect.yMaximum() + buf)
        # setExtent 要的是画布坐标系的范围：图层与工程坐标系不一致时先转过去，
        # 否则经纬度数值会被当成米用，地图跳到原点附近
        canvas_crs = canvas.mapSettings().destinationCrs()
        if layer.crs() != canvas_crs:
            try:
                rect = QgsCoordinateTransform(
                    layer.crs(), canvas_crs, QgsProject.instance()
                ).transformBoundingBox(rect)
            except Exception:
                QMessageBox.warning(self, "要素识别", "该要素超出工程坐标系的有效范围，无法定位。")
                return
        canvas.setExtent(rect)
        canvas.refresh()
        self._highlight([feat.id()], layer)
        self._dock_near()

    def _show_table_menu(self, pos):
        """属性表右键菜单：复制单元格 / 整行 / 全部属性。"""
        item = self.table_attrs.itemAt(pos)
        menu = QMenu(self)
        if self.table_attrs.selectedItems():
            act_sel = menu.addAction("复制选中内容")
            act_sel.triggered.connect(self._copy_selected_cells)
        if item is not None:
            act_cell = menu.addAction("复制单元格")
            act_cell.triggered.connect(
                lambda: QApplication.clipboard().setText(item.text())
            )
            act_row = menu.addAction("复制整行（字段：值）")

            def copy_row():
                row = item.row()
                name = self.table_attrs.item(row, 0).text()
                val = self.table_attrs.item(row, 1).text()
                QApplication.clipboard().setText(f"{name}：{val}")

            act_row.triggered.connect(copy_row)
        act_all = menu.addAction("复制全部属性")
        act_all.triggered.connect(self._copy_all_attrs)
        menu.exec(self.table_attrs.mapToGlobal(pos))

    def _copy_selected_cells(self):
        """复制拖选中的格子：同行用制表符隔开，多行换行，粘到表格里对得上列。"""
        items = self.table_attrs.selectedItems()
        if not items:
            return
        rows = {}
        for it in items:
            rows.setdefault(it.row(), {})[it.column()] = it.text()
        lines = []
        for r in sorted(rows):
            cols = rows[r]
            lines.append("\t".join(cols[c] for c in sorted(cols)))
        QApplication.clipboard().setText("\n".join(lines))
        self.lbl_hint.setText("已复制选中内容。")

    def _copy_all_attrs(self):
        lines = []
        for row in range(self.table_attrs.rowCount()):
            name_item = self.table_attrs.item(row, 0)
            val_item = self.table_attrs.item(row, 1)
            if name_item and val_item:
                lines.append(f"{name_item.text()}：{val_item.text()}")
        QApplication.clipboard().setText("\n".join(lines))
        self.lbl_hint.setText("全部属性已复制到剪贴板。")

    def copy_attrs(self):
        feat = self._selected_feature()
        if feat is None:
            QMessageBox.information(self, "要素识别", "请先在列表里选一个要素。")
            return
        lines = [f"{name}: {val}" for name, val in self._attr_rows(feat)]
        QApplication.clipboard().setText("\n".join(lines))
        self.lbl_hint.setText("属性已复制到剪贴板。")
