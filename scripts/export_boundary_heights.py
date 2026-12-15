#!/usr/bin/env python3
"""Join the saved boundary list to the local OSM snapshot and world report.

No network requests: results are as current as the provided extract and research.
"""
import csv
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from pathlib import Path

listing = Path('адреса-без-высоты-новая-граница.txt')
extract = Path('google_drive/map.osm')
report = Path('building-heights.csv')
output = Path('высота-и-этажность-новая-граница.csv')
ids = list(dict.fromkeys(re.findall(r'OSM\s+(\d+)', listing.read_text(encoding='utf-8'))))
if not ids:
    raise SystemExit('В списке не найдены идентификаторы OSM')
wanted = set(ids)
tags_by_id = {}
for _, elem in ET.iterparse(extract, events=('end',)):
    if elem.tag in ('way', 'relation'):
        if elem.tag == 'way' and elem.get('id') in wanted:
            tags_by_id[elem.get('id')] = {t.get('k'): t.get('v') for t in elem.findall('tag')}
        elem.clear()
    elif elem.tag == 'node':
        elem.clear()
with report.open(encoding='utf-8-sig', newline='') as f:
    modeled = {row['osm_way_id']: row for row in csv.DictReader(f)}
with Path('data/boundary_web_research.csv').open(encoding='utf-8-sig', newline='') as f:
    researched = {row['osm_way_id']: row for row in csv.DictReader(f)}


def number(value, units=''):
    """Only accept unambiguous non-negative decimal values, not ranges."""
    match = re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*' + units + r'\s*', value or '', re.I)
    if not match:
        return None
    try:
        result = Decimal(match.group(1).replace(',', '.'))
        return result if result > 0 else None
    except InvalidOperation:
        return None

fields = ['osm_way_id', 'улица_osm', 'номер_osm', 'название_osm',
          'osm_этажи_как_записано', 'osm_высота_как_записано',
          'этажи_по_источнику', 'источник_этажности', 'найденная_высота_м',
          'высота_оценка_м_3_на_этаж', 'этажи_в_модели', 'высота_модели_блоки',
          'источник_модели', 'ссылка_источника', 'примечание']
rows = []
for osm_id in ids:
    tags = tags_by_id.get(osm_id)
    m = modeled.get(osm_id, {})
    note = []
    if tags is None:
        tags = {}
        note.append('Контур way отсутствует в локальной выгрузке OSM')
    levels_raw = tags.get('building:levels', '')
    height_raw = tags.get('height', '')
    levels = number(levels_raw)
    height = number(height_raw, r'(?:m|м)?')
    if levels_raw and levels is None:
        note.append('Неоднозначный тег этажности; требуется проверка')
    if height_raw and height is None:
        note.append('Неоднозначный тег высоты; требуется проверка')
    levels_source = 'OSM building:levels (не проверено отдельно)' if levels is not None else ''
    # The generator marks a directory match only after checking the address;
    # modeled estimated floor counts are explicitly not evidence of floor count.
    if levels is None and m.get('source') == 'directory' and m.get('modeled_floors'):
        levels = number(m['modeled_floors'])
        levels_source = 'внешний источник, сопоставление в модели'
    external = researched.get(osm_id, {})
    external_url = ''
    if (levels is None and external and external['street'] == tags.get('addr:street', '')
            and external['house_number'].casefold() == tags.get('addr:housenumber', '').casefold()):
        levels = number(external['floors'])
        levels_source = 'найдено в интернете; привязка по адресу предварительная'
        external_url = external['source_url']
        note.append(external['matching_note'])
    if m.get('source') == 'estimated':
        note.append('Этажность модели приблизительная, не подтверждена')
    if not m:
        note.append('Контур не найден в отчёте модели')
    rows.append({
        'osm_way_id': osm_id, 'улица_osm': tags.get('addr:street', ''),
        'номер_osm': tags.get('addr:housenumber', ''), 'название_osm': tags.get('name', ''),
        'osm_этажи_как_записано': levels_raw, 'osm_высота_как_записано': height_raw,
        'этажи_по_источнику': str(levels) if levels is not None else '',
        'источник_этажности': levels_source,
        'найденная_высота_м': str(height) if height is not None else '',
        'высота_оценка_м_3_на_этаж': str(levels * 3) if height is None and levels is not None else '',
        'этажи_в_модели': m.get('modeled_floors', ''),
        'высота_модели_блоки': m.get('built_height_blocks', ''),
        'источник_модели': m.get('source', ''),
        'ссылка_источника': external_url or m.get('source_url', ''), 'примечание': '; '.join(note),
    })
with output.open('w', encoding='utf-8-sig', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=fields, delimiter=';', lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
print(f'{output}: {len(rows)} контуров; без найденной этажности: '
      f'{sum(not r["этажи_по_источнику"] for r in rows)}; '
      f'без найденной высоты: {sum(not r["найденная_высота_м"] for r in rows)}; '
      f'нет в OSM: {sum(i not in tags_by_id for i in ids)}')
