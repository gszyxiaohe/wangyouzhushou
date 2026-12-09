import os
import base64
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, 
    QTextBrowser, QDialogButtonBox
)

class InfoDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于 - 网优助手")
        self.resize(800, 600)
        
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)

        # ----------------------------------------------------
        # HEADER (Judul, Subjudul, & Link Manual Guide)
        # ----------------------------------------------------
        header_layout = QHBoxLayout()
        
        title_box = QVBoxLayout()
        lbl_title = QLabel("<h2 style='margin:0; color:#1f4e78;'>网优助手</h2>")
        lbl_version = QLabel("<b>版本：</b> 2.1 | <b>目标 QGIS：</b> QGIS 4")
        lbl_version.setStyleSheet("color: #555555; font-size: 11px;")

        title_box.addWidget(lbl_title)
        title_box.addWidget(lbl_version)
        
        header_layout.addLayout(title_box)
        header_layout.addStretch()

        layout.addLayout(header_layout)

        # ----------------------------------------------------
        # CONTENT (QTextBrowser dengan HTML)
        # ----------------------------------------------------
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        self.browser.setHtml(self.get_html_content())
        layout.addWidget(self.browser)

        # ----------------------------------------------------
        # FOOTER / BUTTON
        # -----------------------------------
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def _get_icon_base64(self, icon_name):
        """Mencari file icon di folder resources dan mengubahnya ke format Base64 Data URI."""
        base_dir = os.path.dirname(__file__)
        parent_dir = os.path.dirname(base_dir)
        
        possible_paths = [
            os.path.join(base_dir, 'resources', icon_name),
            os.path.join(parent_dir, 'resources', icon_name),
            os.path.join(base_dir, icon_name),
            os.path.join(parent_dir, icon_name)
        ]
        
        for path in possible_paths:
            if os.path.exists(path):
                try:
                    with open(path, "rb") as image_file:
                        encoded_string = base64.b64encode(image_file.read()).decode('utf-8')
                        return f"data:image/png;base64,{encoded_string}"
                except Exception:  # nosec B110 B112
                    pass
        return ""

    def get_html_content(self):
        icon_gcell = self._get_icon_base64("gcell_gen.png")
        icon_compass = self._get_icon_base64("compass.png")
        icon_cell_search = self._get_icon_base64("cell_search.png")
        icon_fast_identify = self._get_icon_base64("fast_identify.png")
        icon_draw_layer = self._get_icon_base64("draw_layer.png")

        img_attr = 'width="18" height="18" style="vertical-align: middle; margin-right: 6px;"'

        return f"""
        <style>
            body {{ font-family: sans-serif; font-size: 12px; color: #333333; line-height: 1.5; }}
            h3 {{ color: #1f4e78; border-bottom: 1px solid #cccccc; padding-bottom: 4px; margin-top: 15px; }}
            h4 {{ color: #2e75b6; margin-bottom: 4px; margin-top: 12px; }}
            ul {{ margin-left: -20px; list-style-type: none; }}
            ol {{ margin-left: -10px; }}
            ol li {{ margin-bottom: 6px; }}
            ul li {{ margin-bottom: 12px; }}
            b.feature-title {{ color: #2e75b6; font-size: 12px; cursor: help; }}
            .footer-note {{ font-size: 10px; color: #888888; text-align: center; margin-top: 20px; }}
            .doc-box {{ background-color: #f2f6f9; border-left: 4px solid #2e75b6; padding: 10px; margin-top: 15px; margin-bottom: 15px; }}
        </style>

        <h3>插件简介</h3>
        <p>
            <b>网优助手</b>是 QGIS 里的网络优化助手，含 5 个功能：制作扇区、搜索、要素识别、绘制、罗盘。
        </p>

        <h3>主要功能</h3>
        <ul>
            <li>
                <img src="{icon_gcell}" {img_attr}>
                <b class="feature-title">制作扇区</b><br>
                将小区工参数据（Excel / CSV）转换为空间扇区图形，可自定义方位角、波束宽度、覆盖半径和图层颜色。
            </li>
            <li>
                <img src="{icon_cell_search}" {img_attr}>
                <b class="feature-title">搜索</b><br>
                按字段或经纬度搜索小区，支持多图层勾选与定位。
            </li>
            <li>
                <img src="{icon_fast_identify}" {img_attr}>
                <b class="feature-title">要素识别</b><br>
                点击地图快速查看要素属性，支持单图层或全部可见图层。
            </li>
            <li>
                <img src="{icon_draw_layer}" {img_attr}>
                <b class="feature-title">绘制</b><br>
                在地图上绘制点、线、面与矩形、圆形等形状。
            </li>
            <li>
                <img src="{icon_compass}" {img_attr}>
                <b class="feature-title">罗盘</b><br>
                交互式量角器工具，用于测量扇区方向、距离和波束宽度。
            </li>
        </ul>

        <h3>使用方法</h3>

        <h4>1. 制作扇区</h4>
        <ol>
            <li>点工具栏“制作扇区”，在对话框里点“浏览”选一个 Excel（.xlsx）或 CSV 工参文件，再选输出 GPKG 文件的保存位置。</li>
            <li>对好经度、纬度、方位角、逻辑方位角、频段这几列（程序会按列名自动匹配，匹配不对可手动改下拉框）。</li>
            <li>点“生成”，扇区图层就加到地图上了。</li>
        </ol>

        <h4>2. 搜索</h4>
        <ol>
            <li>点工具栏“搜索”，在“搜索图层”列表里勾要查的图层（点“全选”可全勾，点“刷新”恢复跟随当前激活图层）。</li>
            <li>在字段下拉框里选要查的列（默认优先选中小区名一列），输入关键字点“搜索”，结果列在下方列表里。</li>
            <li>想按坐标找：在“经纬度”框里填经度、纬度，点“定位”，地图上标出该点并列出最近的 10 个小区。</li>
            <li>在结果列表里选一项，点“定位到选中项”，地图就缩放到该要素并居中。</li>
        </ol>

        <h4>3. 要素识别</h4>
        <ol>
            <li>点工具栏“要素识别”，再点地图上的要素，命中结果按图层分组列在面板里，属性表在下方。</li>
            <li>顶部下拉框可切换识别图层（单图层或全部可见图层），“显示名称”下拉框可改要素在列表里显示哪一列。</li>
            <li>选中一项后，点“定位到要素”缩放到它，点“复制属性”复制全部属性；右键结果或属性格子可复制该项、该单元格或整行。</li>
            <li>点“编辑几何”进顶点编辑改图形，点“编辑属性”打开 QGIS 要素表单改属性值。</li>
        </ol>

        <h4>4. 绘制</h4>
        <ol>
            <li>点工具栏“绘制”，面板里点“点”“线”“面”三个大按钮之一就直接开始画：点是点一下定一个点；线是点一下加一个顶点，终点靠近起点会自动吸到起点上、点一下起点就闭合，右键结束一条线；面是点一下加一个顶点、右键结束，QGIS 自动闭合。普通面点一下就开始画多边形，“形状”下面有矩形、圆形、正多边形、椭圆：矩形/圆形/正多边形/椭圆要点两下（第一下定起点或中心，第二下成图），正多边形用“边数”框改边数。</li>
            <li>画到哪个图层：用“绘制图层”下拉框选；选“自动新建”就复用/新建“绘制点 / 绘制线 / 绘制面”那个会话图层，想再建一个同类图层点“新建图层”按钮；切点/线/面类别时图层跟着换。</li>
            <li>顶点吸附默认开着（顶点 + 线段，全部图层），“吸附容差”框可改像素值，点“吸附：开/关”可开关。</li>
            <li>画完点“保存编辑”提交并退出编辑模式；面板下面的编辑工具（旋转、缩放、合并等）作用于当前激活图层。</li>
        </ol>

        <h4>5. 罗盘</h4>
        <ol>
            <li>点工具栏“罗盘”，量角器显示在画布中央；拖中心图标可移动位置，在中心图标上滚鼠标滚轮可放大缩小。</li>
            <li>在罗盘上点右键，选“添加方位角”，再在地图上点一下：方位角和距离由点击位置算出，标签自动编为 S1、S2，波束宽度默认 45°，画出扇区楔形；一次加多个用“添加多个方位角”，在表里填标签、方位角、距离、波束宽度，可从 Excel 直接复制粘贴（Ctrl+V）。</li>
            <li>右键点已画的方位角可调整方向、更改标签、调整颜色、调整波束宽度或删除；右键菜单里“删除全部方位角”可一次清掉。</li>
            <li>点右键选“保存到图层”，把方位角存成一个临时图层，方便以后再用。</li>
        </ol>

        <hr>
        <div class="footer-note">
            网优助手 &copy; 2026 | GUYU
        </div>
        """
