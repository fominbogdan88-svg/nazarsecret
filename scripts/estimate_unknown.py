#!/usr/bin/env python3
"""Make explicitly speculative floor estimates for unknown OSM footprints.

Uses only documented *floor counts* from building-heights.csv as neighbours;
never feeds estimates back into the reference set or infers floors from height.
Run after generating the documented-height report and before building the world.
"""
import csv, math, statistics, sys, xml.etree.ElementTree as ET
from pathlib import Path

osm = Path(sys.argv[1] if len(sys.argv) > 1 else 'google_drive/map.osm')
with open('unknown-buildings.csv', encoding='utf-8-sig', newline='') as f:
    unknown = list(csv.DictReader(f))
with open('building-heights.csv', encoding='utf-8-sig', newline='') as f:
    reference = {r['osm_way_id']: r for r in csv.DictReader(f)
                 if r['source'] in ('levels', 'directory') and r['modeled_floors']}
root = ET.parse(osm).getroot()
# Local metric projection; sufficient for approximate footprint areas/distances.
lat0, lon0 = 53.7572965, 87.1201887
mx, my = 111320 * math.cos(math.radians(lat0)), 111320
nodes = {n.get('id'): ((float(n.get('lon'))-lon0)*mx, (float(n.get('lat'))-lat0)*my) for n in root.iter('node')}
needed = set(reference) | {r['osm_way_id'] for r in unknown}
geom = {}
for w in root.iter('way'):
    ident = w.get('id')
    if ident not in needed: continue
    pts = [nodes.get(n.get('ref')) for n in w.findall('nd')]
    if len(pts) < 4 or None in pts: continue
    cross = [x1*y2-x2*y1 for (x1,y1),(x2,y2) in zip(pts,pts[1:])]
    twice = sum(cross)
    if abs(twice) < 1e-6: continue
    x = sum((a[0]+b[0])*c for a,b,c in zip(pts,pts[1:],cross))/(3*twice)
    y = sum((a[1]+b[1])*c for a,b,c in zip(pts,pts[1:],cross))/(3*twice)
    tags = {t.get('k'):t.get('v') for t in w.findall('tag')}
    geom[ident] = (x,y,abs(twice)/2,tags.get('building',''))
known = [(ident, geom[ident], int(float(r['modeled_floors']))) for ident,r in reference.items() if ident in geom]
assert len(known)>0
out=[]
for row in unknown:
    ident=row['osm_way_id']
    if ident not in geom: raise ValueError(f'No usable geometry for {ident}')
    x,y,area,typ=geom[ident]
    # Avoid very different footprints where enough comparables exist. Adjacent
    # polygons may be wings, so no neighbour is treated as identification.
    near=sorted((math.hypot(x-g[0],y-g[1]),i,f) for i,g,f in known if math.hypot(x-g[0],y-g[1]) <= 200 and 0.4 <= g[2]/area <= 2.5)
    candidates=near[:7]
    if len(candidates)<3:
        candidates=sorted((math.hypot(x-g[0],y-g[1]),i,f) for i,g,f in known if math.hypot(x-g[0],y-g[1])<=200)[:7]
    local=round(statistics.median(c[2] for c in candidates)) if candidates else 3
    # Area is only a weak clue; cap rather than assert a measured storey count.
    if typ in ('garage','garages','shed','service','hut','transformer_tower') or area < 60: floors=1; rule='малый/хозяйственный контур: 1 этаж'
    elif area < 150: floors=min(local,2); rule='площадь 60–150 м²: не выше 2 этажей'
    elif area < 300: floors=min(local,3); rule='площадь 150–300 м²: не выше 3 этажей'
    else: floors=min(local,9); rule='площадь от 300 м²: не выше 9 этажей'
    spacing=4 if row['street'].strip().casefold() in ('проспект металлургов','металлургов проспект') else 3
    out.append({**row,'area_m2':str(round(area)), 'neighbor_count':str(len(candidates)), 'neighbor_median_floors':str(local) if candidates else '', 'neighbor_way_ids':';'.join(c[1] for c in candidates), 'estimated_floors':str(floors),'estimated_height_blocks':str(floors*spacing),'rule':rule,'confidence':'очень низкая'})
fields=list(out[0]);
with open('data/estimated_unknown.csv','w',encoding='utf-8-sig',newline='') as f:
    w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(out)
with open('unknown-buildings.md','w',encoding='utf-8') as f:
    f.write('# Контуры без подтверждённых размеров: приблизительные оценки\n\n')
    f.write(f'Всего **{len(out)} контуров**. Адреса и названия — из OSM; пустой адрес не означает его отсутствия. Несколько контуров могут относиться к одному адресу. Координаты — центроиды контуров.\n\n')
    f.write('**Этажи и высота ниже — грубая условная модель, не найденные сведения и не замеры.** Оценка основана на медиане до семи ближайших контуров с известной этажностью в радиусе 200 м и ограничена по площади или типу контура. Если соседей нет, взяты 3 этажа до ограничения. Маленькие контуры и хозяйственные постройки приняты одноэтажными. Реальная высота может сильно отличаться; площадь сама по себе не определяет этажность. Шаг — 3 блока на этаж, на проспекте Металлургов 4. Соседние корпуса не отождествляются. Подробности и идентификаторы соседей — в `data/estimated_unknown.csv`.\n\n')
    f.write('| Улица | Номер | Название | Координаты | OSM way | Площадь, м² | Оценка этажей | Оценка высоты, блоков |\n|---|---|---|---|---|---:|---:|---:|\n')
    for r in out:
        esc=lambda s: (s or '—').replace('|','\\|').replace('\n',' ')
        f.write(f"| {esc(r['street'])} | {esc(r['house_number'])} | {esc(r['name'])} | {r['latitude']}, {r['longitude']} | [{r['osm_way_id']}]({r['osm_url']}) | {r['area_m2']} | {r['estimated_floors']} | {r['estimated_height_blocks']} |\n")
print(f'Estimated {len(out)} unknown footprints; {len(known)} documented-floor references')
