# -*- coding: utf-8 -*-
"""
FG CAD Studio - 標高取得（GeoTIFF 等のラスタ / 国土地理院 標高タイル）
"""
import math
import os

from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QImage
from qgis.PyQt.QtNetwork import QNetworkRequest
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject, QgsPointXY,
                       QgsNetworkAccessManager, QgsRasterLayer)

GSI_URL = "https://cyberjapandata.gsi.go.jp/xyz/{t}/{z}/{x}/{y}.png"
# 精度の高い順（ある所は高精度を使う）
GSI_SOURCES = [("dem1a_png", 17, "DEM1A"), ("dem5a_png", 15, "DEM5A"), ("dem5b_png", 15, "DEM5B"),
               ("dem5c_png", 15, "DEM5C"), ("dem_png", 14, "DEM10B")]


def gsi_pixel_to_height(r, g, b):
    """地理院 標高PNG の RGB → 標高(m)。無効値は None"""
    x = (r << 16) + (g << 8) + b
    if x == 8388608:  # 2^23
        return None
    if x < 8388608:
        return x * 0.01
    return (x - 16777216) * 0.01


def lonlat_to_tile(lon, lat, z):
    n = 2 ** z
    xt = (lon + 180.0) / 360.0 * n
    lr = math.radians(lat)
    yt = (1.0 - math.log(math.tan(lr) + 1.0 / math.cos(lr)) / math.pi) / 2.0 * n
    return xt, yt


class GsiDem(object):
    def __init__(self, cache_dir=None, sources=None):
        self.cache = {}
        self.cache_dir = cache_dir
        self.sources = sources or GSI_SOURCES
        self.failed = set()
        self.used = {}
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)

    def _tile(self, t, z, x, y):
        key = (t, z, x, y)
        if key in self.cache:
            return self.cache[key]
        img = None
        path = os.path.join(self.cache_dir, t, str(z), str(x), "%d.png" % y) if self.cache_dir else None
        if path and os.path.exists(path):
            img = QImage(path)
            if img.isNull():
                img = None
        if img is None and key not in self.failed:
            url = GSI_URL.format(t=t, z=z, x=x, y=y)
            req = QNetworkRequest(QUrl(url))
            rep = QgsNetworkAccessManager.instance().blockingGet(req)
            data = bytes(rep.content())
            if rep.error() == 0 and data:
                img = QImage.fromData(data, "PNG")
                if img.isNull():
                    img = None
                elif path:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "wb") as f:
                        f.write(data)
            else:
                self.failed.add(key)
        self.cache[key] = img
        return img

    @staticmethod
    def _px(img, x, y):
        c = img.pixel(x, y)
        if (c >> 24) & 255 == 0:
            return None
        return gsi_pixel_to_height((c >> 16) & 255, (c >> 8) & 255, c & 255)

    def z_lonlat(self, lon, lat):
        for t, z, name in self.sources:
            xt, yt = lonlat_to_tile(lon, lat, z)
            tx, ty = int(xt), int(yt)
            img = self._tile(t, z, tx, ty)
            if img is None:
                continue
            fx = (xt - tx) * 256 - 0.5
            fy = (yt - ty) * 256 - 0.5
            i0, j0 = int(math.floor(fx)), int(math.floor(fy))
            h = None
            if 0 <= i0 < 255 and 0 <= j0 < 255:
                vs = [self._px(img, i0 + di, j0 + dj) for dj in (0, 1) for di in (0, 1)]
                if None not in vs:
                    u, v = fx - i0, fy - j0
                    h = (vs[0] * (1 - u) + vs[1] * u) * (1 - v) + (vs[2] * (1 - u) + vs[3] * u) * v
            if h is None:
                h = self._px(img, min(255, max(0, int((xt - tx) * 256))), min(255, max(0, int((yt - ty) * 256))))
            if h is not None:
                self.used[name] = self.used.get(name, 0) + 1
                return h
        return None


class DemSampler(object):
    """source: QgsRasterLayer or 'gsi'。z(x, y) は crs（既定: プロジェクトCRS）の座標で受ける"""

    def __init__(self, source, crs=None, band=1, cache_dir=None):
        self.source = source
        self.crs = crs or QgsProject.instance().crs()
        self.band = band
        if source == "gsi":
            self.gsi = GsiDem(cache_dir)
            self.tr = QgsCoordinateTransform(self.crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        else:
            self.gsi = None
            self.prov = source.dataProvider()
            self.tr = None
            if source.crs().isValid() and self.crs.isValid() and source.crs() != self.crs:
                self.tr = QgsCoordinateTransform(self.crs, source.crs(), QgsProject.instance())
            self.nodata = self.prov.sourceNoDataValue(band) if self.prov.sourceHasNoDataValue(band) else None
            ext = self.prov.extent()
            w, h = max(1, self.prov.xSize()), max(1, self.prov.ySize())
            self.x0, self.y1 = ext.xMinimum(), ext.yMaximum()
            self.rx, self.ry = ext.width() / w, ext.height() / h
            self.bilinear = self.prov.xSize() > 0 and self.prov.ySize() > 0

    def name(self):
        return "地理院標高タイル" if self.gsi else self.source.name()

    def z(self, x, y):
        p = QgsPointXY(x, y)
        if self.tr:
            try:
                p = self.tr.transform(p)
            except Exception:
                return None
        if self.gsi:
            return self.gsi.z_lonlat(p.x(), p.y())
        if self.bilinear and self.rx > 0 and self.ry > 0:
            # セル中心の4点から双一次補間（断面が階段状にならないように）
            fx = (p.x() - self.x0) / self.rx - 0.5
            fy = (self.y1 - p.y()) / self.ry - 0.5
            i0, j0 = int(math.floor(fx)), int(math.floor(fy))
            tx, ty = fx - i0, fy - j0
            vals = []
            for dj in (0, 1):
                for di in (0, 1):
                    cx = self.x0 + (i0 + di + 0.5) * self.rx
                    cy = self.y1 - (j0 + dj + 0.5) * self.ry
                    vals.append(self._cell(QgsPointXY(cx, cy)))
            if None not in vals:
                a = vals[0] * (1 - tx) + vals[1] * tx
                b = vals[2] * (1 - tx) + vals[3] * tx
                return a * (1 - ty) + b * ty
        return self._cell(p)

    def _cell(self, p):
        v, ok = self.prov.sample(p, self.band)
        if not ok or v is None or (isinstance(v, float) and math.isnan(v)):
            return None
        if self.nodata is not None and abs(v - self.nodata) < 1e-9:
            return None
        return float(v)

    def profile(self, pts, step):
        """折線に沿って step 間隔で標高 → [(追加距離, x, y, z)]"""
        from .core import geom as G
        out = []
        L = G.poly_length(pts)
        n = max(1, int(math.ceil(L / step)))
        cum = G.cumulative(pts)
        ss = sorted(set([L * i / n for i in range(n + 1)] + cum))
        for s in ss:
            p, _ = G.point_at(pts, s)
            out.append((s, p[0], p[1], self.z(p[0], p[1])))
        return out
