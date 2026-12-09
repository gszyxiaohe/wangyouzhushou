# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手 - QGIS 网络优化助手
 * File        : wangyouzhushou.py
 * Description : Main initialization and entry point for 网优助手 plugin with full Lazy Import & Global Dependency Enforcer.
 * 
 * Author      : GUYU
 * Created     : 2026
 * License     : GNU GPL v3+
 ***************************************************************************
 */
"""

import importlib.util
import os
import sys
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox
from qgis.core import Qgis, QgsProject


class WangYouZhuShou:
    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.toolbar = None
        self.actions = []
        self.action_dict = {}  # Kamus menyimpan referensi QAction
        self.active_tool = None
        
        # Referensi dialog disimpan sebagai atribut untuk lazy loading & caching
        self.gcell_gen_dlg = None
        self.cell_search_dlg = None
        self.fast_identify_dlg = None
        self.draw_layer_dlg = None
        self.compass_tool = None

    def initGui(self):
        self.toolbar = self.iface.addToolBar("网优助手")
        self.toolbar.setObjectName("WangYouZhuShouToolbar")

        # Format: (Nama, Callback, Icon File, Is Toggle)
        buttons = [
            ("制作扇区", self.run_gcell_generator, "gcell_gen.png", False),
            ("搜索", self.run_cell_search, "cell_search.png", False),
            ("要素识别", self.run_fast_identify, "fast_identify.png", True),
            ("绘制", self.run_draw_layer, "draw_layer.png", False),
            ("罗盘", self.run_compass, "compass.png", True),
            ("关于", self.run_information, "info.png", False),
        ]

        for name, callback, icon_file, is_toggle in buttons:
            icon_path = os.path.join(self.plugin_dir, "resources", icon_file)
            icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()

            action = QAction(icon, name, self.iface.mainWindow())
            action.setCheckable(is_toggle)
            action.triggered.connect(callback)
            
            self.toolbar.addAction(action)
            self.actions.append(action)
            self.action_dict[name] = action

        # Pengecekan Global Otomatis saat Startup Plugin (Non-Blocking Message Bar)
        missing_global = self.check_all_dependencies()
        if missing_global:
            self.iface.messageBar().pushMessage(
                "网优助手", 
                f"以下依赖库尚未安装： {', '.join(missing_global)}。点击任一功能可查看完整安装说明。", 
                level=Qgis.MessageLevel.Warning, 
                duration=7
            )

    def unload(self):
        if self.active_tool:
            self.iface.mapCanvas().unsetMapTool(self.active_tool)
            # 识别工具在 __init__ 里接了工程的 layersRemoved 信号：断开它，
            # 否则信号连接会一直持有工具对象，工具无法释放
            try:
                QgsProject.instance().layersRemoved.disconnect(
                    self.active_tool._on_layers_removed
                )
            except Exception:  # nosec B110
                pass
            self.active_tool = None
        # 关闭已缓存的对话框，避免卸载后对话框还飘在界面上
        for dlg_attr in (
            "gcell_gen_dlg", "cell_search_dlg",
            "fast_identify_dlg", "draw_layer_dlg",
        ):
            dlg = getattr(self, dlg_attr, None)
            if dlg is not None:
                try:
                    dlg.close()
                except Exception:  # nosec B110
                    pass
                setattr(self, dlg_attr, None)
        # 罗盘工具：移除装在画布上的事件过滤器（如果它提供了 cleanup 方法）
        if self.compass_tool is not None:
            # 如果罗盘正激活，先把它从画布当前工具上卸掉（否则画布上留一个
            # 已死的工具，点地图无反应，必须手动点别的工具才能恢复）
            try:
                if self.iface.mapCanvas().mapTool() is self.compass_tool:
                    self.iface.mapCanvas().unsetMapTool(self.compass_tool)
            except Exception:  # nosec B110
                pass
            cleanup = getattr(self.compass_tool, "cleanup", None)
            if callable(cleanup):
                try:
                    cleanup()
                except Exception:  # nosec B110
                    pass
            self.compass_tool = None
        if self.toolbar:
            for action in self.actions:
                self.toolbar.removeAction(action)
            self.iface.mainWindow().removeToolBar(self.toolbar)
            self.toolbar.deleteLater()
            self.toolbar = None
        self.actions = []
        self.action_dict = {}

    # ==========================================
    # GLOBAL DEPENDENCY CHECKER HELPERS
    # ==========================================

    def get_global_dependency_map(self):
        """Peta terpusat seluruh library Python yang dibutuhkan oleh plugin 网优助手."""
        return {
            'pandas': 'pandas',
            'numpy': 'numpy',
            'geopandas': 'geopandas',
            'shapely': 'shapely',
            'openpyxl': 'openpyxl'
        }

    def check_all_dependencies(self):
        """Memeriksa ketersediaan seluruh dependency global（只查不导入，避免启动时拖慢 QGIS）。"""
        missing = []
        for mod_name, pip_name in self.get_global_dependency_map().items():
            if importlib.util.find_spec(mod_name) is None:
                missing.append(pip_name)
        return missing

    def check_and_enforce_dependencies(self, feature_name, required_modules):
        """Validator pra-eksekusi fitur. Menampilkan pop-up petunjuk jika ada library yang belum terpasang."""
        missing = []
        for mod_name in required_modules:
            if importlib.util.find_spec(mod_name) is None:
                pip_name = self.get_global_dependency_map().get(mod_name, mod_name)
                missing.append(pip_name)

        if missing:
            if feature_name in self.action_dict and self.action_dict[feature_name].isCheckable():
                self.action_dict[feature_name].setChecked(False)

            python_exe = sys.executable
            pip_cmd = f'"{python_exe}" -m pip install {" ".join(missing)}'

            msg = (
                f"<h3>依赖库缺失（{feature_name}）</h3><p>功能 <b>{feature_name}</b> 需要的 Python 库尚未安装在您的 QGIS 环境中：</p><p>❌ <b>缺失的库：</b> <font color='red'><b>{', '.join(missing)}</b></font></p><hr><b>安装步骤：</b><br>1. 打开 <b>OSGeo4W Shell</b>（在 Windows 搜索中输入 <i>OSGeo4W Shell</i>）或 QGIS 终端。<br>2. 复制并运行以下命令以安装全部依赖：<br><br><code style='background-color: #f4f4f4; padding: 6px; display: block; border: 1px solid #ccc;'>{pip_cmd}</code><br>3. 安装完成后，请<b>重启 QGIS</b>并重新运行该功能。"
            )

            msg_box = QMessageBox(self.iface.mainWindow())
            msg_box.setIcon(QMessageBox.Icon.Warning)
            msg_box.setWindowTitle(f"网优助手 - {feature_name} 依赖缺失")
            msg_box.setText(msg)
            msg_box.setTextFormat(Qt.TextFormat.RichText)
            msg_box.exec()
            return False

        return True

    # ==========================================
    # HANDLERS / CALLBACKS (DENGAN LAZY IMPORT & GLOBAL CHECKER)
    # ==========================================

    def run_gcell_generator(self): 
        all_mods = list(self.get_global_dependency_map().keys())
        if not self.check_and_enforce_dependencies("制作扇区", all_mods):
            return

        if not self.gcell_gen_dlg:
            from .gcell_generator_dialog import GCellGeneratorDialog
            self.gcell_gen_dlg = GCellGeneratorDialog(self.iface.mainWindow(), self.plugin_dir)

        self.gcell_gen_dlg.show()
        self.gcell_gen_dlg.raise_()
        self.gcell_gen_dlg.activateWindow()












    def run_compass(self):
        # 罗盘只用 math / PyQt / qgis，不用 pandas 等重型库，所以不做依赖门禁
        #（以前缺任一库就只弹安装提示，罗盘永远打不开）。
        compass_action = self.action_dict.get("罗盘")

        if not self.compass_tool:
            from .compass_map_tool import CompassMapTool
            self.compass_tool = CompassMapTool(self.iface.mapCanvas(), self.iface)
            self.compass_tool.setAction(compass_action)

        if not self.compass_tool.is_active:
            self.compass_tool.is_active = True
            self.iface.mapCanvas().setMapTool(self.compass_tool)
            if compass_action:
                compass_action.setChecked(True)

            self.iface.messageBar().pushMessage(
                "罗盘已激活", 
                "罗盘已激活。在中心图标上滚动鼠标可调整大小。", 
                level=Qgis.MessageLevel.Info, 
                duration=3
            )
        else:
            self.compass_tool.force_deactivate()
            if compass_action:
                compass_action.setChecked(False)
        
    def run_fast_identify(self):
        if not self.fast_identify_dlg:
            from .fast_identify_dialog import FastIdentifyDialog
            self.fast_identify_dlg = FastIdentifyDialog(self.iface, self.iface.mainWindow())

        canvas = self.iface.mapCanvas()
        identify_action = self.action_dict.get("要素识别")

        # 已激活时再点一次 = 关掉：切回平移并取消按钮选中
        if self.active_tool is not None and canvas.mapTool() is self.active_tool:
            try:
                self.iface.actionPan().trigger()
            except Exception:  # nosec B110
                pass
            if identify_action is not None:
                identify_action.setChecked(False)
            return

        # 复用已创建的地图工具，不再每次点击都 new 一个
        #（旧做法每次 new，旧工具的 layersRemoved 信号连接残留、开关也失效）
        if self.active_tool is None:
            from .fast_identify_map_tool import FastIdentifyMapTool
            self.active_tool = FastIdentifyMapTool(canvas, self.iface, self.fast_identify_dlg)
            self.active_tool.setAction(identify_action)
        canvas.setMapTool(self.active_tool)
        if identify_action is not None:
            identify_action.setChecked(True)

        # 只激活地图工具（十字光标），不弹面板；面板在地图上点中要素时才弹出
        self.iface.messageBar().pushMessage(
            "要素识别",
            "点击地图上的要素查看属性，面板里可选单个图层或所有可见图层。",
            level=Qgis.MessageLevel.Info,
            duration=4
        )

    def run_draw_layer(self):
        """绘制：打开绘制面板，可画到自选已有图层或自动新建的绘制图层上；面板保持打开当浮动工具条用。"""
        from .draw_layer_dialog import DrawLayerDialog
        if self.draw_layer_dlg is None:
            self.draw_layer_dlg = DrawLayerDialog(self.iface, self.iface.mainWindow())
        self.draw_layer_dlg.refresh_state()
        self.draw_layer_dlg.show()
        self.draw_layer_dlg.raise_()
        self.draw_layer_dlg.activateWindow()

    def run_cell_search(self):
        from .cell_search_dialog import CellSearchDialog
        if self.cell_search_dlg is None:
            self.cell_search_dlg = CellSearchDialog(self.iface, self.iface.mainWindow())
        self.cell_search_dlg.refresh_layer()
        self.cell_search_dlg.show()
        self.cell_search_dlg.raise_()
        self.cell_search_dlg.activateWindow()

    def run_information(self):
        # 关于对话框只用 Qt，不需要任何依赖库，所以不做依赖门禁
        #（以前缺任一库就只弹安装提示，关于框永远打不开）。
        from .info_dialog import InfoDialog
        dlg = InfoDialog(self.iface.mainWindow())
        dlg.exec()