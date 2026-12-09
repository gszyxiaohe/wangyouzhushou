# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : shape_draw_map_tool.py
 * Description : 形状画图工具：按 GeoLibre Geoman 的做法自己画形状，不调 QGIS
 *               的形状按钮。GeoLibre 那边是 Geoman 自己接鼠标事件、自己画预
 *               览、自己把成图提交到图层里，从来不把画图的事交给别的工具；
 *               之前两次调 QGIS 形状接口（v39 的 iface action、v41 的形状工
 *               具栏按钮）都画不了，就是因为总在借别人的工具。这里也一样：
 *               点一下定起点，移动鼠标看实时预览（橡皮筋），再点一下成图、
 *               落到图层里；画完继续留在画形状状态，可以接着画下一个。右键
 *               或 Esc 取消正在画的这个。点位按工程吸附设置自动吸附，并显示
 *               QGIS 自带的吸附标记（就是 GeoLibre 那个顶点周围的圈）。
 * Author      : GUYU
 * Created     : 2026-12-07
 * License     : GNU GPL v3+
 ***************************************************************************
"""

import math

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.gui import QgsMapTool, QgsRubberBand, QgsSnapIndicator
from qgis.core import (
    Qgis, QgsCoordinateTransform, QgsFeature, QgsGeometry, QgsPointLocator,
    QgsPointXY, QgsProject,
)

# 圆形 / 椭圆用多少条边近似
SEGMENTS = 64

# 形状 id -> 中文名
SHAPE_NAMES = {
    "rectangle": "矩形",
    "circle": "圆形",
    "regular_polygon": "正多边形",
    "ellipse": "椭圆",
}


def _meters_per_degree(lat_deg):
    """纬度 lat 处 1°经度 / 1°纬度对应的地面米数（WGS84 近似，误差 <0.1%)。
    拉萨（29.65°）约 1°经度 96800 米、1°纬度 110900 米。"""
    lat = math.radians(lat_deg)
    m_lat = 111132.92 - 559.82 * math.cos(2 * lat) + 1.175 * math.cos(4 * lat)
    m_lon = 111412.84 * math.cos(lat) - 93.5 * math.cos(3 * lat)
    return m_lon, m_lat


def build_shape_geometry(shape, p1, p2, sides=6, crs=None):
    """按两个点（图层坐标系）算出形状的面几何；点重合 / 半径为零时返回 None。
    矩形：两点是对角；圆形：第一点是圆心，第二点在圆上；正多边形：第一点是
    中心，第二点是一个角；椭圆：第一点是中心，第二点定长短半轴。
    crs 是图层坐标系：地理坐标系（度）下先按地面米数算半径 / 方向，再按
    cos(纬度) 修正经度方向换回度数，否则圆在地面上会被压扁（拉萨约 13%)；
    投影系（米）下直接按坐标算。"""
    if p1 is None or p2 is None:
        return None
    x1, y1 = p1.x(), p1.y()
    x2, y2 = p2.x(), p2.y()
    geographic = False
    m_lon = m_lat = 1.0
    if crs is not None:
        try:
            geographic = bool(crs.isGeographic())
        except Exception:
            geographic = False
    if geographic:
        m_lon, m_lat = _meters_per_degree(y1)
        if m_lon <= 0:
            m_lon = 1.0
    if shape == "rectangle":
        if x1 == x2 or y1 == y2:
            return None
        ring = [QgsPointXY(x1, y1), QgsPointXY(x2, y1), QgsPointXY(x2, y2),
                QgsPointXY(x1, y2), QgsPointXY(x1, y1)]
        return QgsGeometry.fromPolygonXY([ring])
    if shape == "circle":
        if geographic:
            # 地面半径（米）：拖的距离按地面算；再换回度数，东西向除以 1°经度的米数
            radius_m = math.hypot((x2 - x1) * m_lon, (y2 - y1) * m_lat)
            if radius_m <= 0:
                return None
            rx = radius_m / m_lon
            ry = radius_m / m_lat
        else:
            rx = ry = math.hypot(x2 - x1, y2 - y1)
            if rx <= 0:
                return None
        ring = [QgsPointXY(x1 + rx * math.cos(2.0 * math.pi * i / SEGMENTS),
                           y1 + ry * math.sin(2.0 * math.pi * i / SEGMENTS))
                for i in range(SEGMENTS)]
        ring.append(ring[0])
        return QgsGeometry.fromPolygonXY([ring])
    if shape == "regular_polygon":
        if geographic:
            # 地面半径和地面方向角：边长在地面上才相等
            dx_m = (x2 - x1) * m_lon
            dy_m = (y2 - y1) * m_lat
            radius_m = math.hypot(dx_m, dy_m)
            if radius_m <= 0 or sides < 3:
                return None
            base = math.atan2(dy_m, dx_m)
            rx = radius_m / m_lon
            ry = radius_m / m_lat
        else:
            rx = ry = math.hypot(x2 - x1, y2 - y1)
            if rx <= 0 or sides < 3:
                return None
            base = math.atan2(y2 - y1, x2 - x1)
        ring = [QgsPointXY(x1 + rx * math.cos(base + 2.0 * math.pi * i / sides),
                           y1 + ry * math.sin(base + 2.0 * math.pi * i / sides))
                for i in range(sides)]
        ring.append(ring[0])
        return QgsGeometry.fromPolygonXY([ring])
    if shape == "ellipse":
        if geographic:
            # 经度方向按 cos(纬度) 修正：地面上椭圆的长短轴比例与屏幕上看到的一致
            rx = abs(x2 - x1) * m_lat / m_lon
            ry = abs(y2 - y1)
        else:
            rx = abs(x2 - x1)
            ry = abs(y2 - y1)
        if rx <= 0 or ry <= 0:
            return None
        ring = [QgsPointXY(x1 + rx * math.cos(2.0 * math.pi * i / SEGMENTS),
                           y1 + ry * math.sin(2.0 * math.pi * i / SEGMENTS))
                for i in range(SEGMENTS)]
        ring.append(ring[0])
        return QgsGeometry.fromPolygonXY([ring])
    return None


class ShapeDrawMapTool(QgsMapTool):
    """形状画图工具：自己接鼠标事件、自己画预览、自己提交要素。"""

    def __init__(self, canvas, iface):
        super().__init__(canvas)
        self.iface = iface
        self._layer_id = None  # 只存图层 id，每次用时从工程重取（v40 的教训）
        self._layer_gone_warned = False  # 图层被删的提示只发一次
        self.shape = "rectangle"
        self.sides = 6
        self._first = None  # 起点（图层坐标系）
        self._transform_warned = False  # 坐标转换失败只提示一次
        self._rubber = QgsRubberBand(canvas, Qgis.GeometryType.Polygon)
        self._rubber.setColor(QColor(16, 85, 160))
        self._rubber.setFillColor(QColor(16, 85, 160, 60))
        self._rubber.setWidth(2)
        self._snap_indicator = QgsSnapIndicator(canvas)
        self.setCursor(Qt.CursorShape.CrossCursor)

    @property
    def layer(self):
        """目标图层：按 id 每次从工程重取；图层被删了返回 None，不会拿到
        已销毁的 C++ 包装（直接存图层对象的话，删图层后一调 .crs() 就抛
        RuntimeError，鼠标每动一下报一次）。"""
        if self._layer_id is None:
            return None
        try:
            return QgsProject.instance().mapLayer(self._layer_id)
        except Exception:
            return None

    @layer.setter
    def layer(self, value):
        try:
            self._layer_id = value.id() if value is not None else None
        except Exception:
            self._layer_id = None
        self._layer_gone_warned = False

    def _handle_layer_gone(self):
        """目标图层已被删除：清状态、切回平移工具、提示一次。"""
        if self._layer_id is None or self._layer_gone_warned:
            return
        self._layer_gone_warned = True
        self.reset()
        try:
            self.iface.actionPan().trigger()
        except Exception:  # nosec B110
            pass
        try:
            self.iface.messageBar().pushMessage(
                "绘制", "绘制目标图层已被删除，已切回平移工具。",
                level=Qgis.MessageLevel.Warning, duration=6,
            )
        except Exception:  # nosec B110
            pass

    def set_target(self, layer, shape, sides=6):
        """换到要画的图层和形状（每次点“开始绘制”时调一次）。"""
        self.layer = layer
        self.shape = shape
        self.sides = sides
        self.reset()

    def reset(self):
        self._first = None
        self._transform_warned = False
        self._rubber.reset(Qgis.GeometryType.Polygon)
        self._snap_indicator.setMatch(QgsPointLocator.Match())

    def activate(self):
        super().activate()
        self.reset()

    def deactivate(self):
        self.reset()
        super().deactivate()

    def _snapped_layer_point(self, event):
        """取鼠标点的吸附后位置（地图坐标），再换算到图层坐标系。
        用 event 自带的 snapPoint（QGIS 4 推荐做法）：吸附和坐标都由画布当前状态算出，
        不再自己调 snapToMap，避免坐标系切换后吸附缓存过期给错点；吸附标记用 mapPointMatch。
        换算失败时先退回未吸附的原始点再试一次（吸附点坏了原始点往往还是好的），
        还失败才返回 None，调用处跳过这次操作。"""
        try:
            map_point = event.snapPoint()
            match = event.mapPointMatch()
        except Exception:
            map_point = None
            match = None
        if map_point is None:
            try:
                map_point = event.mapPoint()
            except Exception:
                return None
        self._snap_indicator.setMatch(match if match is not None else QgsPointLocator.Match())
        layer = self.layer
        if layer is None:
            return map_point
        try:
            layer_crs = layer.crs()
        except Exception:
            return None
        canvas_crs = self.canvas().mapSettings().destinationCrs()
        if layer_crs == canvas_crs:
            return map_point
        try:
            transform = QgsCoordinateTransform(canvas_crs, layer_crs, QgsProject.instance())
            return transform.transform(map_point)
        except Exception:  # nosec B110
            pass
        # 吸附点换算失败：退回未吸附的原始点再试一次
        try:
            raw_point = event.originalMapPoint()
        except Exception:
            raw_point = None
        if raw_point is not None and (raw_point.x() != map_point.x() or raw_point.y() != map_point.y()):
            try:
                return transform.transform(raw_point)
            except Exception:  # nosec B110
                pass
        # 点超出了工程坐标系的有效范围，转换会抛 QgsCsException；
        # 第一次失败时在消息栏提示一次原因和改法，之后静默跳过，不再刷屏
        if not getattr(self, "_transform_warned", False):
            self._transform_warned = True
            try:
                self.iface.messageBar().pushMessage(
                    "绘制",
                    f"坐标转换失败：鼠标位置超出了工程坐标系（{canvas_crs.authid()}）的有效范围，"
                    "无法换算到图层坐标系，预览和点击已跳过。可能是画布范围异常，"
                    "请缩放回数据范围（图层右键“缩放到图层”）再试；如果反复出现，请把当时的工程坐标系告诉我。",
                    level=Qgis.MessageLevel.Warning, duration=10,
                )
            except Exception:  # nosec B110
                pass
        return None

    def canvasPressEvent(self, event):
        layer = self.layer
        if layer is None:
            if self._layer_id is not None:
                self._handle_layer_gone()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.reset()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = self._snapped_layer_point(event)
        if point is None:
            return  # 坐标转换失败（点在投影带外），跳过这次点击
        if self._first is None:
            self._first = point
            return
        try:
            layer_crs = layer.crs()
        except Exception:
            layer_crs = None
        geom = build_shape_geometry(self.shape, self._first, point, self.sides, layer_crs)
        self.reset()
        if geom is None or geom.isEmpty() or geom.area() <= 0:
            return
        self._commit(geom)

    def canvasMoveEvent(self, event):
        layer = self.layer
        if layer is None:
            if self._layer_id is not None:
                self._handle_layer_gone()
            return
        point = self._snapped_layer_point(event)
        if point is None:
            return  # 坐标转换失败（点在投影带外），不更新预览
        if self._first is None:
            return
        try:
            layer_crs = layer.crs()
        except Exception:
            layer_crs = None
        geom = build_shape_geometry(self.shape, self._first, point, self.sides, layer_crs)
        if geom is None or geom.isEmpty():
            self._rubber.reset(Qgis.GeometryType.Polygon)
            return
        self._rubber.setToGeometry(geom, layer)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.reset()
            return
        super().keyPressEvent(event)

    def _commit(self, geom):
        layer = self.layer
        if layer is None:
            return
        try:
            editable = layer.isEditable()
        except Exception:
            return
        if not editable:
            try:
                self.iface.messageBar().pushMessage(
                    "绘制", "图层不在编辑状态，要素未加上。",
                    level=Qgis.MessageLevel.Warning, duration=5,
                )
            except Exception:  # nosec B110
                pass
            return
        feat = QgsFeature(layer.fields())
        feat.setGeometry(geom)
        begun = False
        try:
            layer.beginEditCommand("绘制" + SHAPE_NAMES.get(self.shape, "形状"))
            begun = True
            if layer.addFeature(feat):
                layer.endEditCommand()
                begun = False
                self.iface.mapCanvas().refresh()
            else:
                layer.destroyEditCommand()
                begun = False
                try:
                    self.iface.messageBar().pushMessage(
                        "绘制", "要素未加上：图层拒绝了这个要素（可能是字段约束或几何类型不匹配）。",
                        level=Qgis.MessageLevel.Warning, duration=6,
                    )
                except Exception:  # nosec B110
                    pass
        except Exception:
            if begun:
                try:
                    layer.destroyEditCommand()
                except Exception:  # nosec B110
                    pass
            try:
                self.iface.messageBar().pushMessage(
                    "绘制", "要素未加上：提交时出错。",
                    level=Qgis.MessageLevel.Warning, duration=6,
                )
            except Exception:  # nosec B110
                pass


class LineDrawMapTool(ShapeDrawMapTool):
    """画线工具（自带自吸附）：自己接鼠标事件、自己画预览、自己提交要素。

    跟 QGIS 自带的添加要素工具的区别：画线时终点靠近起点会自动吸到起点上
    （自吸附），点一下起点就闭合收尾，适合用线画闭合区域；QGIS 自带的线
    工具没有这个行为，起点不在图层里，吸附引擎看不见它。
    点一下加一个顶点，右键结束一条线并提交到图层，Esc 取消正在画的这条；
    画完继续留在画线状态，可以接着画下一条。吸附（已有要素）和坐标换算
    复用父类的 _snapped_layer_point。"""

    def __init__(self, canvas, iface):
        super().__init__(canvas, iface)
        # 父类建的是面橡皮筋，线工具要换成线橡皮筋
        self._rubber = QgsRubberBand(canvas, Qgis.GeometryType.Line)
        self._rubber.setColor(QColor(16, 85, 160))
        self._rubber.setWidth(2)
        self._points = []  # 已画的顶点（图层坐标系）

    def set_target(self, layer):
        """换到要画的图层（每次点“线”按钮时调一次）。"""
        self.layer = layer
        self.reset()

    def reset(self):
        self._points = []
        self._transform_warned = False
        try:
            self._rubber.reset(Qgis.GeometryType.Line)
        except Exception:  # nosec B110
            pass
        try:
            self._snap_indicator.setMatch(QgsPointLocator.Match())
        except Exception:  # nosec B110
            pass

    def _tolerance_map_units(self):
        """自吸附用的容差（地图单位）：取工程吸附设置的容差；像素单位时按
        当前缩放换算成地图单位。取不到时回落 18 像素。"""
        tol = 18.0
        try:
            config = QgsProject.instance().snappingConfig()
            tol = float(config.tolerance())
            units = config.units()
        except Exception:
            units = Qgis.MapToolUnit.Pixels
        if units == Qgis.MapToolUnit.Pixels:
            try:
                return tol * self.canvas().mapUnitsPerPixel()
            except Exception:
                return tol
        return tol

    def _self_snap(self, point):
        """自吸附：如果 point 在容差内靠近已画线的起点，返回起点和 True；
        否则返回原点和 False。"""
        if point is None or not self._points:
            return point, False
        first = self._points[0]
        try:
            dist = math.hypot(point.x() - first.x(), point.y() - first.y())
        except Exception:
            return point, False
        if dist <= self._tolerance_map_units():
            return first, True
        return point, False

    def _preview(self, current):
        """橡皮筋预览：已画顶点 + 当前鼠标点（已自吸附过）。"""
        pts = list(self._points)
        if current is not None:
            pts.append(current)
        if len(pts) < 2:
            try:
                self._rubber.reset(Qgis.GeometryType.Line)
            except Exception:  # nosec B110
                pass
            return
        try:
            geom = QgsGeometry.fromPolylineXY(pts)
        except Exception:
            return
        if geom is None or geom.isEmpty():
            return
        try:
            self._rubber.setToGeometry(geom, self.layer)
        except Exception:  # nosec B110
            pass

    def canvasPressEvent(self, event):
        layer = self.layer
        if layer is None:
            if self._layer_id is not None:
                self._handle_layer_gone()
            return
        if event.button() == Qt.MouseButton.RightButton:
            # 右键结束一条线：至少 2 个顶点才提交，否则只是取消
            if len(self._points) >= 2:
                self._commit_line(list(self._points))
            self.reset()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = self._snapped_layer_point(event)
        if point is None:
            return  # 坐标转换失败，跳过这次点击
        point, self_snapped = self._self_snap(point)
        if self_snapped:
            # 点到了起点上：至少已有 2 个顶点才闭合收尾；只有 1 个顶点时
            # 点起点是重复点，忽略这次点击
            if len(self._points) >= 2:
                pts = list(self._points)
                pts.append(self._points[0])
                self._commit_line(pts)
                self.reset()
            return
        self._points.append(point)
        self._preview(None)

    def canvasMoveEvent(self, event):
        layer = self.layer
        if layer is None:
            if self._layer_id is not None:
                self._handle_layer_gone()
            return
        if not self._points:
            return
        point = self._snapped_layer_point(event)
        if point is None:
            return  # 坐标转换失败，不更新预览
        point, _self_snapped = self._self_snap(point)
        self._preview(point)

    def _commit_line(self, points):
        """把一串顶点提交成一条线要素（跟父类 _commit 同款流程，命令名用
        “绘制线”）。不打开属性表单，跟形状工具一致；绘制图层没有字段，
        已有图层用字段默认值。"""
        layer = self.layer
        if layer is None or len(points) < 2:
            return
        try:
            editable = layer.isEditable()
        except Exception:
            return
        if not editable:
            try:
                self.iface.messageBar().pushMessage(
                    "绘制", "图层不在编辑状态，要素未加上。",
                    level=Qgis.MessageLevel.Warning, duration=5,
                )
            except Exception:  # nosec B110
                pass
            return
        try:
            geom = QgsGeometry.fromPolylineXY(points)
        except Exception:
            return
        if geom is None or geom.isEmpty():
            return
        feat = QgsFeature(layer.fields())
        feat.setGeometry(geom)
        begun = False
        try:
            layer.beginEditCommand("绘制线")
            begun = True
            if layer.addFeature(feat):
                layer.endEditCommand()
                begun = False
                self.iface.mapCanvas().refresh()
            else:
                layer.destroyEditCommand()
                begun = False
                try:
                    self.iface.messageBar().pushMessage(
                        "绘制", "要素未加上：图层拒绝了这个要素（可能是字段约束或几何类型不匹配）。",
                        level=Qgis.MessageLevel.Warning, duration=6,
                    )
                except Exception:  # nosec B110
                    pass
        except Exception:
            if begun:
                try:
                    layer.destroyEditCommand()
                except Exception:  # nosec B110
                    pass
            try:
                self.iface.messageBar().pushMessage(
                    "绘制", "要素未加上：提交时出错。",
                    level=Qgis.MessageLevel.Warning, duration=6,
                )
            except Exception:  # nosec B110
                pass
