# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : compass_map_tool.py
 * Description : Interactive protractor tool to measure sector direction, distance, and beamwidth.
 * 
 * Author      : GUYU
 * Created     : 2026
 * License     : GNU GPL v3+
 ***************************************************************************
 */
"""

import math
from qgis.PyQt.QtCore import Qt, QRectF, QPointF, QObject, QEvent, QMetaType
from qgis.PyQt.QtGui import (
    QPen, QBrush, QColor, QFont, QPainter, QPainterPath, QKeySequence
)
from qgis.PyQt.QtWidgets import (
    QMenu, QInputDialog, QColorDialog, QDialog, QVBoxLayout,
    QTableWidget, QTableWidgetItem, QHeaderView, QDialogButtonBox, QLabel, QApplication,
    QMessageBox
)
from qgis.gui import QgsMapTool, QgsMapCanvasItem
from qgis.core import (
    QgsPointXY, QgsGeometry, QgsVectorLayer, QgsFeature, QgsField,
    QgsProject, QgsDistanceArea, QgsSingleSymbolRenderer,
    QgsFillSymbol, QgsCoordinateReferenceSystem, QgsCoordinateTransform, Qgis
)

# Radius zona ikon anchor di pusat kompas (piksel)
CENTER_ICON_RADIUS_PX = 20


class BearingItem:
    """Model data untuk menyimpan informasi setiap bearing/pie-wedge."""
    def __init__(self, label, angle, distance_m, beamwidth=45.0, color=QColor(0, 203, 214, 130)):
        self.label = label
        self.angle = angle  # Degree (0 = North, clockwise)
        self.distance_m = distance_m
        self.beamwidth = beamwidth
        self.color = color


class CustomMultipleBearingTableWidget(QTableWidget):
    """Subclass QTableWidget dengan dukungan Copy-Paste Excel dan baris dinamis otomatis."""
    def __init__(self, rows=1, cols=4, parent=None):
        super().__init__(rows, cols, parent)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste):
            self.paste_from_clipboard()
        else:
            super().keyPressEvent(event)

    def paste_from_clipboard(self):
        clipboard = QApplication.clipboard()
        text = clipboard.text()
        if not text:
            return

        lines = text.strip("\r\n").split("\n")
        if not lines:
            return

        current_row = self.currentRow()
        current_col = self.currentColumn()

        if current_row < 0:
            current_row = 0
        if current_col < 0:
            current_col = 0

        self.blockSignals(True)
        for r_idx, line in enumerate(lines):
            row = current_row + r_idx
            if row >= self.rowCount():
                self.insertRow(self.rowCount())

            cells = line.split("\t")
            for c_idx, cell_value in enumerate(cells):
                col = current_col + c_idx
                if col < self.columnCount():
                    val = cell_value.strip()
                    item = QTableWidgetItem(val)
                    self.setItem(row, col, item)

        self.blockSignals(False)

        # Pastikan tetap ada 1 baris kosong di bagian paling bawah
        if self.parent() and hasattr(self.parent(), "ensure_empty_trailing_row"):
            self.parent().ensure_empty_trailing_row()


class MultipleBearingsDialog(QDialog):
    """Dialog input batch multiple bearings dengan tabel dinamis."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("添加多个方位角")
        self.resize(550, 400)
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)

        lbl_info = QLabel("<b>输入多个方位角：</b><br><small><i>列：标签、方位角 (°)、距离 (m)、波束宽度 (°)。支持从 Excel 复制粘贴 (Ctrl+V)。</i></small>")
        layout.addWidget(lbl_info)

        self.table = CustomMultipleBearingTableWidget(1, 4, self)
        self.table.setHorizontalHeaderLabels(["标签", "方位角", "距离 (m)", "波束宽度"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setStyleSheet("QTableWidget { font-size: 11px; } QHeaderView::section { font-size: 11px; }")
        
        self.table.itemChanged.connect(self.on_table_item_changed)
        layout.addWidget(self.table)

        # Button Box
        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def on_table_item_changed(self, item):
        self.ensure_empty_trailing_row()

    def ensure_empty_trailing_row(self):
        last_row = self.table.rowCount() - 1
        if last_row < 0:
            self.table.insertRow(0)
            return

        is_filled = False
        for c in range(self.table.columnCount()):
            it = self.table.item(last_row, c)
            if it and it.text().strip():
                is_filled = True
                break

        if is_filled:
            self.table.blockSignals(True)
            self.table.insertRow(self.table.rowCount())
            self.table.blockSignals(False)

    def accept(self):
        """点“确定”时先校验每行：方位角 0-360、距离 >0、波束宽度 (0, 360]；
        有非法行就报错并指出行号，不关闭对话框，改好再确定。"""
        errors = self.validate_rows()
        if errors:
            QMessageBox.warning(
                self, "添加多个方位角",
                "以下行数据无效，请改好再确定：\n" + "\n".join(errors))
            return
        super().accept()

    def validate_rows(self):
        """校验每行数据，返回错误信息列表（空表示全部合法）。
        全空的行跳过；任一格子填了的就是数据行，必须完整合法。"""
        errors = []
        for r in range(self.table.rowCount()):
            it_lbl = self.table.item(r, 0)
            it_az = self.table.item(r, 1)
            it_dist = self.table.item(r, 2)
            it_bw = self.table.item(r, 3)
            lbl_str = it_lbl.text().strip() if it_lbl else ""
            az_str = it_az.text().strip() if it_az else ""
            dist_str = it_dist.text().strip() if it_dist else ""
            bw_str = it_bw.text().strip() if it_bw else ""
            if not (lbl_str or az_str or dist_str or bw_str):
                continue
            row_no = r + 1
            if not az_str or not dist_str:
                errors.append(f"第 {row_no} 行：方位角和距离都要填。")
                continue
            try:
                az = float(az_str)
            except ValueError:
                errors.append(f"第 {row_no} 行：方位角“{az_str}”不是数字。")
                continue
            if not (0 <= az <= 360):
                errors.append(f"第 {row_no} 行：方位角 {az} 超出 0-360。")
            try:
                dist = float(dist_str)
            except ValueError:
                errors.append(f"第 {row_no} 行：距离“{dist_str}”不是数字。")
                continue
            if dist <= 0:
                errors.append(f"第 {row_no} 行：距离 {dist} 必须大于 0。")
            if bw_str:
                try:
                    bw = float(bw_str)
                except ValueError:
                    errors.append(f"第 {row_no} 行：波束宽度“{bw_str}”不是数字。")
                    continue
                if not (0 < bw <= 360):
                    errors.append(f"第 {row_no} 行：波束宽度 {bw} 超出 (0, 360]。")
        return errors

    def get_bearings_data(self):
        results = []
        for r in range(self.table.rowCount()):
            it_lbl = self.table.item(r, 0)
            it_az = self.table.item(r, 1)
            it_dist = self.table.item(r, 2)
            it_bw = self.table.item(r, 3)

            lbl_str = it_lbl.text().strip() if it_lbl else ""
            az_str = it_az.text().strip() if it_az else ""
            dist_str = it_dist.text().strip() if it_dist else ""
            bw_str = it_bw.text().strip() if it_bw else ""

            if az_str and dist_str:
                try:
                    az = float(az_str)
                    dist = float(dist_str)
                    bw = float(bw_str) if bw_str else 45.0
                except ValueError:
                    continue
                # accept() 里已校验过范围；这里再拦一道，非法行直接跳过不收
                if not (0 <= az <= 360 and dist > 0 and 0 < bw <= 360):
                    continue
                az %= 360.0  # 360° 就是正北，与 0° 同义
                if not lbl_str:
                    lbl_str = f"S{len(results) + 1}"
                results.append((lbl_str, az, dist, bw))
        return results


class CompassCanvasItem(QgsMapCanvasItem):
    """
    Canvas Item khusus untuk menggambar kompas dan bearing overlay secara langsung.
    """
    def __init__(self, canvas, tool):
        super().__init__(canvas)
        self._canvas = canvas
        self.tool = tool

    def boundingRect(self):
        """Mengembalikan area bounding canvas agar dirender penuh."""
        return QRectF(0, 0, self._canvas.width(), self._canvas.height())

    def paint(self, painter, *args):
        """Fungsi menggambar kompas pada canvas."""
        if not self.tool or not self.tool.is_active:
            return

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        center_px = self.toCanvasCoordinates(self.tool.center_map_pt)
        cx, cy = center_px.x(), center_px.y()

        # 1. Gambar Pie-Wedge Bearings
        for idx, b in enumerate(self.tool.bearings):
            self._draw_bearing_wedge(painter, cx, cy, b, is_active=(idx == self.tool.selected_bearing_idx))

        # 2. Gambar Preview Dynamic Temporary Bearing saat "Add Bearing" atau "Atur Direction"
        if self.tool.is_adding_bearing and self.tool.temp_bearing_pt:
            self._draw_dynamic_temp_bearing(painter, cx, cy)

        # 3. Gambar Ring Dial Kompas, Rotated Ticks & Crosshair
        self._draw_compass_dial(painter, cx, cy)

        # 4. Gambar Legend Summary Box
        if self.tool.bearings:
            self._draw_legend_box(painter)

    def _draw_compass_dial(self, painter, cx, cy):
        r = self.tool.radius_px

        # Outer Ring & Inner Ring Boundary
        pen_yellow = QPen(QColor(255, 235, 59), 1.8)
        painter.setPen(pen_yellow)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), r, r)           # Lingkaran paling luar
        painter.drawEllipse(QPointF(cx, cy), r - 7, r - 7)   # Lingkaran pembatas tick & teks

        pen_spoke = QPen(QColor(255, 235, 59, 90), 0.8)
        pen_major = QPen(QColor(255, 235, 59, 255), 1.5)  # Major Ticks Pen
        pen_minor = QPen(QColor(255, 235, 59, 200), 1.0)  # Minor Ticks Pen
        font_tick = QFont("Arial", 6, QFont.Weight.Bold)

        # Loop render skala per 2 derajat (0 s/d 358)
        for deg in range(0, 360, 2):
            rad = math.radians(deg - 90)
            cos_a, sin_a = math.cos(rad), math.sin(rad)

            if deg % 10 == 0:
                # Major Ticks (di lingkaran terluar: r ke r - 6)
                p_maj_start = QPointF(cx + r * cos_a, cy + r * sin_a)
                p_maj_end = QPointF(cx + (r - 6) * cos_a, cy + (r - 6) * sin_a)
                painter.setPen(pen_major)
                painter.drawLine(p_maj_start, p_maj_end)

                # Spoke Radial halus menuju pusat
                p_spoke = QPointF(cx + (r - 7) * cos_a, cy + (r - 7) * sin_a)
                painter.setPen(pen_spoke)
                painter.drawLine(QPointF(cx, cy), p_spoke)

                # Label Derajat Ter-rotasi DENGAN BACKGROUND GELAP
                painter.save()
                p_text_center = QPointF(cx + (r - 16) * cos_a, cy + (r - 16) * sin_a)
                painter.translate(p_text_center.x(), p_text_center.y())
                painter.rotate(deg)

                rect_bg = QRectF(-10, -6, 20, 12)
                
                # Background Gelap Transparan
                painter.setBrush(QBrush(QColor(0, 0, 0, 160)))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(rect_bg, 2, 2)

                # Teks Derajat Warna Kuning/Putih
                painter.setFont(font_tick)
                painter.setPen(QPen(QColor(255, 235, 59)))
                painter.drawText(rect_bg, Qt.AlignmentFlag.AlignCenter, str(deg))
                painter.restore()
            else:
                # Minor Ticks (di lingkaran terluar: r ke r - 3)
                p_tick_start = QPointF(cx + r * cos_a, cy + r * sin_a)
                p_tick_end = QPointF(cx + (r - 3) * cos_a, cy + (r - 3) * sin_a)
                painter.setPen(pen_minor)
                painter.drawLine(p_tick_start, p_tick_end)

        # Marker Arah Utara (0 Derajat)
        p_north = QPointF(cx, cy - r)
        painter.setBrush(QBrush(QColor(220, 53, 69)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(p_north, 4, 4)

        # HOVER HIGHLIGHT EFFECT pada Ikon Anchor Pusat (+)
        if self.tool.is_center_hovered:
            painter.setBrush(QBrush(QColor(255, 152, 0, 100)))
            painter.setPen(QPen(QColor(255, 193, 7), 2))
            painter.drawEllipse(QPointF(cx, cy), CENTER_ICON_RADIUS_PX, CENTER_ICON_RADIUS_PX)

        # Center Anchor Icon / Haversine Center
        painter.setBrush(QBrush(QColor(255, 255, 255, 80)))
        painter.setPen(QPen(QColor(255, 235, 59), 2))
        painter.drawEllipse(QPointF(cx, cy), 12, 12)
        painter.drawLine(QPointF(cx - 16, cy), QPointF(cx + 16, cy))
        painter.drawLine(QPointF(cx, cy - 16), QPointF(cx, cy + 16))

    def _draw_bearing_wedge(self, painter, cx, cy, b_item, is_active=False):
        target_map_pt = self.tool.get_point_at_distance_bearing(self.tool.center_map_pt, b_item.distance_m, b_item.angle)
        if target_map_pt is None:
            return  # 目标点转回画布坐标系失败（坐标超出有效范围），跳过这条扇形
        target_px = self.toCanvasCoordinates(target_map_pt)
        tx, ty = target_px.x(), target_px.y()

        dist_px = math.hypot(tx - cx, ty - cy)

        start_angle_qt = (90 - (b_item.angle + b_item.beamwidth / 2.0))
        span_angle_qt = b_item.beamwidth

        wedge_rect = QRectF(cx - dist_px, cy - dist_px, dist_px * 2, dist_px * 2)
        path = QPainterPath()
        path.moveTo(cx, cy)
        path.arcTo(wedge_rect, start_angle_qt, span_angle_qt)
        path.closeSubpath()

        clr = QColor(b_item.color)
        if is_active:
            clr.setAlpha(200)

        painter.setBrush(QBrush(clr))
        painter.setPen(QPen(QColor(0, 255, 255), 2 if is_active else 1))
        painter.drawPath(path)

        painter.setPen(QPen(QColor(0, 255, 255), 2))
        painter.drawLine(QPointF(cx, cy), QPointF(tx, ty))

        rad = math.radians(b_item.angle - 90)
        a_size = 10
        p_a1 = QPointF(tx - a_size * math.cos(rad - 0.4), ty - a_size * math.sin(rad - 0.4))
        p_a2 = QPointF(tx - a_size * math.cos(rad + 0.4), ty - a_size * math.sin(rad + 0.4))
        painter.drawLine(QPointF(tx, ty), p_a1)
        painter.drawLine(QPointF(tx, ty), p_a2)

        dist_str = f"{b_item.distance_m / 1000.0:.2f}km" if b_item.distance_m >= 1000 else f"{int(b_item.distance_m)}m"
        lbl_full = f"{b_item.label} ({dist_str})"

        painter.setFont(QFont("Arial", 8, QFont.Weight.Bold))
        painter.setPen(QPen(QColor(0, 0, 0)))
        painter.setBrush(QBrush(QColor(0, 203, 214, 220)))

        rect_lbl = QRectF(tx + 8, ty - 12, len(lbl_full) * 7 + 10, 20)
        painter.drawRoundedRect(rect_lbl, 4, 4)
        painter.setPen(QPen(QColor(255, 255, 255)))
        painter.drawText(rect_lbl, Qt.AlignmentFlag.AlignCenter, lbl_full)

    def _draw_dynamic_temp_bearing(self, painter, cx, cy):
        cur_px = self.toCanvasCoordinates(self.tool.temp_bearing_pt)
        tx, ty = cur_px.x(), cur_px.y()

        dist_m = self.tool.distance_calc.measureLine(self.tool.center_map_pt, self.tool.temp_bearing_pt)
        bearing_deg = self.tool.calculate_bearing_deg(self.tool.center_map_pt, self.tool.temp_bearing_pt)
        dist_px = math.hypot(tx - cx, ty - cy)

        beamwidth = self.tool.temp_beamwidth
        start_angle = 90 - (bearing_deg + beamwidth / 2.0)

        path = QPainterPath()
        path.moveTo(cx, cy)
        wedge_rect = QRectF(cx - dist_px, cy - dist_px, dist_px * 2, dist_px * 2)
        path.arcTo(wedge_rect, start_angle, beamwidth)
        path.closeSubpath()

        painter.setBrush(QBrush(QColor(self.tool.temp_color)))
        painter.setPen(QPen(QColor(0, 255, 255), 1.5, Qt.PenStyle.DashLine))
        painter.drawPath(path)
        painter.drawLine(QPointF(cx, cy), QPointF(tx, ty))

        dist_str = f"{dist_m / 1000.0:.2f}km" if dist_m >= 1000 else f"{int(dist_m)}m"
        lbl_prefix = self.tool.editing_label if self.tool.editing_label else "预览"
        info_txt = f"{lbl_prefix} | {bearing_deg:.1f}° | {dist_str}"

        painter.setFont(QFont("Arial", 8, QFont.Weight.Bold))
        rect_info = QRectF(tx + 10, ty + 10, len(info_txt) * 8 + 12, 22)
        painter.setBrush(QBrush(QColor(0, 0, 0, 200)))
        painter.setPen(QPen(QColor(255, 235, 59)))
        painter.drawRoundedRect(rect_info, 4, 4)
        painter.drawText(rect_info, Qt.AlignmentFlag.AlignCenter, info_txt)

    def _draw_legend_box(self, painter):
        vx = self._canvas.width() - 180
        vy = 20
        h = 30 + len(self.tool.bearings) * 20

        painter.setBrush(QBrush(QColor(0, 0, 0, 180)))
        painter.setPen(QPen(QColor(255, 235, 59), 1))
        painter.drawRoundedRect(QRectF(vx, vy, 160, h), 6, 6)

        painter.setFont(QFont("Arial", 8, QFont.Weight.Bold))
        painter.setPen(QPen(QColor(255, 255, 255)))
        painter.drawText(QRectF(vx + 10, vy + 5, 140, 18), Qt.AlignmentFlag.AlignLeft, "方位角：")

        painter.setFont(QFont("Arial", 8))
        for idx, b in enumerate(self.tool.bearings):
            dist_str = f"{b.distance_m / 1000.0:.2f}km" if b.distance_m >= 1000 else f"{int(b.distance_m)}m"
            row_txt = f"{b.label} | {int(b.angle)}° | {dist_str}"
            painter.setPen(QPen(QColor(255, 255, 255)))
            painter.drawText(QRectF(vx + 10, vy + 24 + (idx * 18), 140, 18), Qt.AlignmentFlag.AlignLeft, row_txt)


class CanvasEventFilter(QObject):
    """
    Event Filter khusus yang menangkap interaksi mouse pada Map Canvas
    tanpa terpengaruh oleh aktif/tidaknya QgsMapTool tertentu.
    """
    def __init__(self, tool):
        super().__init__()
        self.tool = tool

    def eventFilter(self, obj, event):
        if not self.tool.is_active:
            return False

        ev_type = event.type()

        # 1. MOUSE WHEEL SCROLL EVENT (Resize Kompas)
        if ev_type == QEvent.Type.Wheel:
            pos = event.position().toPoint()
            if self.tool._is_mouse_in_compass_zone(pos):
                delta = event.angleDelta().y()
                if delta > 0:
                    self.tool.radius_px = min(400, self.tool.radius_px + 15)
                else:
                    self.tool.radius_px = max(80, self.tool.radius_px - 15)
                self.tool.canvas_item.update()
                return True

        # 2. MOUSE MOVE EVENT (Hover highlight & Dragging)
        elif ev_type == QEvent.Type.MouseMove:
            pos = event.position().toPoint()
            map_pt = self.tool.toMapCoordinates(pos)

            was_hovered = self.tool.is_center_hovered
            self.tool.is_center_hovered = self.tool._is_mouse_at_center_icon(pos)
            if was_hovered != self.tool.is_center_hovered:
                self.tool.canvas_item.update()

            if self.tool.is_dragging:
                self.tool.center_map_pt = map_pt
                self.tool.canvas_item.update()
                return True

            if self.tool.is_adding_bearing:
                self.tool.temp_bearing_pt = map_pt
                self.tool.canvas_item.update()
                return True

        # 3. MOUSE PRESS EVENT (Drag & Right Click)
        elif ev_type == QEvent.Type.MouseButtonPress:
            pos = event.position().toPoint()
            map_pt = self.tool.toMapCoordinates(pos)
            is_in_compass = self.tool._is_mouse_in_compass_zone(pos)

            if self.tool.is_adding_bearing and event.button() == Qt.MouseButton.LeftButton:
                self.tool.confirm_add_bearing(map_pt)
                return True

            if event.button() == Qt.MouseButton.LeftButton and is_in_compass:
                self.tool.is_dragging = True
                self.tool.canvas_item.update()
                return True

            if event.button() == Qt.MouseButton.RightButton:
                if self.tool.is_adding_bearing:
                    self.tool.cancel_add_bearing()
                    return True

                clicked_b_idx = self.tool._hit_test_bearing(map_pt)
                if clicked_b_idx != -1:
                    self.tool.show_bearing_context_menu(clicked_b_idx, event.globalPosition().toPoint())
                    return True
                elif is_in_compass:
                    self.tool.show_compass_context_menu(event.globalPosition().toPoint())
                    return True

        # 4. MOUSE RELEASE EVENT
        elif ev_type == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and self.tool.is_dragging:
                self.tool.is_dragging = False
                self.tool.canvas_item.update()
                return True

        return False


class CompassMapTool(QgsMapTool):
    """
    Map Tool & Overlay Kompas Persisten untuk QGIS Canvas.
    """
    def __init__(self, canvas, iface):
        super().__init__(canvas)
        self._canvas = canvas
        self.iface = iface
        self.setCursor(Qt.CursorShape.CrossCursor)

        self.center_map_pt = self._canvas.center()
        self.radius_px = 160
        self.is_active = False
        self.is_center_hovered = False

        self.is_dragging = False
        
        # Dynamic Temporary Bearing States
        self.is_adding_bearing = False
        self.temp_bearing_pt = None
        self.editing_label = None
        self.temp_beamwidth = 45.0
        self.temp_color = QColor(0, 203, 214, 100)

        self.bearings = []
        self.selected_bearing_idx = -1

        self.distance_calc = QgsDistanceArea()
        self.init_distance_calc()

        self.canvas_item = CompassCanvasItem(self._canvas, self)

        # Pasang Event Filter Global pada Viewport Map Canvas
        self.event_filter = CanvasEventFilter(self)
        self._canvas.viewport().installEventFilter(self.event_filter)

    def activate(self):
        super().activate()
        self.is_active = True
        # 工程坐标系可能已改（4326 ↔ 4539）：重新按当前画布坐标系建距离计算，否则距离按旧坐标系算
        self.init_distance_calc()
        self.center_map_pt = self._canvas.center()
        self.canvas_item.show()
        self.canvas_item.update()
        self._canvas.refresh()

    def deactivate(self):
        """切到别的工具时真正停用：清 is_active、隐藏罗盘、调父类 deactivate。
        旧逻辑是 is_active 时直接 return，导致罗盘还劫持鼠标/滚轮。
        同时清掉拖拽 / 添加方位角的中间状态，不然切回来会接着上次没加完的继续。"""
        self.is_active = False
        self.is_dragging = False
        self.is_adding_bearing = False
        self.temp_bearing_pt = None
        self.editing_label = None
        if self.canvas_item:
            self.canvas_item.hide()
            self.canvas_item.update()
        if self.action():
            self.action().setChecked(False)
        self._canvas.refresh()
        super().deactivate()

    def cleanup(self):
        """插件卸载时调用：把装在画布 viewport 上的事件过滤器卸掉，避免重载插件后过滤器叠加。"""
        self.is_active = False
        try:
            self._canvas.viewport().removeEventFilter(self.event_filter)
        except Exception:  # nosec B110
            pass
        try:
            if self.canvas_item:
                self.canvas_item.hide()
        except Exception:  # nosec B110
            pass

    def force_deactivate(self):
        self.is_active = False
        self.is_center_hovered = False
        self.deactivate()

    def init_distance_calc(self):
        crs = self._canvas.mapSettings().destinationCrs()
        self.canvas_crs = crs
        self.distance_calc.setSourceCrs(crs, QgsProject.instance().transformContext())
        ellipsoid = QgsProject.instance().ellipsoid()
        self.distance_calc.setEllipsoid(ellipsoid if ellipsoid else "WGS84")

    def _is_mouse_in_compass_zone(self, mouse_px):
        center_px = self.toCanvasCoordinates(self.center_map_pt)
        dist = math.hypot(mouse_px.x() - center_px.x(), mouse_px.y() - center_px.y())
        return dist <= self.radius_px

    def _is_mouse_at_center_icon(self, mouse_px):
        center_px = self.toCanvasCoordinates(self.center_map_pt)
        dist = math.hypot(mouse_px.x() - center_px.x(), mouse_px.y() - center_px.y())
        return dist <= CENTER_ICON_RADIUS_PX

    # =========================================================================
    # CONTEXT MENUS & ACTIONS
    # =========================================================================

    def show_compass_context_menu(self, global_pos):
        menu = QMenu(self._canvas)
        act_add = menu.addAction("➕ 添加方位角")
        act_add_multi = menu.addAction("📋 添加多个方位角")
        act_save = menu.addAction("💾 保存到图层")
        menu.addSeparator()
        act_clear = menu.addAction("🗑️ 删除全部方位角")
        act_close = menu.addAction("❌ 关闭")

        if not self.bearings:
            act_save.setEnabled(False)
            act_clear.setEnabled(False)

        selected = menu.exec(global_pos)
        if selected == act_add:
            self.editing_label = None
            self.temp_beamwidth = 45.0
            self.temp_color = QColor(0, 203, 214, 100)
            self.is_adding_bearing = True
            self.temp_bearing_pt = self.center_map_pt
            self.canvas_item.update()
        elif selected == act_add_multi:
            dlg = MultipleBearingsDialog(self.iface.mainWindow())
            if dlg.exec() == QDialog.DialogCode.Accepted:
                new_items = dlg.get_bearings_data()
                for lbl, az, dist, bw in new_items:
                    b_item = BearingItem(
                        label=lbl,
                        angle=az,
                        distance_m=dist,
                        beamwidth=bw,
                        color=QColor(0, 203, 214, 130)
                    )
                    self.bearings.append(b_item)
                self.canvas_item.update()
        elif selected == act_save:
            self.save_bearings_to_layer()
        elif selected == act_clear:
            self.remove_all_bearings()
        elif selected == act_close:
            self.force_deactivate()

    def show_bearing_context_menu(self, b_idx, global_pos):
        self.selected_bearing_idx = b_idx
        self.canvas_item.update()

        b_item = self.bearings[b_idx]
        menu = QMenu(self._canvas)
        menu.setTitle(f"编辑方位角：{b_item.label}")

        act_dir = menu.addAction("🎯 调整方向")
        act_rename = menu.addAction("✏️ 更改标签")
        act_color = menu.addAction("🎨 调整颜色")
        act_bw = menu.addAction("📐 调整波束宽度")
        menu.addSeparator()
        act_del = menu.addAction("🗑️ 删除方位角")

        selected = menu.exec(global_pos)
        if selected == act_dir:
            self.editing_label = b_item.label
            self.temp_beamwidth = b_item.beamwidth
            self.temp_color = b_item.color

            self.temp_bearing_pt = self.get_point_at_distance_bearing(self.center_map_pt, b_item.distance_m, b_item.angle)
            if self.temp_bearing_pt is None:
                self.iface.messageBar().pushMessage(
                    "罗盘工具", "目标点超出工程坐标系的有效范围，无法调整方向。",
                    level=Qgis.MessageLevel.Warning, duration=4)
                return
            self.bearings.pop(b_idx)
            self.is_adding_bearing = True
            
        elif selected == act_rename:
            new_lbl, ok = QInputDialog.getText(self._canvas, "更改标签", "新标签名称：", text=b_item.label)
            if ok and new_lbl.strip():
                b_item.label = new_lbl.strip()
        elif selected == act_color:
            new_color = QColorDialog.getColor(b_item.color, self._canvas, "选择方位角颜色")
            if new_color.isValid():
                new_color.setAlpha(130)
                b_item.color = new_color
        elif selected == act_bw:
            new_bw, ok = QInputDialog.getDouble(self._canvas, "设置波束宽度", "波束宽度（度）：", value=b_item.beamwidth, min=5, max=360, decimals=1)
            if ok:
                b_item.beamwidth = new_bw
        elif selected == act_del:
            self.bearings.pop(b_idx)

        self.selected_bearing_idx = -1
        self.canvas_item.update()

    def confirm_add_bearing(self, target_pt):
        dist_m = self.distance_calc.measureLine(self.center_map_pt, target_pt)
        bearing_deg = self.calculate_bearing_deg(self.center_map_pt, target_pt)

        if dist_m < 1.0:
            self.cancel_add_bearing()
            return

        label = self.editing_label if self.editing_label else f"S{len(self.bearings) + 1}"
        new_bearing = BearingItem(
            label=label,
            angle=bearing_deg,
            distance_m=dist_m,
            beamwidth=self.temp_beamwidth,
            color=self.temp_color
        )
        self.bearings.append(new_bearing)
        
        self.is_adding_bearing = False
        self.editing_label = None
        self.canvas_item.update()

    def cancel_add_bearing(self):
        self.is_adding_bearing = False
        self.editing_label = None
        self.canvas_item.update()

    def remove_all_bearings(self):
        self.bearings.clear()
        self.is_adding_bearing = False
        self.editing_label = None
        self.selected_bearing_idx = -1
        self.canvas_item.update()

    def save_bearings_to_layer(self):
        if not self.bearings:
            return

        crs_auth = self._canvas.mapSettings().destinationCrs().authid() or "EPSG:4326"

        # 图层名重复时自动加后缀，避免工程里出现两个同名图层
        existing_names = {lyr.name() for lyr in QgsProject.instance().mapLayers().values()}
        layer_name = f"Bearing_{len(self.bearings)}_Dir"
        base_name = layer_name
        n = 1
        while layer_name in existing_names:
            layer_name = f"{base_name}_{n}"
            n += 1

        mem_layer = QgsVectorLayer(f"Polygon?crs={crs_auth}", layer_name, "memory")
        if not mem_layer.isValid():
            self.iface.messageBar().pushMessage(
                "罗盘工具", "保存失败：无法创建临时图层，请检查工程坐标系。",
                level=Qgis.MessageLevel.Warning, duration=5)
            return
        provider = mem_layer.dataProvider()

        provider.addAttributes([
            QgsField("标签", QMetaType.Type.QString),
            QgsField("方位角", QMetaType.Type.Double),
            QgsField("Distance_m", QMetaType.Type.Double),
            QgsField("Beamwidth", QMetaType.Type.Double)
        ])
        mem_layer.updateFields()

        features = []
        skipped = 0
        for b in self.bearings:
            poly_geom = self._create_sector_geometry(self.center_map_pt, b.distance_m, b.angle, b.beamwidth)
            if poly_geom and not poly_geom.isEmpty():
                feat = QgsFeature(mem_layer.fields())
                feat.setGeometry(poly_geom)
                feat.setAttributes([b.label, round(b.angle, 2), round(b.distance_m, 2), b.beamwidth])
                features.append(feat)
            else:
                skipped += 1

        if not features:
            self.iface.messageBar().pushMessage(
                "罗盘工具", "没有可保存的方位角：目标点均超出工程坐标系的有效范围。",
                level=Qgis.MessageLevel.Warning, duration=5)
            return

        provider.addFeatures(features)
        mem_layer.updateExtents()

        sym = QgsFillSymbol.createSimple({
            "color": "0, 203, 214, 120",
            "outline_color": "0, 203, 214, 255",
            "outline_width": "0.6"
        })
        mem_layer.setRenderer(QgsSingleSymbolRenderer(sym))

        QgsProject.instance().addMapLayer(mem_layer)
        msg = f"已成功保存 {len(features)} 个方位角到临时图层 '{layer_name}'。"
        if skipped:
            msg += f"{skipped} 个方位角因目标点超出坐标系有效范围未能保存。"
        self.iface.messageBar().pushMessage(
            "罗盘工具", msg,
            level=Qgis.MessageLevel.Success,
            duration=4
        )

    # =========================================================================
    # GEOMETRY & MATH HELPERS
    # =========================================================================

    def _to_wgs84(self, pt):
        """画布坐标系的点 → WGS84（经纬度）。画布是投影系时直接把米当经纬度算方位角会错。
        画布本身已是 4326 时原样返回；转换失败返回 None。"""
        crs = getattr(self, "canvas_crs", None)
        if crs is None or crs.isGeographic():
            return pt
        try:
            return QgsCoordinateTransform(
                crs, QgsCoordinateReferenceSystem("EPSG:4326"),
                QgsProject.instance()).transform(pt)
        except Exception:
            return None

    def _from_wgs84(self, pt):
        """WGS84 的点 → 画布坐标系。画布本身已是 4326 时原样返回；转换失败返回 None。"""
        crs = getattr(self, "canvas_crs", None)
        if crs is None or crs.isGeographic():
            return pt
        try:
            return QgsCoordinateTransform(
                QgsCoordinateReferenceSystem("EPSG:4326"), crs,
                QgsProject.instance()).transform(pt)
        except Exception:
            return None

    def calculate_bearing_deg(self, p1, p2):
        """算 p1 → p2 的方位角（0-360 度）。两点先转到 WGS84 再用大圆公式：
        画布是投影系时直接把米当经纬度算不对。转 WGS84 失败时回退到平面算法，
        用投影坐标直接算：atan2(东西差, 南北差)，不再把米数塞进大圆公式。"""
        q1 = self._to_wgs84(p1)
        q2 = self._to_wgs84(p2)
        if q1 is not None and q2 is not None:
            p1, p2 = q1, q2
            d_lon = math.radians(p2.x() - p1.x())
            lat1_r = math.radians(p1.y())
            lat2_r = math.radians(p2.y())

            x = math.sin(d_lon) * math.cos(lat2_r)
            y = math.cos(lat1_r) * math.sin(lat2_r) - (math.sin(lat1_r) * math.cos(lat2_r) * math.cos(d_lon))
            bearing = (math.degrees(math.atan2(x, y)) + 360) % 360
            return bearing
        # WGS84 转换失败（点超出投影带有效范围）：用投影坐标直接算平面方位角
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        return (math.degrees(math.atan2(dx, dy)) + 360) % 360

    def get_point_at_distance_bearing(self, p_start, dist_m, bearing_deg):
        """从 p_start 沿 bearing_deg 走 dist_m 米的目标点。
        先在 WGS84 里用大圆算，再转回画布坐标系：投影系上按经纬度公式直接算，
        米会被当成度用，点会落到错误位置。转回失败时返回 None。"""
        R = 6378137.0
        b_rad = math.radians(bearing_deg)
        q_start = self._to_wgs84(p_start)
        if q_start is None:
            return None
        lat1 = math.radians(q_start.y())
        lon1 = math.radians(q_start.x())

        lat2 = math.asin(math.sin(lat1) * math.cos(dist_m / R) +
                         math.cos(lat1) * math.sin(dist_m / R) * math.cos(b_rad))
        lon2 = lon1 + math.atan2(math.sin(b_rad) * math.sin(dist_m / R) * math.cos(lat1),
                                 math.cos(dist_m / R) - math.sin(lat1) * math.sin(lat2))

        wgs_pt = QgsPointXY(math.degrees(lon2), math.degrees(lat2))
        return self._from_wgs84(wgs_pt)

    def _hit_test_bearing(self, click_map_pt):
        dist_m = self.distance_calc.measureLine(self.center_map_pt, click_map_pt)
        click_deg = self.calculate_bearing_deg(self.center_map_pt, click_map_pt)

        for idx, b in enumerate(self.bearings):
            if dist_m <= b.distance_m:
                diff = abs(click_deg - b.angle)
                if diff > 180:
                    diff = 360 - diff
                if diff <= (b.beamwidth / 2.0):
                    return idx
        return -1

    def _create_sector_geometry(self, center_pt, dist_m, azimuth, beamwidth):
        pts = [center_pt]
        start_angle = azimuth - (beamwidth / 2.0)
        step = max(1.0, beamwidth / 20.0)

        cur_angle = start_angle
        while cur_angle <= azimuth + (beamwidth / 2.0):
            pt = self.get_point_at_distance_bearing(center_pt, dist_m, cur_angle)
            if pt is not None:
                pts.append(pt)  # 转回画布坐标系失败的点跳过，不把 None 塞进多边形
            cur_angle += step

        pt = self.get_point_at_distance_bearing(center_pt, dist_m, azimuth + (beamwidth / 2.0))
        if pt is not None:
            pts.append(pt)
        pts.append(center_pt)

        # 全部目标点转换失败时 pts 只有两个中心点，造不出有效多边形，
        # 直接返回 None（调用处跳过这条方位角），不要造 2 点退化多边形
        if len(pts) < 4:
            return None
        return QgsGeometry.fromPolygonXY([pts])