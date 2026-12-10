# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : fast_identify_map_tool.py
 * Description : 要素识别地图工具：按 GeoLibre 识别的做法——单图层 / 全部可见
 *               图层两种模式，只查已渲染范围内的要素（空间索引缓存），不触
 *               发 QGIS 自带识别的逐层查询与派生属性计算；栅格图层读像元值，
 *               悬停只显示要素名。
 * Author      : GUYU
 * Created     : 2026-12-07
 * License     : GNU GPL v3+
 ***************************************************************************
"""

import math

from qgis.PyQt.QtCore import Qt, QPoint
from qgis.PyQt.QtWidgets import QToolTip
from qgis.gui import QgsMapTool
from qgis.core import (
    QgsProject, QgsFeatureRequest, QgsSpatialIndex, QgsGeometry, QgsPointXY,
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsRectangle, Qgis,
    QgsMessageLog,
)

# 点击容差（像素），换算成地图单位后用于检索与线/点要素判定
TOLERANCE_PIXELS = 6
# 悬停提示：鼠标移动不到这么多像素时不再重复查询
HOVER_MIN_MOVE_PIXELS = 10


def _layer_type(layer):
    """图层类型；C++ 对象已被删时返回 None（图层被删了还会拿着旧对象的情况）。"""
    try:
        return layer.type() if layer is not None else None
    except RuntimeError:
        return None


class FastIdentifyMapTool(QgsMapTool):
    def __init__(self, canvas, iface, dialog):
        super().__init__(canvas)
        self.iface = iface
        self.dialog = dialog
        self.setCursor(Qt.CursorShape.CrossCursor)
        # 每个图层一个空间索引：{图层 id: (QgsSpatialIndex, 要素数)}
        self._indexes = {}
        # 已接上变化信号的图层 id，避免重复连接
        self._hooked_layers = set()
        # 图层被删时清掉对应的索引缓存和信号记录
        try:
            QgsProject.instance().layersRemoved.connect(self._on_layers_removed)
        except Exception as e:
            QgsMessageLog.logMessage(
                f"要素识别：图层删除信号连接失败（{e}），图层被删后空间索引缓存可能残留。",
                "网优助手", Qgis.MessageLevel.Warning)
        # 循环选择状态：同一点重复点击时，在重叠要素之间逐个切换
        self._last_click_pt = None
        self._last_hit_keys = []
        self._cycle_index = 0
        self._last_hover_px = None

    def deactivate(self):
        QToolTip.hideText()
        super().deactivate()

    def cleanup(self):
        """主插件丢弃旧工具时调：断开工程信号、清掉索引缓存，避免旧实例残留。
        注意：wangyouzhushou.py 的 run_fast_identify 每次点击都新建工具对象，
        丢弃旧对象前应调这个方法（主插件侧的接线问题，不在本文件改动范围）。"""
        try:
            QgsProject.instance().layersRemoved.disconnect(self._on_layers_removed)
        except Exception:  # nosec B110
            pass
        self._indexes.clear()
        self._hooked_layers.clear()

    def _on_layers_removed(self, layer_ids):
        """图层被删时清掉对应的索引缓存和信号记录。"""
        for lid in layer_ids:
            self._indexes.pop(lid, None)
            self._hooked_layers.discard(lid)

    def _hook_layer_signals(self, layer):
        """图层几何/要素变化时让空间索引失效，避免编辑几何后识别还用旧位置。
        只接一次；图层删了 Qt 会自动断开连接。"""
        lid = layer.id()
        if lid in self._hooked_layers:
            return
        self._hooked_layers.add(lid)
        for sig_name in ("geometryChanged", "featureAdded", "featureDeleted", "editingStopped"):
            try:
                getattr(layer, sig_name).connect(self._invalidate_index_for_sender)
            except Exception as e:
                try:
                    layer_name = layer.name()
                except Exception:
                    layer_name = "?"
                QgsMessageLog.logMessage(
                    f"要素识别：图层“{layer_name}”的 {sig_name} 信号连接失败（{e}），"
                    "编辑几何后空间索引可能过期、识别查不到新位置。",
                    "网优助手", Qgis.MessageLevel.Warning)

    def _invalidate_index_for_sender(self, *args):
        """上面四个信号共用的槽：发信号的图层索引失效，下次识别重建。"""
        sender = self.sender()
        if sender is None:
            return
        try:
            self._indexes.pop(sender.id(), None)
        except Exception:  # nosec B110
            pass

    def _get_index(self, layer):
        """空间索引每个图层只建一次；要素数变了才重建。"""
        count = layer.featureCount()
        cached = self._indexes.get(layer.id())
        if cached is None or cached[1] != count:
            cached = (QgsSpatialIndex(layer.getFeatures()), count)
            self._indexes[layer.id()] = cached
            self._hook_layer_signals(layer)
        return cached[0]

    def _query_vector_layer(self, layer, pt_layer, tolerance):
        """先用空间索引筛候选，再逐个做精确几何判定，返回按 id 排好序的要素。"""
        search_rect = QgsRectangle(
            pt_layer.x() - tolerance, pt_layer.y() - tolerance,
            pt_layer.x() + tolerance, pt_layer.y() + tolerance,
        )
        candidate_ids = self._get_index(layer).intersects(search_rect)
        if not candidate_ids:
            return []
        hits = []
        pt_geom = QgsGeometry.fromPointXY(pt_layer)
        request = QgsFeatureRequest().setFilterFids(candidate_ids)
        for feat in layer.getFeatures(request):
            geom = feat.geometry()
            if geom.isEmpty():
                continue
            if geom.contains(pt_geom) or geom.distance(pt_geom) <= tolerance:
                hits.append(feat)
        return sorted(hits, key=lambda f: f.id())

    def _query_raster_layer(self, layer, pt_layer):
        """读像元值：服务图层（WMS 等）用 provider.identify 走 GetFeatureInfo，
        本地栅格用逐波段采样。返回 [(标签, 值)]，读不到返回 []。"""
        try:
            provider = layer.dataProvider()
        except Exception:
            return []
        if provider is None:
            return []
        values = []
        try:
            result = provider.identify(pt_layer, Qgis.RasterIdentifyFormat.Value)
            res = result.results() if result is not None else {}
            for key in sorted(res.keys(), key=lambda k: str(k)):
                val = res[key]
                if val is None or str(val).strip() == "":
                    continue
                values.append((f"波段 {key}", val))
        except Exception:
            values = []
        if not values:
            try:
                for band in range(1, provider.bandCount() + 1):
                    val, ok = provider.sample(pt_layer, band)
                    if ok and val is not None:
                        values.append((f"波段 {band}", val))
            except Exception as e:
                try:
                    layer_name = layer.name()
                except Exception:
                    layer_name = "?"
                QgsMessageLog.logMessage(
                    f"要素识别：栅格图层“{layer_name}”逐波段采样失败（{e}），像元值为空。",
                    "网优助手", Qgis.MessageLevel.Warning)
        return values

    def _transform_point(self, layer, pt_map):
        """画布坐标系 → 图层坐标系；点在投影带外、转换失败时返回 None（调用处跳过该图层）。"""
        canvas = self.iface.mapCanvas()
        layer_crs = layer.crs()
        canvas_crs = canvas.mapSettings().destinationCrs()
        if layer_crs == canvas_crs:
            return pt_map
        try:
            transform = QgsCoordinateTransform(canvas_crs, layer_crs, QgsProject.instance())
            return transform.transform(pt_map)
        except Exception:
            return None

    def _tolerance_in_layer(self, layer, pt_map, pt_layer, tolerance):
        """把画布单位的容差换算成图层单位：取画布上相距 tolerance 的两点，
        转到图层坐标系后量距离。图层与画布同坐标系时直接用原值。
        pt_layer 是调用处已经转好的点（复用一次转换结果，不再重复转 p1）。"""
        canvas_crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        if layer.crs() == canvas_crs:
            return tolerance
        try:
            p2 = self._transform_point(
                layer, QgsPointXY(pt_map.x() + tolerance, pt_map.y()))
            if pt_layer is None or p2 is None:
                return tolerance
            dist = math.hypot(p2.x() - pt_layer.x(), p2.y() - pt_layer.y())
            return dist if dist > 0 else tolerance
        except Exception:
            return tolerance

    def _collect_hits(self, layers, pt_map, tolerance):
        """按图层顺序查一遍，返回 [(图层, 要素, 栅格像元值)]，要素为 None 时是栅格。
        坐标转换失败的图层跳过（点在投影带外时不报错）。"""
        entries = []
        for layer in layers:
            layer_type = _layer_type(layer)
            if layer_type == Qgis.LayerType.Vector:
                pt_layer = self._transform_point(layer, pt_map)
                if pt_layer is None:
                    continue
                tol_layer = self._tolerance_in_layer(layer, pt_map, pt_layer, tolerance)
                for feat in self._query_vector_layer(layer, pt_layer, tol_layer):
                    entries.append((layer, feat, None))
            elif layer_type == Qgis.LayerType.Raster:
                pt_layer = self._transform_point(layer, pt_map)
                if pt_layer is None:
                    continue
                values = self._query_raster_layer(layer, pt_layer)
                if values:
                    entries.append((layer, None, values))
        return entries

    def canvasReleaseEvent(self, event):
        dialog = self.dialog
        canvas = self.iface.mapCanvas()
        pt_map = event.mapPoint()
        tolerance = canvas.mapUnitsPerPixel() * TOLERANCE_PIXELS
        if dialog.identify_all_layers():
            layers = dialog.visible_layers_for_identify()
            if not layers:
                self.iface.messageBar().pushMessage(
                    "要素识别", "工程里没有可见的矢量或栅格图层。",
                    level=Qgis.MessageLevel.Warning, duration=4,
                )
                return
        else:
            # 点图时以当前激活图层为准，先同步一次再取图层
            dialog.sync_to_active_layer()
            layer = dialog.current_layer()
            if not layer:
                self.iface.messageBar().pushMessage(
                    "要素识别", "请先在要素识别面板里选一个图层。",
                    level=Qgis.MessageLevel.Warning, duration=4,
                )
                return
            layers = [layer]

        entries = self._collect_hits(layers, pt_map, tolerance)
        if entries:
            keys = [(layer.id(), feat.id() if feat is not None else -1)
                    for layer, feat, _ in entries]
            # 同一点重复点击且命中集合不变 → 换下一个重叠要素
            if (self._last_click_pt is not None
                    and keys == self._last_hit_keys
                    and math.hypot(pt_map.x() - self._last_click_pt.x(),
                                   pt_map.y() - self._last_click_pt.y()) <= tolerance * 2):
                self._cycle_index = (self._cycle_index + 1) % len(entries)
            else:
                self._cycle_index = 0
            self._last_click_pt = pt_map
            self._last_hit_keys = keys

            dialog.show()
            dialog.raise_()
            dialog.show_results(entries, select_index=self._cycle_index)
        else:
            # 点空了：先清选中、再清结果列表（顺序不能反，否则清选中时结果集已空，清不到其他图层），
            # 最后把面板显示出来，让“该位置没有要素”的提示看得到（以前这里直接 hide，提示设完就被藏起来了）
            self._last_click_pt = None
            self._last_hit_keys = []
            self._cycle_index = 0
            dialog.clear_identify_selection()
            dialog.show_results([])
            dialog.show()
            dialog.raise_()

    def canvasMoveEvent(self, event):
        """悬停小提示：只显示要素名字（GeoLibre 悬停只看一两个关键字段的做法）。"""
        try:
            px = event.pixelPoint()
        except Exception:
            return
        if (self._last_hover_px is not None
                and abs(px.x() - self._last_hover_px.x()) < HOVER_MIN_MOVE_PIXELS
                and abs(px.y() - self._last_hover_px.y()) < HOVER_MIN_MOVE_PIXELS):
            return
        self._last_hover_px = px
        canvas = self.iface.mapCanvas()
        tolerance = canvas.mapUnitsPerPixel() * TOLERANCE_PIXELS
        if self.dialog.identify_all_layers():
            layers = [layer for layer in self.dialog.visible_layers_for_identify()
                      if _layer_type(layer) == Qgis.LayerType.Vector]
        else:
            layer = self.dialog.current_layer()
            layers = [layer] if _layer_type(layer) == Qgis.LayerType.Vector else []
        name = None
        pt_map = event.mapPoint()
        for layer in layers:
            try:
                pt_layer = self._transform_point(layer, pt_map)
                if pt_layer is None:
                    continue
                tol_layer = self._tolerance_in_layer(layer, pt_map, pt_layer, tolerance)
                hits = self._query_vector_layer(layer, pt_layer, tol_layer)
            except Exception:  # nosec B112
                continue
            if hits:
                name = self.dialog.display_name(hits[0], layer)
                break
        if name:
            QToolTip.showText(canvas.mapToGlobal(QPoint(int(px.x()), int(px.y()))), name, canvas)
        else:
            QToolTip.hideText()
