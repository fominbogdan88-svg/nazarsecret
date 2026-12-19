#!/usr/bin/env python3
"""Fetch fresh way tags for IDs in the approximate-boundary list via Overpass."""
import csv
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

INPUT = Path('адреса-без-высоты-новая-граница.txt')
OUTPUT = Path('overpass-высоты-новая-граница.csv')
API = 'https://overpass-api.de/api/interpreter'
CHUNK = 100


def number(value, unit=''):
    # Do not silently treat ranges, multiple values or non-metric units as exact.
    m = re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*' + unit + r'\s*', value or '', re.I)
    return float(m.group(1).replace(',', '.')) if m and float(m.group(1).replace(',', '.')) > 0 else None


def fetch(ids):
    # Our boundary list contains OSM ways, not untyped IDs: a relation with the
    # same number would be a different OSM object and must not replace the way.
    query = '[out:json][timeout:180];(' + ''.join(f'way({i});' for i in ids) + ');out tags;'
    req = urllib.request.Request(API, data=urllib.parse.urlencode({'data': query}).encode(), headers={'User-Agent': 'Novokuznetsk-boundary-research/1.0'})
    with urllib.request.urlopen(req, timeout=240) as response:
        payload = json.load(response)
    if 'remark' in payload:
        raise RuntimeError('Overpass returned an incomplete result: ' + payload['remark'])
    return payload['elements']


def main():
    ids = sorted(set(re.findall(r'OSM\s+(\d+)', INPUT.read_text(encoding='utf-8'))), key=int)
    if not ids:
        raise ValueError('В исходном списке не найдено ни одного OSM ID')
    found = {}
    for offset in range(0, len(ids), CHUNK):
        chunk = ids[offset:offset + CHUNK]
        print(f'Запрос {offset + 1}–{offset + len(chunk)} из {len(ids)}', flush=True)
        for element in fetch(chunk):
            if element.get('type') == 'way':
                found[str(element['id'])] = element.get('tags', {})
        if offset + CHUNK < len(ids):
            time.sleep(2)
    rows = []
    for osm_id in ids:
        tags = found.get(osm_id, {})
        lv_raw = tags.get('building:levels', '')
        ht_raw = tags.get('height', '')
        levels = number(lv_raw)
        height = number(ht_raw, r'(?:m|м)?')
        if osm_id not in found:
            source = 'way не найден в ответе Overpass'
        elif height is not None:
            source = 'OSM height; не проверено независимо'
        elif levels is not None:
            source = 'оценка: этажи × 3 м'
        else:
            source = 'нет однозначных данных'
        rows.append({'osm_id': osm_id, 'тип': 'way', 'этажность_тег': lv_raw,
                     'этажность': levels if levels is not None else '',
                     'высота_тег': ht_raw,
                     'высота_м': height if height is not None else round(levels * 3, 1) if levels is not None else '',
                     'источник_высоты': source,
                     'адрес_OSM': ', '.join(filter(None, [tags.get('addr:street', ''), tags.get('addr:housenumber', '')])),
                     'название': tags.get('name', '')})
    # Write only after every batch succeeds so a network error cannot masquerade
    # as a complete, fresh report.
    with OUTPUT.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), delimiter=';', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    print(f'Готово: {OUTPUT}; без однозначных данных: {sum(r["источник_высоты"] in ("нет однозначных данных", "way не найден в ответе Overpass") for r in rows)} из {len(rows)}')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'Ошибка получения Overpass; отчёт не обновлён: {exc}', file=sys.stderr)
        sys.exit(1)
