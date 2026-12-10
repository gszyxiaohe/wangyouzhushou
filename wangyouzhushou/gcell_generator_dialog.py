# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : gcell_generator_dialog.py
 * Description : Convert cell dump databases into spatial sector geometries with customizable azimuth, beamwidth, coverage radius, and layer colors.
 * 
 * Author      : GUYU
 * Created     : 2026
 * License     : GNU GPL v3+
 ***************************************************************************
 */
"""

import math
import os
import pandas as pd
from osgeo import ogr

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QComboBox, QTableWidget, 
    QTableWidgetItem, QProgressBar, QFileDialog, QMessageBox, 
    QHeaderView, QStyle, QApplication
)
from qgis.gui import QgsColorButton
from qgis.core import QgsProject, QgsVectorLayer

# Import Workers dari Engine Modul
from .gcell_engine import DistinctValuesWorker, GCellGeneratorWorker, normalize_band_value, CANCELLED_MESSAGE, detect_csv_encoding, list_excel_sheets


class GCellGeneratorDialog(QDialog):
    def __init__(self, parent=None, plugin_dir=""):
        super().__init__(parent)
        self.plugin_dir = plugin_dir
        self.excel_path = None
        self.distinct_worker = None
        self.gen_worker = None
        # 本对话框设置的等待光标层数：restore_cursor 只恢复这么多层，
        # 不清掉 QGIS 其他地方的等待光标
        self._cursor_depth = 0

        self.init_ui()

    def init_ui(self):
        self.setWindowTitle("制作扇区")

        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.WindowCloseButtonHint)
        self.setFixedSize(620, 650)

        main_layout = QVBoxLayout()
        main_layout.setSpacing(10)

        # 1. Entry Input File (.xlsx / .csv)
        input_layout = QHBoxLayout()
        lbl_input = QLabel("输入文件 (xlsx/csv)：")
        lbl_input.setFixedWidth(120)
        
        self.txt_input_excel = QLineEdit()
        self.txt_input_excel.setReadOnly(True)
        self.txt_input_excel.setPlaceholderText("选择 Excel (.xlsx) 或 CSV (.csv) 文件…")
        
        self.btn_browse_input = QPushButton()
        self.btn_browse_input.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton))
        self.btn_browse_input.setToolTip("浏览 Excel 或 CSV 文件")
        self.btn_browse_input.clicked.connect(self.browse_input_excel)

        input_layout.addWidget(lbl_input)
        input_layout.addWidget(self.txt_input_excel)
        input_layout.addWidget(self.btn_browse_input)
        main_layout.addLayout(input_layout)

        # 1b. Dropdown "Sheet"（仅 Excel 有工作表；CSV 无工作表，下拉框禁用）
        sheet_layout = QHBoxLayout()
        lbl_sheet = QLabel("工作表：")
        lbl_sheet.setFixedWidth(120)
        self.cmb_sheet = QComboBox()
        self.cmb_sheet.setEnabled(False)
        self.cmb_sheet.currentIndexChanged.connect(self.on_sheet_changed)

        sheet_layout.addWidget(lbl_sheet)
        sheet_layout.addWidget(self.cmb_sheet)
        main_layout.addLayout(sheet_layout)

        # 2. Entry Output .gpkg
        output_layout = QHBoxLayout()
        lbl_output = QLabel("输出 GPKG (gpkg)：")
        lbl_output.setFixedWidth(120)
        
        self.txt_output_gpkg = QLineEdit()
        self.txt_output_gpkg.setPlaceholderText("指定 GPKG 文件保存位置…")
        
        self.btn_browse_output = QPushButton()
        self.btn_browse_output.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton))
        self.btn_browse_output.setToolTip("保存 GPKG 文件")
        self.btn_browse_output.clicked.connect(self.browse_output_gpkg)

        output_layout.addWidget(lbl_output)
        output_layout.addWidget(self.txt_output_gpkg)
        output_layout.addWidget(self.btn_browse_output)
        main_layout.addLayout(output_layout)

        # 3. Dropdown "Longitude" & "Latitude"
        coord_layout = QHBoxLayout()
        lbl_lon = QLabel("经度：")
        lbl_lon.setFixedWidth(120)
        self.cmb_lon = QComboBox()

        lbl_lat = QLabel("纬度：")
        lbl_lat.setFixedWidth(70)
        self.cmb_lat = QComboBox()

        coord_layout.addWidget(lbl_lon)
        coord_layout.addWidget(self.cmb_lon)
        coord_layout.addSpacing(15)
        coord_layout.addWidget(lbl_lat)
        coord_layout.addWidget(self.cmb_lat)
        main_layout.addLayout(coord_layout)

        # 4. Dropdown "Dir" & "Alt-Dir"
        dir_layout = QHBoxLayout()
        lbl_dir = QLabel("方位角：")
        lbl_dir.setFixedWidth(120)
        self.cmb_dir = QComboBox()

        lbl_altdir = QLabel("逻辑方位角：")
        lbl_altdir.setFixedWidth(70)
        self.cmb_altdir = QComboBox()

        dir_layout.addWidget(lbl_dir)
        dir_layout.addWidget(self.cmb_dir)
        dir_layout.addSpacing(15)
        dir_layout.addWidget(lbl_altdir)
        dir_layout.addWidget(self.cmb_altdir)
        main_layout.addLayout(dir_layout)

        # 5. Dropdown "Band"
        band_layout = QHBoxLayout()
        lbl_band = QLabel("频段：")
        lbl_band.setFixedWidth(120)
        self.cmb_band = QComboBox()
        self.cmb_band.currentIndexChanged.connect(self.on_band_changed)

        band_layout.addWidget(lbl_band)
        band_layout.addWidget(self.cmb_band)
        main_layout.addLayout(band_layout)

        # 6. Table Configuration
        self.table_config = QTableWidget(0, 5)
        self.table_config.setHorizontalHeaderLabels([
            "序号", "频段", "覆盖半径 (m)", "波束宽度 (°)", "颜色"
        ])
        self.table_config.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        main_layout.addWidget(self.table_config)

        # 7. Status & Progress
        self.lbl_status = QLabel("提示：使用 CSV 文件输入可更快生成小区数据。")
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)

        main_layout.addWidget(self.lbl_status)
        main_layout.addWidget(self.progress_bar)

        # 8. Action Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        
        self.btn_generate = QPushButton("生成")
        self.btn_cancel = QPushButton("取消")

        self.btn_generate.clicked.connect(self.on_generate)
        self.btn_cancel.clicked.connect(self.close)

        btn_layout.addWidget(self.btn_generate)
        btn_layout.addWidget(self.btn_cancel)
        main_layout.addLayout(btn_layout)

        self.setLayout(main_layout)

    # -----------------------------------------------------------------
    # HELPER & CALLBACK LOGIC
    # -----------------------------------------------------------------
    def set_busy_cursor(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._cursor_depth += 1

    def restore_cursor(self):
        # 只恢复本对话框设置的层数，不清掉 QGIS 其他地方的等待光标
        while self._cursor_depth > 0:
            if QApplication.overrideCursor() is None:
                break
            QApplication.restoreOverrideCursor()
            self._cursor_depth -= 1
        self._cursor_depth = 0

    def browse_input_excel(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择 Excel 或 CSV 文件", "", "支持的文件 (*.xlsx *.xls *.csv);;Excel 文件 (*.xlsx *.xls);;CSV 文件 (*.csv)"
        )
        if file_path:
            self.set_busy_cursor()
            self.txt_input_excel.setText(file_path)
            self.load_excel_sheets(file_path)
            self.load_excel_headers(file_path)

    def browse_output_gpkg(self):
        file_path, _ = QFileDialog.getSaveFileName(
            self, "保存 GPKG 文件", "", "GeoPackage (*.gpkg)"
        )
        if file_path:
            if not file_path.lower().endswith(".gpkg"):
                file_path += ".gpkg"
            self.txt_output_gpkg.setText(file_path)

    def current_sheet_index(self):
        """当前选的工作表序号；没选时默认 0（第一个）。"""
        idx = self.cmb_sheet.currentIndex()
        return idx if idx >= 0 else 0

    def load_excel_sheets(self, file_path):
        """选了输入文件后列出 Excel 的全部工作表；CSV 没有工作表，下拉框禁用。"""
        self.cmb_sheet.blockSignals(True)
        self.cmb_sheet.clear()
        ext = os.path.splitext(file_path)[1].lower()
        if ext == '.csv':
            self.cmb_sheet.addItem("CSV 无工作表")
            self.cmb_sheet.setEnabled(False)
        else:
            names = list_excel_sheets(file_path)
            if names:
                self.cmb_sheet.addItems(names)
                self.cmb_sheet.setEnabled(True)
            else:
                self.cmb_sheet.addItem("（无法读取工作表）")
                self.cmb_sheet.setEnabled(False)
        self.cmb_sheet.setCurrentIndex(0)
        self.cmb_sheet.blockSignals(False)

    def on_sheet_changed(self, index):
        """用户切换工作表：按新工作表重读表头（频段下拉值随表头一起刷新）。"""
        if index < 0 or not self.excel_path:
            return
        self.set_busy_cursor()
        self.load_excel_headers(self.excel_path)

    def load_excel_headers(self, file_path):
        try:
            self.excel_path = file_path
            ext = os.path.splitext(file_path)[1].lower()

            if ext == '.csv':
                # Fast Header Extractor untuk CSV：先探测编码，GBK 编码的中文表头按 UTF-8 读会乱码
                enc = detect_csv_encoding(file_path)
                try:
                    df_head = pd.read_csv(file_path, nrows=0, encoding=enc)
                    columns = [str(col).strip() for col in df_head.columns]
                except Exception:  # nosec B110 B112
                    import csv
                    with open(file_path, 'r', encoding=enc, errors='replace') as f:
                        reader = csv.reader(f)
                        columns = [str(h).strip() for h in next(reader)]
            else:
                # 表头优先用 openpyxl 读所选工作表的第一行：GDAL 读大表时，
                # 表里若有超出表头列数的杂值会报“Adding too many columns...”而失败；
                # openpyxl 没有这个限制。表头、数据、频段值三处必须用同一个工作表，否则会错位
                columns = None
                try:
                    import openpyxl
                    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
                    try:
                        names = wb.sheetnames
                        idx = self.current_sheet_index()
                        if idx < 0 or idx >= len(names):
                            idx = 0
                        ws = wb.worksheets[idx]
                        header = next(ws.iter_rows(values_only=True), ())
                        # 与 fast_read_excel 的 openpyxl 分支用同一规则：空表头记 UNNAMED_{i}
                        columns = []
                        for i, h in enumerate(header):
                            if h is not None:
                                columns.append(str(h).strip())
                            else:
                                columns.append(f"UNNAMED_{i}")
                    finally:
                        wb.close()
                except Exception:  # nosec B110 B112
                    columns = None
                if columns is None:
                    # openpyxl 读不了（如 .xls 老格式），回落到 GDAL
                    ds = ogr.Open(file_path)
                    if ds is None:
                        self.restore_cursor()
                        QMessageBox.critical(self, "错误", "读取 Excel 文件结构失败。")
                        return

                    try:
                        layer = ds.GetLayer(self.current_sheet_index())
                        if layer is None:
                            self.restore_cursor()
                            QMessageBox.critical(self, "错误", "读取 Excel 文件结构失败：文件中没有可读取的图层。")
                            return
                        defn = layer.GetLayerDefn()
                        if defn is None:
                            self.restore_cursor()
                            QMessageBox.critical(self, "错误", "读取 Excel 文件结构失败：图层定义为空。")
                            return
                        columns = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
                    finally:
                        ds = None

            if not columns:
                self.restore_cursor()
                QMessageBox.warning(self, "警告", "输入文件没有列！")
                return

            # Block signals saat mengisi combo box
            self.cmb_lon.blockSignals(True)
            self.cmb_lat.blockSignals(True)
            self.cmb_dir.blockSignals(True)
            self.cmb_altdir.blockSignals(True)
            self.cmb_band.blockSignals(True)

            self.cmb_lon.clear()
            self.cmb_lat.clear()
            self.cmb_dir.clear()
            self.cmb_altdir.clear()
            self.cmb_band.clear()

            self.cmb_lon.addItems(columns)
            self.cmb_lat.addItems(columns)
            self.cmb_dir.addItems(columns)
            self.cmb_altdir.addItems(columns)
            self.cmb_band.addItems(columns)

            # Auto-detect Longitude & Latitude：按关键字包含匹配（中英文列名都能自动填，
            # "Lon (°)" 这类带单位的列名也能配上）；'x'/'y' 只做精确匹配——
            # 包含匹配会把 "max"/"index" 之类误认成经度/纬度
            lon_keys = ['经度', 'longitude', 'lon', 'long']
            lat_keys = ['纬度', 'latitude', 'lat']
            lon_idx, lat_idx = -1, -1
            for idx, col in enumerate(columns):
                c_str = col.strip().lower()
                if lon_idx == -1 and (c_str == 'x' or any(k in c_str for k in lon_keys)):
                    lon_idx = idx
                if lat_idx == -1 and (c_str == 'y' or any(k in c_str for k in lat_keys)):
                    lat_idx = idx

            if lon_idx != -1: self.cmb_lon.setCurrentIndex(lon_idx)
            if lat_idx != -1: self.cmb_lat.setCurrentIndex(lat_idx)

            # Auto-detect Dir & Alt-Dir：按关键字包含匹配（中英文列名都能自动填）
            # 先找逻辑方位角，再找方位角，避免“逻辑方位角”被当成普通方位角
            # "dir logical" 就是逻辑方位角（Alt-Dir），归到逻辑方位角关键词里；
            # "Alt Azimuth"/"Logical Azimuth" 同样是逻辑方位角
            dir_idx, altdir_idx = -1, -1
            altdir_keys = ["逻辑方位角", "逻辑方向角", "alt-dir", "alt_dir", "altdir", "alt dir",
                           "dir logical", "alt azimuth", "logical azimuth"]
            dir_keys = ["方位角", "方向角", "azimuth", "direction"]
            for idx, col in enumerate(columns):
                c_str = col.strip().lower()
                if altdir_idx == -1 and any(k in c_str for k in altdir_keys):
                    altdir_idx = idx
            for idx, col in enumerate(columns):
                c_str = col.strip().lower()
                # 只要是逻辑方位角列（可能有多列）都不当成普通方位角
                if any(k in c_str for k in altdir_keys):
                    continue
                if dir_idx == -1 and (c_str == "dir" or any(k in c_str for k in dir_keys)):
                    dir_idx = idx

            if dir_idx != -1: self.cmb_dir.setCurrentIndex(dir_idx)
            if altdir_idx != -1: self.cmb_altdir.setCurrentIndex(altdir_idx)
            # 只有一列方位角时，两栏默认都选它：没有逻辑方位角列，逻辑方位角就跟方位角用同一列；反之亦然
            if altdir_idx == -1 and dir_idx != -1:
                self.cmb_altdir.setCurrentIndex(dir_idx)
            elif dir_idx == -1 and altdir_idx != -1:
                self.cmb_dir.setCurrentIndex(altdir_idx)

            # Auto-detect Band：中英文列名都认（"频段"/"band"，包含匹配）
            band_idx = -1
            for idx, col in enumerate(columns):
                c_str = col.strip().lower()
                if '频段' in c_str or 'band' in c_str:
                    band_idx = idx
                    break

            if band_idx != -1:
                self.cmb_band.setCurrentIndex(band_idx)
            else:
                self.cmb_band.setCurrentIndex(0)

            self.cmb_lon.blockSignals(False)
            self.cmb_lat.blockSignals(False)
            self.cmb_dir.blockSignals(False)
            self.cmb_altdir.blockSignals(False)
            self.cmb_band.blockSignals(False)

            self.populate_table()

        except Exception as e:
            self.restore_cursor()
            QMessageBox.critical(self, "错误", f"读取输入文件表头失败：\n{str(e)}")

    def on_band_changed(self, index):
        self.populate_table()

    def populate_table(self):
        selected_col = self.cmb_band.currentText()
        if not self.excel_path or not selected_col:
            self.table_config.setRowCount(0)
            self.restore_cursor()
            return

        self.set_busy_cursor()

        if self.distinct_worker is not None and self.distinct_worker.isRunning():
            # 协作式中断（不用 terminate() 强杀，避免线程资源泄漏/崩溃）
            self.distinct_worker.requestInterruption()
            # 加超时：旧 worker 卡在长读取里也不一直冻住界面；超时后放弃它，
            # 它的迟到信号由 on_distinct_values_loaded / on_worker_error 的 sender 检查拦下
            self.distinct_worker.wait(5000)

        self.btn_generate.setEnabled(False)
        self.lbl_status.setText(f"状态：正在读取列“{selected_col}”……")
        self.progress_bar.setRange(0, 0)

        self.distinct_worker = DistinctValuesWorker(self.excel_path, selected_col, sheet=self.current_sheet_index(), parent=self)
        self.distinct_worker.finished_signal.connect(self.on_distinct_values_loaded)
        self.distinct_worker.error_signal.connect(self.on_worker_error)
        # 线程结束后自毁 + 清引用，避免每次切换频段都留一个 QThread 对象
        # （先清引用再 deleteLater：清引用在信号发出时同步跑，deleteLater 是延后删除）
        self.distinct_worker.finished.connect(self._on_distinct_worker_done)
        self.distinct_worker.finished.connect(self.distinct_worker.deleteLater)
        self.distinct_worker.start()

    def _on_distinct_worker_done(self):
        # QThread.finished：线程已结束；只清自己的引用
        # （旧 worker 的迟到 finished 不动新 worker 的引用）
        if self.sender() is self.distinct_worker:
            self.distinct_worker = None

    def _on_gen_worker_done(self):
        # QThread.finished：线程已结束；只清自己的引用
        if self.sender() is self.gen_worker:
            self.gen_worker = None

    def on_distinct_values_loaded(self, sorted_vals):
        # 旧 worker 的迟到信号：正在用的已是新 worker，忽略（不覆盖新表）
        if self.sender() is not self.distinct_worker:
            return
        self.restore_cursor()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.lbl_status.setText("状态：就绪")
        self.btn_generate.setEnabled(True)

        total_rows = len(sorted_vals)

        # =========================================================================
        # SISTEM PROTEKSI: Cegah QGIS Hang jika kategori band / unik > 100 item
        # =========================================================================
        if total_rows > 100:
            self.table_config.setRowCount(0)
            # 只清表不禁按钮会让用户点“生成”后全部回落默认配置：这里同时禁用生成
            self.btn_generate.setEnabled(False)
            self.lbl_status.setText("状态：频段唯一值过多，已禁用生成")
            QMessageBox.warning(
                self,
                "小区数据生成保护",
                f"所选频段列包含 {total_rows:,} 个唯一值！\n\n允许的最大数量为 100 项。"
            )
            return
        # =========================================================================

        self.table_config.setRowCount(total_rows)

        for row, band_val in enumerate(sorted_vals):
            item_no = QTableWidgetItem(str(row + 1))
            item_no.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            # 序号列只显示行号，不可编辑（改了也不生效）
            item_no.setFlags(item_no.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table_config.setItem(row, 0, item_no)

            item_band = QTableWidgetItem(str(band_val))
            item_band.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_config.setItem(row, 1, item_band)

            radius_val = 20 + (row * 5)
            item_radius = QTableWidgetItem(str(radius_val))
            item_radius.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_config.setItem(row, 2, item_radius)

            beamwidth_val = max(10, 60 - (row * 10))
            item_beamwidth = QTableWidgetItem(str(beamwidth_val))
            item_beamwidth.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_config.setItem(row, 3, item_beamwidth)

            color_btn = QgsColorButton()
            hue = int((row * 360 / max(1, total_rows)) % 360)
            auto_color = QColor.fromHsv(hue, 200, 230)
            color_btn.setColor(auto_color)

            self.table_config.setCellWidget(row, 4, color_btn)

    def on_worker_error(self, err_msg):
        # 旧 worker 的迟到信号，忽略
        if self.sender() is not self.distinct_worker:
            return
        self.restore_cursor()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        if err_msg == CANCELLED_MESSAGE:
            # 用户取消：只恢复界面，不弹错
            self.lbl_status.setText("状态：已取消")
            self.btn_generate.setEnabled(True)
            return
        self.lbl_status.setText("状态：出错")
        self.btn_generate.setEnabled(True)
        QMessageBox.warning(self, "警告", err_msg)

    def on_generate(self):
        excel_path = self.txt_input_excel.text().strip()
        gpkg_path = self.txt_output_gpkg.text().strip()

        if not excel_path or not os.path.exists(excel_path):
            QMessageBox.warning(self, "警告", "请先选择有效的输入文件 (.xlsx / .csv)！")
            return
        if not gpkg_path:
            QMessageBox.warning(self, "警告", "请先指定 .gpkg 输出文件位置！")
            return

        band_configs = {}
        band_colors = {}
        # 频段重名检查：字典后者会静默覆盖前者，改重名时直接提示
        _seen_bands = {}

        for row in range(self.table_config.rowCount()):
            band_item = self.table_config.item(row, 1)
            band_str = normalize_band_value(band_item.text().strip()) if band_item else ""

            radius_item = self.table_config.item(row, 2)
            beamwidth_item = self.table_config.item(row, 3)
            try:
                radius_val = float(radius_item.text().strip()) if radius_item else float("nan")
            except ValueError:
                radius_val = float("nan")
            try:
                beamwidth_val = float(beamwidth_item.text().strip()) if beamwidth_item else float("nan")
            except ValueError:
                beamwidth_val = float("nan")

            # 半径/波束宽入口校验：非法值直接报错并指明行/频段，不再静默回落默认值
            if not band_str:
                QMessageBox.warning(self, "警告", f"第 {row + 1} 行频段为空，请先填写频段。")
                return
            if band_str in _seen_bands:
                QMessageBox.warning(
                    self, "警告",
                    f"第 {row + 1} 行频段“{band_str}”与第 {_seen_bands[band_str]} 行重复，"
                    "请改成不重复的频段名。"
                )
                return
            _seen_bands[band_str] = row + 1
            if not math.isfinite(radius_val) or radius_val <= 0 or radius_val > 100000:
                QMessageBox.warning(self, "警告", f"第 {row + 1} 行（频段 {band_str}）覆盖半径无效：须在 (0, 100000] 米内。")
                return
            if math.isnan(beamwidth_val) or not (0 < beamwidth_val <= 360):
                QMessageBox.warning(self, "警告", f"第 {row + 1} 行（频段 {band_str}）波束宽度无效：须在 (0, 360] 度内。")
                return

            color_btn = self.table_config.cellWidget(row, 4)
            color_hex = color_btn.color().name() if color_btn else "#E31A1C"

            band_configs[band_str] = {
                "radius": radius_val,
                "beamwidth": beamwidth_val,
                "priority": row + 1
            }
            band_colors[band_str] = color_hex

        # 内部保留键：频段值恰好叫 "DEFAULT" 时不被硬编码的默认配置覆盖
        band_configs["__DEFAULT__"] = {"radius": 175.0, "beamwidth": 50.0, "priority": 999}
        band_colors["__DEFAULT__"] = "#E31A1C"

        lon_col = self.cmb_lon.currentText()
        lat_col = self.cmb_lat.currentText()
        dir_col = self.cmb_dir.currentText()
        alt_dir_col = self.cmb_altdir.currentText()
        band_col = self.cmb_band.currentText()

        # 经纬度互斥检查：选成同一列会静默生成错误位置的扇区
        if lon_col == lat_col:
            QMessageBox.warning(self, "警告", "经度和纬度选成了同一列，请分别选择经度列和纬度列。")
            return

        self.set_busy_cursor()
        self.btn_generate.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        self.gen_worker = GCellGeneratorWorker(
            excel_path=excel_path,
            gpkg_path=gpkg_path,
            lon_col=lon_col,
            lat_col=lat_col,
            dir_col=dir_col,
            alt_dir_col=alt_dir_col,
            band_col=band_col,
            band_configs=band_configs,
            band_colors=band_colors,
            sheet=self.current_sheet_index(),
            parent=self
        )

        self.gen_worker.progress_signal.connect(self.on_gen_progress)
        self.gen_worker.finished_signal.connect(self.on_gen_finished)
        self.gen_worker.error_signal.connect(self.on_gen_error)
        # 线程结束后自毁 + 清引用，避免每次生成都留一个 QThread 对象
        self.gen_worker.finished.connect(self._on_gen_worker_done)
        self.gen_worker.finished.connect(self.gen_worker.deleteLater)
        self.gen_worker.start()

    def on_gen_progress(self, val_pct, status_text):
        self.progress_bar.setValue(int(val_pct * 100))
        self.lbl_status.setText(status_text)

    def on_gen_finished(self, gpkg_path, qml_path, total_rows):
        self.restore_cursor()
        self.progress_bar.setValue(100)
        self.btn_generate.setEnabled(True)

        worker = self.gen_worker
        dropped = int(getattr(worker, "dropped_rows", 0) or 0)
        unmatched = int(getattr(worker, "band_unmatched_rows", 0) or 0)
        dup_cols = list(getattr(worker, "duplicate_columns", []) or [])
        renamed_cols = list(getattr(worker, "renamed_columns", []) or [])
        qml_err = str(getattr(worker, "qml_error", "") or "")
        gpkg_warn = str(getattr(worker, "gpkg_warning", "") or "")
        extra_lines = ""
        if dropped > 0:
            extra_lines += f"\n• 丢弃经纬度无效行： {dropped} 行（空值/非数字/无穷大/超出经纬度范围）"
        if unmatched > 0:
            extra_lines += f"\n• 未命中频段配置、回落到默认配置的行： {unmatched} 行（请检查频段列与配置表是否一致）"
        if dup_cols:
            extra_lines += f"\n• 重名列被丢弃： {', '.join(str(c) for c in dup_cols)}"
        if renamed_cols:
            extra_lines += f"\n• 输入列改名保留（与内部列重名）： {', '.join(str(c) for c in renamed_cols)}"
        if gpkg_warn:
            extra_lines += f"\n• 注意：{gpkg_warn}"
        if qml_err:
            extra_lines += f"\n• 注意：QML 样式文件写盘失败：{qml_err}（数据已生成，图层按默认样式添加）"

        layer_name = os.path.basename(gpkg_path).rsplit('.', 1)[0]
        vlayer = QgsVectorLayer(f"{gpkg_path}|layername={layer_name}", layer_name, "ogr")

        if vlayer.isValid():
            style_note = ""
            if os.path.exists(qml_path):
                style_res = vlayer.loadNamedStyle(qml_path)
                style_ok = style_res[0] if isinstance(style_res, tuple) else style_res
                if not style_ok:
                    style_note = "\n• 注意：QML 样式加载失败，图层已按默认样式添加。"
            QgsProject.instance().addMapLayer(vlayer)
            self.lbl_status.setText("状态：小区数据生成成功！")
            QMessageBox.information(
                self,
                "小区数据生成成功",
                f"小区数据生成已完成！\n\n• 已处理小区总数： {total_rows:,}\n• 输出文件： {gpkg_path}\n• QML 样式： {qml_path}{extra_lines}\n\n图层已自动添加到 QGIS 画布。{style_note}"
            )
        else:
            self.lbl_status.setText("状态：图层加载失败！")
            QMessageBox.critical(
                self,
                "图层加载失败",
                f"小区数据文件已生成，但图层加载失败，未添加到 QGIS 画布。\n\n• 已处理小区总数： {total_rows:,}\n• 输出文件： {gpkg_path}\n• QML 样式： {qml_path}{extra_lines}\n\n请检查输出文件是否损坏，或手动加载该 GeoPackage。"
            )

    def closeEvent(self, event):
        """关闭对话框时清理后台线程：运行中的 Worker 先协作中断并等待，
        等不到则不关闭，避免线程在对话框销毁后继续跑。"""
        running = [
            w for w in (self.distinct_worker, self.gen_worker)
            if w is not None and w.isRunning()
        ]
        if running:
            reply = QMessageBox.question(
                self, "后台任务正在运行",
                "后台任务正在运行，是否中断任务并等待其结束后再关闭？\n选择“是”将中断任务并关闭；选择“否”则保持对话框打开。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            for w in running:
                w.requestInterruption()
            still_running = False
            for w in running:
                w.wait(5000)
                if w.isRunning():
                    still_running = True
            if still_running:
                QMessageBox.warning(self, "警告", "后台任务未能在 5 秒内结束，对话框暂不关闭，请稍后再试。")
                event.ignore()
                return
        event.accept()

    def on_gen_error(self, err_msg):
        if err_msg == CANCELLED_MESSAGE:
            # 用户取消：只恢复界面，不弹错
            self.restore_cursor()
            self.progress_bar.setValue(0)
            self.lbl_status.setText("状态：已取消")
            self.btn_generate.setEnabled(True)
            return
        self.restore_cursor()
        self.progress_bar.setValue(0)
        self.lbl_status.setText("状态：发生错误！")
        self.btn_generate.setEnabled(True)
        QMessageBox.critical(self, "小区数据生成出错", f"生成小区数据时出错：\n\n{err_msg}")