# __init__.py

def classFactory(iface):
    from .wangyouzhushou import WangYouZhuShou

    # 注意：这里不做依赖检查。重型库（geopandas 等）的
    # 可用性检查在 WangYouZhuShou.initGui() 里用 importlib.util.find_spec
    # 只查不导入，避免每次启动 QGIS 都把它们全 import 进来拖慢启动。
    return WangYouZhuShou(iface)
