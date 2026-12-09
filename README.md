# 网优助手（WangYouZhuShou）

QGIS 4 里的网络优化助手：从 Excel/CSV 工参库生成基站覆盖扇区，按小区名或经纬度搜索定位，点地图识别要素，绘制点线面与形状，罗盘量角测距。

![QGIS](https://img.shields.io/badge/QGIS-4.0%2B-589632)
![License](https://img.shields.io/badge/license-GPLv3-blue)

## 功能

| 功能 | 说明 |
| --- | --- |
| 制作扇区 | 从 Excel/CSV 工参库生成基站覆盖扇区（方位角、波束宽度、覆盖半径、图层颜色），输出 GPKG |
| 搜索 | 按小区名或经纬度搜索小区并定位，支持多图层勾选 |
| 要素识别 | 点击地图识别要素、查看属性，支持编辑几何与属性 |
| 绘制 | 在地图上绘制点、线、面与矩形、圆形等形状；画线带自吸附，终点靠近起点自动吸上、点一下起点就闭合 |
| 罗盘 | 交互式量角器，测量扇区方向、距离与波束宽度，可画方位角扇区 |

详细使用方法见 QGIS 里插件的“关于”对话框。

## 安装

### 从 QGIS 插件管理器安装（推荐，发布后）

QGIS 里点 插件 → 管理并安装插件，搜索“网优助手”，点安装。

### 从 ZIP 安装

1. 下载最新发布的 `wangyouzhushou-x.x.zip`。
2. QGIS 里点 插件 → 管理并安装插件 → 从 ZIP 安装，选择这个文件。
3. 重启 QGIS，工具栏出现“网优助手”。

注意：本插件文件夹名是 `wangyouzhushou`，与旧版 KRAKEN 是两个独立插件；安装前请先卸载旧版 KRAKEN / 旧版网优助手。

## 环境要求

- QGIS 4.0 及以上
- Python 依赖：pandas、numpy、geopandas、shapely、openpyxl（制作扇区功能需要；没有装的话，点制作扇区时会提示缺哪个库）

## 仓库结构

```
wangyouzhushou/     插件本体（QGIS 直接加载这个文件夹）
  metadata.txt      插件元数据（名称、版本、作者、QGIS 版本要求）
  __init__.py       插件入口
  wangyouzhushou.py 主插件类与工具栏
  gcell_generator_dialog.py / gcell_engine.py   制作扇区
  cell_search_dialog.py                         搜索
  fast_identify_dialog.py / fast_identify_map_tool.py   要素识别
  draw_layer_dialog.py / shape_draw_map_tool.py         绘制
  compass_map_tool.py                           罗盘
  info_dialog.py                                关于
  resources/        图标
```

## 反馈与 bug

有问题或建议请在 [Issues](../../issues) 里提，附上 QGIS 版本、操作步骤和完整报错（traceback）。

## 作者

GUYU

## 许可证

GNU GPL v3，见 [LICENSE](wangyouzhushou/LICENSE)。
