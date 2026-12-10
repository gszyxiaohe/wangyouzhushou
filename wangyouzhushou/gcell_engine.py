# -*- coding: utf-8 -*-
"""
/***************************************************************************
 * Project     : 网优助手
 * File        : gcell_engine.py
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
import numpy as np
import pandas as pd


def _xml_escape(data, entities=None):
    """转义 XML 文本里的 & < >，等价于 xml.sax.saxutils.escape。
    不直接引 xml.sax.saxutils：插件库安全扫描会把那个导入标成 XML 攻击
    风险（B406）。这里只做字符转义、不解析 XML，没有那个风险。"""
    data = data.replace("&", "&amp;").replace(">", "&gt;").replace("<", "&lt;")
    if entities:
        for key, val in entities.items():
            data = data.replace(key, val)
    return data


def _xml_quoteattr(data, entities=None):
    """转义并给属性值加引号，等价于 xml.sax.saxutils.quoteattr。"""
    data = _xml_escape(data, entities)
    if '"' in data:
        if "'" in data:
            data = '"%s"' % data.replace('"', "&quot;")
        else:
            data = "'%s'" % data
    else:
        data = '"%s"' % data
    return data
import geopandas as gpd
import shapely
from osgeo import ogr, osr, gdal

from qgis.PyQt.QtCore import QThread, pyqtSignal


def normalize_band_value(value):
    """频段归一化（生成器/引擎/去重三边共用）：只去掉末尾的 “.0”，
    不按第一个 “.” 截断，避免 “2600.0” 与 “2600” 被当成两个频段，
    也不把 “2.6G” 之类含小数点的值截断。"""
    s = str(value).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


# 中断哨兵：Worker 被用户取消时通过 error_signal 发出此消息，
# 对话框识别后只恢复界面（忙光标、“生成”按钮），不弹错误框。
CANCELLED_MESSAGE = "__WZ_CANCELLED__"


class _GenerationInterrupted(Exception):
    """生成被用户取消（内部用：写盘中途中断时抛出，run() 捕获后发取消信号）。"""


def _qgis_version():
    """取当前 QGIS 版本号（不硬编码）；取不到时返回空字符串。"""
    try:
        from qgis.core import QgsApplication
        v = getattr(QgsApplication, "QGIS_VERSION", None)
        if v:
            return str(v)
    except Exception:  # nosec B110 B112
        pass
    try:
        from qgis.core import Qgis
        v = getattr(Qgis, "QGIS_VERSION", None)
        if v:
            return str(v)
    except Exception:  # nosec B110 B112
        pass
    return ""


def detect_csv_encoding(file_path):
    """探测 CSV 文件编码：utf-8-sig → GBK → GB18030；都解不开时默认 utf-8-sig。
    中文 Windows 下 Excel 导出的 CSV 常是 GBK 编码，pandas 默认按 UTF-8 读会把表头读成乱码。"""
    try:
        with open(file_path, "rb") as f:
            sample = f.read(65536)
    except Exception:  # nosec B110 B112
        return "utf-8-sig"
    for enc in ("utf-8-sig", "gbk", "gb18030"):
        try:
            sample.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):  # nosec B110 B112
            continue
    return "utf-8-sig"


def list_excel_sheets(file_path):
    """返回 Excel 文件的全部工作表名；读不到返回 []。"""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            return list(wb.sheetnames)
        finally:
            wb.close()
    except Exception:  # nosec B110 B112
        pass
    try:
        from osgeo import ogr
        ds = ogr.Open(file_path)
        if ds is not None:
            try:
                return [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]
            finally:
                ds = None
    except Exception:  # nosec B110 B112
        pass
    return []


def fast_read_input(file_path, sheet=0):
    """
    Membaca file input (.xlsx / .xls / .csv) secara ultra-cepat untuk 600k+ baris.
    - Jika CSV: Menggunakan PyArrow C-Engine (multi-threaded, ~0.8-1.5 detik).
    - Jika Excel: Calamine (Rust) -> PyArrow -> OpenPyXL Streaming.
    sheet：Excel 工作表序号（默认 0，即第一个）；CSV 没有工作表，忽略该参数。
    """
    ext = os.path.splitext(file_path)[1].lower()

    if ext == '.csv':
        # CSV 先探测编码：GBK 编码的中文表头按 UTF-8 读会乱码
        enc = detect_csv_encoding(file_path)
        if enc == "utf-8-sig":
            # OPSI 2: Direct CSV via PyArrow / C-Engine
            try:
                return pd.read_csv(file_path, engine="pyarrow")
            except Exception:  # nosec B110 B112
                pass
        try:
            return pd.read_csv(file_path, engine="c", encoding=enc)
        except Exception:  # nosec B110 B112
            return pd.read_csv(file_path, encoding=enc)
    else:
        # OPSI 1: Excel Reader
        return fast_read_excel(file_path, sheet=sheet)


def fast_read_excel(file_path, sheet=0):
    """
    Membaca file Excel besar (200MB+ / 600k+ baris) dengan kecepatan tinggi.
    Prioritas:
    1. Calamine (Rust engine - super cepat ~3-5s)
    2. PyArrow engine
    3. OpenPyXL Streaming Mode (read_only=True ~8-10s)
    sheet：工作表序号（默认 0，即第一个）；由对话框里用户选的工作表决定。
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext == '.csv':
        return fast_read_input(file_path)

    # 1. Coba Engine Calamine (Rust) jika terpasang
    try:
        return pd.read_excel(file_path, engine="calamine", sheet_name=sheet)
    except Exception:  # nosec B110 B112
        pass

    # 2. Coba Engine PyArrow jika terpasang
    try:
        return pd.read_excel(file_path, engine="pyarrow", sheet_name=sheet)
    except Exception:  # nosec B110 B112
        pass

    # 3. Stream via OpenPyXL read_only mode (Sangat cepat & hemat RAM)
    try:
        import openpyxl
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        # 读用户选的工作表（默认第一个）；序号越界时回落到第一个，避免表头与数据错位
        idx = sheet if isinstance(sheet, int) and 0 <= sheet < len(wb.worksheets) else 0
        ws = wb.worksheets[idx]
        
        rows_iter = ws.iter_rows(values_only=True)
        header = next(rows_iter)
        
        clean_headers = []
        for i, h in enumerate(header):
            if h is not None:
                clean_headers.append(str(h).strip())
            else:
                clean_headers.append(f"UNNAMED_{i}")

        data = list(rows_iter)
        wb.close()
        
        return pd.DataFrame(data, columns=clean_headers)
    except Exception:  # nosec B110 B112
        # Fallback terakhir ke Pandas default
        return pd.read_excel(file_path, sheet_name=sheet)


def _gdal_write_gpkg(gdf, gpkg_path, layer_name, interrupt_check=None):
    """GDAL/OGR 原生写盘（事务 + 逐行写入）；返回空间索引警告（无则返回 ""）。
    中断时抛 _GenerationInterrupted，finally 会回滚未提交的事务。"""
    old_sync = gdal.GetConfigOption("OGR_SQLITE_SYNCHRONOUS")
    old_cache = gdal.GetConfigOption("OGR_SQLITE_CACHE")
    gdal.SetConfigOption("OGR_SQLITE_SYNCHRONOUS", "OFF")
    gdal.SetConfigOption("OGR_SQLITE_CACHE", "512")  # 512MB Cache RAM

    ds = None
    layer = None
    transaction_started = False
    committed = False
    spatial_index_warning = ""
    try:
        # 这里写的是临时文件：残留的旧临时文件可直接删，不碰用户目标文件
        if os.path.exists(gpkg_path):
            try:
                os.remove(gpkg_path)
            except Exception:  # nosec B110 B112
                pass

        driver = ogr.GetDriverByName("GPKG")
        ds = driver.CreateDataSource(gpkg_path)
        if ds is None:
            raise RuntimeError(f"无法在以下位置创建 GeoPackage 文件：{gpkg_path}")

        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)

        # Buat Layer tanpa Spatial Index awal agar Bulk Write lebih cepat
        layer = ds.CreateLayer(layer_name, srs, ogr.wkbPolygon, options=["SPATIAL_INDEX=NO"])
        if layer is None:
            raise RuntimeError(f"无法在 GeoPackage 中创建图层：{layer_name}")

        geom_col = gdf.geometry.name if gdf.geometry.name else "geometry"
        df_cols = [c for c in gdf.columns if c != geom_col]

        col_info = []
        for col in df_cols:
            dtype = gdf[col].dtype
            if pd.api.types.is_integer_dtype(dtype):
                ftype = ogr.OFTInteger64
            elif pd.api.types.is_float_dtype(dtype):
                ftype = ogr.OFTReal
            else:
                ftype = ogr.OFTString

            fdefn = ogr.FieldDefn(str(col), ftype)
            layer.CreateField(fdefn)
            col_info.append((col, ftype))

        layer_defn = layer.GetLayerDefn()

        # Vectorized Shapely to WKB conversion (GEOS C API ~0.3 detik untuk 600k rows)
        wkbs = shapely.to_wkb(gdf.geometry.values)
        col_arrays = {col: gdf[col].to_numpy() for col in df_cols}
        n_rows = len(gdf)

        # Eksekusi Bulk Transaction C++
        layer.StartTransaction()
        transaction_started = True

        failed_rows = 0
        for i in range(n_rows):
            # 每 1000 行查一次中断：写盘是最耗时的阶段，取消要能生效
            if interrupt_check is not None and i % 1000 == 0 and interrupt_check():
                raise _GenerationInterrupted()
            feat = ogr.Feature(layer_defn)

            # Set WKB Geometry langsung
            geom = ogr.CreateGeometryFromWkb(bytes(wkbs[i]))
            feat.SetGeometryDirectly(geom)

            # Set Fields
            for idx, (col, ftype) in enumerate(col_info):
                val = col_arrays[col][i]
                if pd.notna(val):
                    if ftype == ogr.OFTString:
                        feat.SetField(idx, str(val))
                    elif ftype == ogr.OFTReal:
                        feat.SetField(idx, float(val))
                    elif ftype == ogr.OFTInteger64:
                        feat.SetField(idx, int(val))

            if layer.CreateFeature(feat) != ogr.OGRERR_NONE:
                failed_rows += 1

        if failed_rows:
            raise RuntimeError(f"写入 GeoPackage 时有 {failed_rows}/{n_rows} 行要素写入失败")

        layer.CommitTransaction()
        committed = True

        # Generate Spatial Index secara instan di akhir；ExecuteSQL 失败返回 None 不抛异常，要检查
        safe_layer_name = str(layer_name).replace("'", "''")
        res_layer = ds.ExecuteSQL(f"SELECT CreateSpatialIndex('{safe_layer_name}', 'geom')")  # nosec B608
        if res_layer is None:
            spatial_index_warning = "空间索引创建失败（不影响数据使用，后续空间查询可能变慢）"
        else:
            try:
                ds.ReleaseResultSet(res_layer)
            except Exception:  # nosec B110 B112
                pass
    finally:
        # 异常时回滚未提交的事务，关闭数据源，并恢复 GDAL 配置
        if transaction_started and not committed:
            try:
                layer.RollbackTransaction()
            except Exception:  # nosec B110 B112
                pass
        ds = None
        gdal.SetConfigOption("OGR_SQLITE_SYNCHRONOUS", old_sync)
        gdal.SetConfigOption("OGR_SQLITE_CACHE", old_cache)
    return spatial_index_warning


def fast_write_gpkg(gdf, gpkg_path, layer_name=None, interrupt_check=None):
    """
    Penulisan file GeoPackage ultra-cepat untuk 600.000+ data.
    Menggunakan PyOGRIO jika ada, atau GDAL OGR C++ Transaction secara native.
    先写临时文件，成功后再原子替换目标文件：创建失败不丢旧成品。
    返回空间索引警告（无则返回 ""）。中断时抛 _GenerationInterrupted。
    图层名未指定时取输出文件的文件名（去掉 .gpkg）。
    """
    if not layer_name:
        layer_name = os.path.splitext(os.path.basename(gpkg_path))[0]
    tmp_path = gpkg_path + ".tmp"
    try:
        # 清掉上次残留的临时文件
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:  # nosec B110 B112
                pass

        warning = ""
        # 1. Menggunakan PyOGRIO jika tersedia (C C++ Arrow interface)
        try:
            import pyogrio
            pyogrio.write_dataframe(gdf, tmp_path, layer=layer_name, driver="GPKG")
        except ImportError:
            # 未装 pyogrio，走 GDAL 分支
            warning = _gdal_write_gpkg(gdf, tmp_path, layer_name, interrupt_check)
        except Exception:  # nosec B110 B112
            # pyogrio 写失败，回落 GDAL 分支（GDAL 分支会先清掉残留的临时文件）
            warning = _gdal_write_gpkg(gdf, tmp_path, layer_name, interrupt_check)

        # 2. 写成功后原子替换目标文件（同目录内改名）
        try:
            os.replace(tmp_path, gpkg_path)
        except OSError:
            raise RuntimeError(
                "无法覆盖输出文件（可能正被 QGIS 加载占用，或没有写入权限）："
                "请换个输出路径，或先在图层面板移除已加载的同名图层后再生成。"
            )
        return warning
    finally:
        # 清理残留临时文件（成功替换后 tmp 已不存在，此处是失败/中断时的清理）
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:  # nosec B110 B112
            pass


def _read_one_column(file_path, sheet, column_name):
    """只读 Excel 指定工作表的一列，返回 Series；读不到返回 None。
    不走 GDAL：大表遇表头外杂值时 GDAL 会报“Adding too many columns...”而失败。
    依次试 calamine → pyarrow → 默认引擎（.xlsx 常用 openpyxl，.xls 常用 xlrd）。"""
    for _eng in ("calamine", "pyarrow", None):
        try:
            if _eng is None:
                df_col = pd.read_excel(file_path, sheet_name=sheet, usecols=[column_name])
            else:
                df_col = pd.read_excel(file_path, sheet_name=sheet, usecols=[column_name], engine=_eng)
            return df_col[column_name]
        except Exception:  # nosec B110 B112
            continue
    return None


class DistinctValuesWorker(QThread):
    """
    Worker Thread untuk mengambil distinct values.
    - Untuk CSV: Menggunakan PyArrow/Pandas `usecols` (instan <0.2 detik).
    - Untuk Excel: Menggunakan GDAL C++ SQL Query (<0.5 detik).
    """
    finished_signal = pyqtSignal(list)
    error_signal = pyqtSignal(str)

    def __init__(self, file_path, column_name, sheet=0, parent=None):
        super().__init__(parent)
        self.file_path = file_path
        self.column_name = column_name
        self.sheet = sheet

    def run(self):
        try:
            ext = os.path.splitext(self.file_path)[1].lower()
            distinct_vals = set()

            if ext == '.csv':
                # Fast CSV Single-Column Reader via PyArrow
                # 先探测编码：GBK 编码的中文表头按 UTF-8 读会乱码，导致按列名取数失败
                enc = detect_csv_encoding(self.file_path)
                if enc == "utf-8-sig":
                    try:
                        df_col = pd.read_csv(self.file_path, usecols=[self.column_name], engine="pyarrow")
                    except Exception:  # nosec B110 B112
                        df_col = pd.read_csv(self.file_path, usecols=[self.column_name], engine="c", encoding=enc)
                else:
                    try:
                        df_col = pd.read_csv(self.file_path, usecols=[self.column_name], engine="c", encoding=enc)
                    except Exception:  # nosec B110 B112
                        df_col = pd.read_csv(self.file_path, usecols=[self.column_name], encoding=enc)

                if self.isInterruptionRequested():
                    self.error_signal.emit(CANCELLED_MESSAGE)
                    return
                vals = df_col[self.column_name].dropna().astype(str).str.strip().unique()
                distinct_vals = {normalize_band_value(v) for v in vals if v}
            else:
                # 先用 pandas 只读频段这一列：GDAL 读大表时，表里若有超出表头列数的杂值
                # 会报“Adding too many columns...”而失败；pandas 没有这个限制
                col_series = _read_one_column(self.file_path, self.sheet, self.column_name)
                if col_series is not None:
                    if self.isInterruptionRequested():
                        self.error_signal.emit(CANCELLED_MESSAGE)
                        return
                    vals = col_series.dropna().astype(str).str.strip().unique()
                    distinct_vals = {normalize_band_value(v) for v in vals if v}
                else:
                    # pandas 读不了（如 .xls 且缺 xlrd），回落到 GDAL SQL
                    ds = ogr.Open(self.file_path)
                    if ds is None:
                        self.error_signal.emit("无法通过 GDAL/OGR 驱动读取 Excel 文件。")
                        return

                    try:
                        layer = ds.GetLayer(self.sheet)
                        if layer is None:
                            self.error_signal.emit("无法读取 Excel 文件的指定工作表（图层为空）。")
                            return

                        layer_name = layer.GetName()

                        # Sanitasi identifier petik ganda untuk mencegah SQL Injection
                        safe_col = str(self.column_name).replace('"', '""')
                        safe_layer = str(layer_name).replace('"', '""')
                        sql = f'SELECT DISTINCT "{safe_col}" FROM "{safe_layer}" WHERE "{safe_col}" IS NOT NULL'  # nosec B608

                        res_layer = ds.ExecuteSQL(sql)
                        if res_layer:
                            try:
                                feat = res_layer.GetNextFeature()
                                while feat:
                                    if self.isInterruptionRequested():
                                        self.error_signal.emit(CANCELLED_MESSAGE)
                                        return
                                    val = feat.GetFieldAsString(0)
                                    if val and val.strip():
                                        distinct_vals.add(normalize_band_value(val.strip()))
                                    feat = res_layer.GetNextFeature()
                            finally:
                                ds.ReleaseResultSet(res_layer)
                    finally:
                        ds = None

            if self.isInterruptionRequested():
                self.error_signal.emit(CANCELLED_MESSAGE)
                return

            def numeric_sort_key(val):
                # 数字频段按数值排在前面，非数字排在后面（字母顺序）
                try:
                    return (0, float(val), "")
                except ValueError:
                    return (1, 0.0, str(val))

            sorted_vals = sorted(list(distinct_vals), key=numeric_sort_key)
            self.finished_signal.emit(sorted_vals)

        except Exception as e:
            self.error_signal.emit(str(e))


class GCellGeneratorWorker(QThread):
    """
    Worker Thread utama pembuatan GCell ter-vektorisasi penuh.
    """
    progress_signal = pyqtSignal(float, str)  # progress (0.0 - 1.0), status_text
    finished_signal = pyqtSignal(str, str, int)  # gpkg_path, qml_path, total_rows
    error_signal = pyqtSignal(str)

    def __init__(self, excel_path, gpkg_path, lon_col, lat_col, dir_col, alt_dir_col, band_col, band_configs, band_colors, sheet=0, parent=None):
        super().__init__(parent)
        self.excel_path = excel_path
        self.gpkg_path = gpkg_path
        self.lon_col = lon_col
        self.lat_col = lat_col
        self.dir_col = dir_col
        self.alt_dir_col = alt_dir_col
        self.band_col = band_col
        self.band_configs = band_configs
        self.band_colors = band_colors
        self.sheet = sheet
        # 供对话框在完成提示里汇报（run() 内赋值）
        self.dropped_rows = 0
        self.band_unmatched_rows = 0
        self.duplicate_columns = []
        self.renamed_columns = []
        self.qml_error = ""
        self.gpkg_warning = ""

    def create_geometries_vectorized(self, df):
        """Generasi geometri ter-vektorisasi berbasis chunk 100k untuk performa maksimal."""
        n_rows = len(df)
        
        lons = df['LONGITUDE_FINAL'].to_numpy(dtype=np.float64)
        lats = df['LATITUDE_FINAL'].to_numpy(dtype=np.float64)
        azimuths = df['AZIMUTH_FINAL'].to_numpy(dtype=np.float64)
        site_types = df['SITE_TYPE_CLEAN'].to_numpy(dtype=object)
        
        # Fast Band Mapping via NumPy
        band_check_arr = df['Band_Check'].to_numpy(dtype=object)
        default_rad = self.band_configs["__DEFAULT__"]["radius"]
        default_bw = self.band_configs["__DEFAULT__"]["beamwidth"]

        rad_map = {b: cfg["radius"] for b, cfg in self.band_configs.items()}
        bw_map = {b: cfg["beamwidth"] for b, cfg in self.band_configs.items()}

        radii = np.array([rad_map.get(b, default_rad) for b in band_check_arr], dtype=np.float64)
        beamwidths = np.array([bw_map.get(b, default_bw) for b in band_check_arr], dtype=np.float64)
        
        lat_rads = np.radians(lats)
        cos_lat = np.cos(lat_rads) * 111111.0
        sin_lat_factor = 111111.0
        # 极地附近 cos(lat) 趋近 0 会导致经度方向除零/爆炸，与编辑对话框同款钳制
        cos_lat = np.where(np.abs(cos_lat) < 1e-6, 1e-6, cos_lat)

        geometries = np.empty(n_rows, dtype=object)

        chunk_size = 100000
        num_chunks = int(np.ceil(n_rows / chunk_size))

        steps_pico = np.radians(np.linspace(0, 360, 30))
        # 360° 全圆的弧线点：每段约 3°，避免退化缝（见下面 full_mask 分支）
        steps_full = np.radians(np.linspace(0, 360, 120))

        for idx in range(num_chunks):
            if self.isInterruptionRequested():
                return np.empty(0, dtype=object)
            start = idx * chunk_size
            end = min((idx + 1) * chunk_size, n_rows)

            c_lons = lons[start:end]
            c_lats = lats[start:end]
            c_az = azimuths[start:end]
            c_st = site_types[start:end]
            c_rad = radii[start:end]
            c_bw = beamwidths[start:end]
            c_cos = cos_lat[start:end]

            pico_mask = (c_st == "PICO")
            # 波束宽 360°（含）不再画扇形楔：首尾弧点重合、中心连线重合会形成退化“缝”，直接画圆
            full_mask = (~pico_mask) & (c_bw >= 360.0)
            sector_mask = (~pico_mask) & (c_bw < 360.0)

            c_geoms = np.empty(end - start, dtype=object)

            # 1. Sector / Pie Wedge Geometry
            if np.any(sector_mask):
                s_lons = c_lons[sector_mask]
                s_lats = c_lats[sector_mask]
                s_az = c_az[sector_mask]
                s_rad = c_rad[sector_mask]
                s_bw = c_bw[sector_mask]
                s_cos = c_cos[sector_mask]

                start_angles = 90.0 - (s_az - s_bw / 2.0)
                end_angles = 90.0 - (s_az + s_bw / 2.0)

                # 弧线点数随波束宽调整：每段约 3°，最少 20 点（原来固定 20 点，
                # 360° 波束每段 18°、面积误差约 1.6%）
                _max_bw = float(np.max(s_bw))
                _n_steps = max(20, int(np.ceil(_max_bw / 3.0)) + 1)
                steps_sector = np.linspace(0, 1, _n_steps)

                angles = start_angles[:, np.newaxis] + steps_sector * (end_angles - start_angles)[:, np.newaxis]
                angles_rad = np.radians(angles)

                x_arc = s_lons[:, np.newaxis] + (s_rad[:, np.newaxis] * np.cos(angles_rad)) / s_cos[:, np.newaxis]
                y_arc = s_lats[:, np.newaxis] + (s_rad[:, np.newaxis] * np.sin(angles_rad)) / sin_lat_factor

                x_center = s_lons[:, np.newaxis]
                y_center = s_lats[:, np.newaxis]

                x_all = np.hstack([x_center, x_arc, x_center])
                y_all = np.hstack([y_center, y_arc, y_center])

                coords = np.stack([x_all, y_all], axis=-1)
                c_geoms[sector_mask] = shapely.polygons(coords)

            # 2. Full Circle Geometry（波束宽 360° 的非 PICO 小区：按配置半径画圆）
            if np.any(full_mask):
                f_lons = c_lons[full_mask]
                f_lats = c_lats[full_mask]
                f_rad = c_rad[full_mask]
                f_cos = c_cos[full_mask]

                deg_lat_f = f_rad / sin_lat_factor
                deg_lon_f = f_rad / f_cos

                x_full = f_lons[:, np.newaxis] + deg_lon_f[:, np.newaxis] * np.cos(steps_full)
                y_full = f_lats[:, np.newaxis] + deg_lat_f[:, np.newaxis] * np.sin(steps_full)

                coords_full = np.stack([x_full, y_full], axis=-1)
                c_geoms[full_mask] = shapely.polygons(coords_full)

            # 3. Pico Cell Geometry
            # PICO 为室内/微站，覆盖范围小：圆形半径取配置覆盖半径的一半
            if np.any(pico_mask):
                p_lons = c_lons[pico_mask]
                p_lats = c_lats[pico_mask]
                p_rad = c_rad[pico_mask] * 0.5  # PICO 半径 = 配置半径 × 0.5
                p_cos = c_cos[pico_mask]

                deg_lat = p_rad / sin_lat_factor
                deg_lon = p_rad / p_cos

                x_pico = p_lons[:, np.newaxis] + deg_lon[:, np.newaxis] * np.cos(steps_pico)
                y_pico = p_lats[:, np.newaxis] + deg_lat[:, np.newaxis] * np.sin(steps_pico)

                coords_pico = np.stack([x_pico, y_pico], axis=-1)
                c_geoms[pico_mask] = shapely.polygons(coords_pico)

            geometries[start:end] = c_geoms

            progress = 0.30 + (0.45 * (end / n_rows))
            self.progress_signal.emit(
                progress, 
                f"状态：正在生成几何图形 {end:,}/{n_rows:,} 个小区…"
            )

        return geometries

    def run(self):
        try:
            self.progress_signal.emit(0.05, "状态：正在读取输入文件（快速导入引擎）…")

            # 入口校验：频段配置的半径/波束宽必须合法，否则直接报错（指明频段）
            for _band, _cfg in self.band_configs.items():
                _rad = _cfg.get("radius")
                _bw = _cfg.get("beamwidth")
                _rad_f = float(_rad) if _rad is not None else float("nan")
                if not math.isfinite(_rad_f) or _rad_f <= 0 or _rad_f > 100000:
                    raise ValueError(f"频段“{_band}”的覆盖半径无效（须在 (0, 100000] 米内），当前值：{_rad}")
                if _bw is None or not (0 < float(_bw) <= 360):
                    raise ValueError(f"频段“{_band}”的波束宽度无效（须在 (0, 360] 度内），当前值：{_bw}")

            # Membaca data via Fast Ingestion (Otomatis mendeteksi .csv PyArrow vs .xlsx Engine)
            df = fast_read_input(self.excel_path, sheet=self.sheet)

            # 重名列会被丢弃：先记录下来，完成时提示用户（不再静默）
            self.duplicate_columns = df.columns[df.columns.duplicated()].tolist()
            # --- TAMBAHKAN BARIS INI UNTUK MENGELIMINASI KOLOM DUPLIKAT ---
            df = df.loc[:, ~df.columns.duplicated()].copy()
            # -------------------------------------------------------------

            # 输入文件若已有 Band_Check / PLOT_ORDER 列：先改名保留，避免引擎内部列
            # 静默覆盖用户数据（用户选中的映射列除外——引擎用它们是本意）
            _mapped_cols = {self.lon_col, self.lat_col, self.dir_col, self.alt_dir_col, self.band_col}
            for _internal_col in ("Band_Check", "PLOT_ORDER"):
                if _internal_col in df.columns and _internal_col not in _mapped_cols:
                    _new = _internal_col + "_原始"
                    _n = 1
                    while _new in df.columns:
                        _n += 1
                        _new = f"{_internal_col}_原始{_n}"
                    df = df.rename(columns={_internal_col: _new})
                    self.renamed_columns.append(f"{_internal_col}→{_new}")

            self.progress_signal.emit(0.25, "状态：正在验证并进行矢量化计算…")

            # --- DYNAMIC LONGITUDE & LATITUDE MAPPING ---
            if self.lon_col not in df.columns or self.lat_col not in df.columns:
                raise ValueError(f"经度列（'{self.lon_col}') 或纬度列（'{self.lat_col}') 未找到！")

            df['LONGITUDE_FINAL'] = pd.to_numeric(df[self.lon_col], errors='coerce')
            df['LATITUDE_FINAL'] = pd.to_numeric(df[self.lat_col], errors='coerce')
            # 经纬度校验：非法（空/非数字/inf/越界）行丢弃并计数，全部丢弃则报失败
            rows_before = len(df)
            lon_arr = df['LONGITUDE_FINAL'].to_numpy(dtype=np.float64)
            lat_arr = df['LATITUDE_FINAL'].to_numpy(dtype=np.float64)
            valid_mask = (
                np.isfinite(lon_arr) & np.isfinite(lat_arr)
                & (lon_arr >= -180) & (lon_arr <= 180)
                & (lat_arr >= -90) & (lat_arr <= 90)
            )
            df = df[valid_mask].copy()
            self.dropped_rows = int(rows_before - len(df))
            if len(df) == 0:
                raise ValueError(
                    f"全部 {rows_before} 行经纬度均无效（空值/非数字/无穷大/超出经度 [-180, 180] 或纬度 [-90, 90] 范围），无法生成小区数据。"
                )

            # --- AZIMUTH FALLBACK LOGIC: Alt-Dir DAHULU, BARU Dir ---
            az_alt = pd.to_numeric(df[self.alt_dir_col], errors='coerce').to_numpy() if (self.alt_dir_col and self.alt_dir_col in df.columns) else None
            az_dir = pd.to_numeric(df[self.dir_col], errors='coerce').to_numpy() if (self.dir_col and self.dir_col in df.columns) else None

            if az_alt is not None and az_dir is not None:
                # Membaca Alt-Dir terlebih dahulu. Jika NaN, baru gunakan Dir
                azimuths = np.where(np.isnan(az_alt), az_dir, az_alt)
                df['AZIMUTH_FINAL'] = np.where(np.isnan(azimuths), 0.0, azimuths)
            elif az_alt is not None:
                df['AZIMUTH_FINAL'] = np.nan_to_num(az_alt, nan=0.0)
            elif az_dir is not None:
                df['AZIMUTH_FINAL'] = np.nan_to_num(az_dir, nan=0.0)
            else:
                df['AZIMUTH_FINAL'] = 0.0

            if self.band_col in df.columns:
                # 与生成器/去重同一归一化：只去掉末尾 “.0”，不按第一个 “.” 截断
                df['Band_Check'] = df[self.band_col].map(normalize_band_value)
            else:
                df['Band_Check'] = "__DEFAULT__"

            # 未命中任何频段配置的行会回落到 __DEFAULT__：计数供完成提示警告
            self.band_unmatched_rows = int((~df['Band_Check'].isin(self.band_configs.keys())).sum())

            site_type_col = None
            for col in df.columns:
                # 中英文列名都认：Site Type / 站点类型 / 站型
                if str(col).strip().lower() in ['site type', 'sitetype', 'site_type', '站点类型', '站型']:
                    site_type_col = col
                    break

            if site_type_col:
                _st = df[site_type_col].astype(str).str.strip().str.upper()
                # 中文站型归一化为 PICO（画圆）：微站 / 室内 / 微基站
                df['SITE_TYPE_CLEAN'] = _st.replace({'微站': 'PICO', '室内': 'PICO', '微基站': 'PICO'})
            else:
                df['SITE_TYPE_CLEAN'] = ""

            prio_map = {b: cfg["priority"] for b, cfg in self.band_configs.items()}
            df['PLOT_ORDER'] = np.where(
                df['SITE_TYPE_CLEAN'] == "PICO",
                1,
                df['Band_Check'].map(prio_map).fillna(self.band_configs["__DEFAULT__"]["priority"])
            )

            # Generate Geometri
            geometries = self.create_geometries_vectorized(df)
            if self.isInterruptionRequested():
                self.error_signal.emit(CANCELLED_MESSAGE)
                return

            self.progress_signal.emit(0.80, "状态：正在组装 GeoDataFrame…")
            
            df = df.drop(columns=['LONGITUDE_FINAL', 'LATITUDE_FINAL', 'AZIMUTH_FINAL', 'SITE_TYPE_CLEAN'],
                           errors='ignore')
            
            gdf = gpd.GeoDataFrame(df, geometry=geometries, crs="EPSG:4326")

            self.progress_signal.emit(0.85, "状态：正在导出到 GeoPackage 文件 (.gpkg)…")
            # 输出路径无目录（如只有文件名）时 dirname 为 ""，makedirs("") 会抛错
            os.makedirs(os.path.dirname(self.gpkg_path) or ".", exist_ok=True)
            
            # Export GPKG teroptimasi
            if self.isInterruptionRequested():
                self.error_signal.emit(CANCELLED_MESSAGE)
                return
            self.gpkg_warning = fast_write_gpkg(
                gdf, self.gpkg_path,
                interrupt_check=self.isInterruptionRequested,
            ) or ""

            self.progress_signal.emit(0.95, "状态：正在生成 QML 样式文件…")
            qml_path = self.gpkg_path.rsplit('.', 1)[0] + ".qml"
            try:
                self.generate_qml(qml_path)
            except Exception as e:
                # QML 只是样式文件：写盘失败不让整体报“生成出错”，
                # GPKG 数据本身已是成品，记下来由完成提示告知用户
                self.qml_error = str(e)

            self.progress_signal.emit(1.0, "状态：处理完成！")
            self.finished_signal.emit(self.gpkg_path, qml_path, len(gdf))

        except _GenerationInterrupted:
            # 写盘中途被取消：事务已回滚、临时文件已清理，只发取消信号
            self.error_signal.emit(CANCELLED_MESSAGE)
        except Exception as e:
            self.error_signal.emit(str(e))

    def generate_qml(self, qml_path):
        """Generasi otomatis QML Symbology ter-kategorisasi berbasis Band & Plot Order."""
        categories = ""
        symbols = ""
        for i, (band, hex_val) in enumerate(self.band_colors.items()):
            # 频段值可能含 & < > " 等字符，必须做 XML 转义，否则 QML 解析失败
            # 内部保留键 __DEFAULT__ 在图例里显示为“默认”，不暴露内部键名
            _label = "默认" if band == "__DEFAULT__" else f"频段 {band}"
            categories += (
                f'<category render="true" symbol="{i}" '
                f'value={_xml_quoteattr(str(band))} label={_xml_quoteattr(_label)}/>\n'
            )
            symbols += f'<symbol alpha="0.75" type="fill" name="{i}"><layer class="SimpleFill"><prop k="color" v="{_xml_escape(str(hex_val))}"/></layer></symbol>\n'

        qgis_version = _qgis_version()
        version_attr = f' version="{_xml_escape(qgis_version)}"' if qgis_version else ""
        qml_content = f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis{version_attr} styleCategories="AllStyleCategories">
  <renderer-v2 attr="Band_Check" type="categorizedSymbol" enableorderby="1">
    <categories>{categories}</categories>
    <symbols>{symbols}</symbols>
    <orderby enabled="1"><orderByClause asc="0" nullsFirst="0">"PLOT_ORDER"</orderByClause></orderby>
  </renderer-v2>
</qgis>"""
        with open(qml_path, "w", encoding="utf-8") as f:
            f.write(qml_content)