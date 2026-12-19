# -*- coding: utf-8 -*-
"""Перегородки Сити Молла из планов 2ГИС (image-5..image-9 = этажи 0..4).

Планы привязаны к миру гомографией (по углам контура OSM way 257602883
на схеме подземного уровня) и сдвигами сопоставления (FFT-корреляция
уличного фона). Стены извлекаются как границы зон + тонкие линии,
мелкие компоненты отбрасываются. Результат — data/mall_walls_{0..4}.png
(ч/б, белым — стены), в bbox контура; читается build_world.py.

Запуск:  .venv/bin/python scripts/mall_walls_from_plans.py /tmp/arena-coding-uploads
"""
import sys, math, json
from collections import deque
import numpy as np
from PIL import Image, ImageFilter, ImageDraw

# мировая система (как в build_world.py)
OFFSET_X, OFFSET_Z, S = 1536, 832, 3.0
LAT0, LON0 = 53.7572965, 87.1201887
M_LAT = 111320.0
M_LON = 111320.0 * math.cos(math.radians(LAT0))
def point(lat, lon):
    return (OFFSET_X + 116 * S + (lon - LON0) * M_LON,
            OFFSET_Z + 270 * S + (LAT0 - lat) * M_LAT)

# контур Сити Молла (OSM way 257602883, 32 вершины) из map.osm
import xml.etree.ElementTree as ET
def load_poly(map_path):
    tree = ET.parse(map_path); root = tree.getroot()
    nodes = {n.get('id'): (float(n.get('lat')), float(n.get('lon'))) for n in root.findall('node')}
    for w in root.findall('way'):
        if w.get('id') == '257602883':
            return [point(*nodes[nd.get('ref')]) for nd in w.findall('nd') if nd.get('ref') in nodes]
    raise SystemExit('way 257602883 не найден')

# гомография мир -> пиксели image-5 (8-точечный геометрический фит,
# остаток ≤ 33 px на опорных углах контура)
H5 = np.array([
 [-1.86435469e+00, -5.74403835e-02,  5.51595216e+03],
 [ 7.94042952e-02, -2.54323629e+00,  3.26553570e+03],
 [-1.47776596e-04, -7.22656997e-04,  1.00000000e+00]])

# сдвиги image-5 -> image-k (FFT по уличному фону; масштаб 1.00)
ALIGN = {5: (0, 0), 6: (49, -1), 7: (69, 0), 8: (33, -3), 9: (29, 12)}

def fill_holes(m):
    h, w = m.shape
    bg = np.zeros_like(m); q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if not m[y, x] and not bg[y, x]: bg[y, x] = True; q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if not m[y, x] and not bg[y, x]: bg[y, x] = True; q.append((y, x))
    while q:
        y, x = q.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and not m[ny, nx] and not bg[ny, nx]:
                bg[ny, nx] = True; q.append((ny, nx))
    return ~bg

def dil(m, k=1):
    y = m.copy()
    for _ in range(k):
        y2 = y.copy()
        y2[1:, :] |= y[:-1, :]; y2[:-1, :] |= y[1:, :]
        y2[:, 1:] |= y[:, :-1]; y2[:, :-1] |= y[:, 1:]
        y = y2
    return y

def comps_filter(m, minsz):
    h, w = m.shape; lab = np.zeros((h, w), np.int32); cur = 0
    for y in range(h):
        for x in range(w):
            if m[y, x] and lab[y, x] == 0:
                cur += 1; q = deque([(y, x)]); lab[y, x] = cur; cells = [(y, x)]
                while q:
                    cy, cx = q.popleft()
                    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < h and 0 <= nx < w and m[ny, nx] and lab[ny, nx] == 0:
                            lab[ny, nx] = cur; q.append((ny, nx)); cells.append((ny, nx))
                if len(cells) < minsz:
                    for cy, cx in cells: m[cy, cx] = False
    return m

def extract_walls(path):
    g = Image.open(path).convert('L')
    a = np.asarray(g).astype(float)
    rgb = np.asarray(Image.open(path).convert('RGB')).astype(int)
    R, G, B = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    bright = (R + G + B) / 3
    sat = rgb.max(2) - rgb.min(2)
    mx = np.asarray(g.filter(ImageFilter.MaxFilter(9))).astype(float)
    mn = np.asarray(g.filter(ImageFilter.MinFilter(7))).astype(float)
    # A: границы цветных зон помещений
    unit = (((B - R > 15) & (bright > 195)) |
            ((R - B > 15) & (R > 200) & (G < 215)) |
            ((R > 200) & (G > 110) & (G < 200) & (B < 130)) |
            ((R - G > 25) & (sat < 80) & (bright > 170) & (bright < 240) & (R >= B)))
    unit_f = fill_holes(unit)
    unit_b = dil(unit_f) & ~unit_f
    # B: тёмные серые линии (стены/чертёж)
    darkline = ((mx - a) > 12) & (sat < 32) & (bright > 150) & (bright < 238)
    # C: светлые линии по серому фону (цоколь, техзоны)
    lightline = ((a - mn) > 9) & (rgb.min(2) > 232)
    walls = unit_b | darkline | lightline
    return dil(comps_filter(walls, 45), 1)

def main(src_dir):
    poly = load_poly('google_drive/map.osm')
    H5m = H5
    # bbox — по растрированному контуру, ровно как mall_fp в build_world.py
    W = H = 4096
    fp_full = Image.new('L', (W, H), 0)
    ImageDraw.Draw(fp_full).polygon(poly, fill=1)
    fp_full = np.asarray(fp_full, dtype=bool)
    fy, fx = np.where(fp_full)
    x0, x1 = int(fx.min()), int(fx.max()) + 1
    z0, z1 = int(fy.min()), int(fy.max()) + 1
    fp = fp_full[z0:z1, x0:x1]
    fp_in = dil(fp, 3)   # с запасом, чтобы поймать периметр
    XX, ZZ = np.meshgrid(np.arange(x0, x1), np.arange(z0, z1))
    P = np.stack([XX.ravel(), ZZ.ravel(), np.ones(XX.size)], 1) @ H5m.T
    x5 = P[:, 0] / P[:, 2]; y5 = P[:, 1] / P[:, 2]
    for k in range(5, 10):
        dx, dy = ALIGN[k]
        mk = extract_walls(f'{src_dir}/image-{k}.png')
        xk = np.round(x5 - dx).astype(int); yk = np.round(y5 - dy).astype(int)
        h, w = mk.shape
        ok = (xk >= 0) & (xk < w) & (yk >= 0) & (yk < h)
        v = np.zeros(XX.size, bool)
        v[ok] = mk[yk[ok], xk[ok]]
        wm = v.reshape(ZZ.shape) & fp_in
        img = np.zeros(wm.shape, np.uint8); img[wm] = 255
        out = f'data/mall_walls_{k-5}.png'
        Image.fromarray(img).save(out)
        print(out, 'стен px:', int(wm.sum()))

if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '/tmp/arena-coding-uploads')
