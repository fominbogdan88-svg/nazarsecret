#!/usr/bin/env python3
"""Проверка этажности оставшихся контуров: поиск -> страница -> дословная цитата.

Повторяет правила ручной проверки:
  * значение принимается ТОЛЬКО если цитата дословно есть на странице
    и в самой цитате есть число этажей;
  * «этаж, на котором находится организация» («офис на 5 этаже»,
    «5 этаж; кабинет», «Позвонить ... 2 этаж») — не считается этажностью;
  * диапазоны («1-5 этажей», «от 4 до 26») отбрасываются;
  * страница должна подтверждать Новокузнецк и адрес здания;
  * при капче остановка, без обхода.

Результат — data/floor_candidates.csv: его отдаём агенту на ручную проверку
(колонка «цитата»), после чего подтверждённые строки вливаются в
data/boundary_web_research.csv и выполняется экспорт.

Использование:
  python3 scripts/verify_floors.py             # живой прогон по остатку
  python3 scripts/verify_floors.py --selftest  # проверка правил без сети
  python3 scripts/verify_floors.py --limit 10
  python3 scripts/verify_floors.py --apply     # влить status=confirmed в research CSV

Зависимости: только стандартная библиотека. Необязательно:
  ANTHROPIC_API_KEY + флаг --llm — отбор ссылок и извлечение через LLM.
"""
import argparse
import csv
import html
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INPUT_CSV = ROOT / 'высота-и-этажность-новая-граница.csv'
RESEARCH_CSV = ROOT / 'data' / 'boundary_web_research.csv'
OUTPUT_CSV = ROOT / 'data' / 'floor_candidates.csv'
CACHE_DIR = ROOT / 'cache' / 'floor_verify'
SEARCH_URL = 'https://html.duckduckgo.com/html/?q={q}'
CITY = 'Новокузнецк'
MAX_PAGES_PER_BUILDING = 3
PAGE_TEXT_LIMIT = 20000
DELAY = (3.0, 6.0)
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')

TYPE_WORDS = {'улица', 'проспект', 'проезд', 'переулок', 'бульвар', 'шоссе',
              'аллея', 'площадь', 'набережная', 'пр-кт', 'пр-д', 'ул', 'пр'}

ORG_MARKERS = ('офис', 'кабинет', 'помещени', 'зал ', 'стойк', 'регистрат',
               'приемн', 'этаж;', 'подъезд')

SPELLED = {
    'одно': 1, 'двух': 2, 'двух': 2, 'трех': 3, 'трёх': 3, 'четырех': 4,
    'четырёх': 4, 'пяти': 5, 'шести': 6, 'семи': 7, 'восьми': 8,
    'девяти': 9, 'десяти': 10, 'одиннадцати': 11, 'двенадцати': 12,
}

NUM_PATTERNS = [
    # «Количество этажей: 5», «этажей — 5», «Этажность 5»
    (re.compile(r'(?:[Кк]оличество\s+)?этаж(?:ей|а|ов)?\s*[:=–—-]\s*(\d{1,2})\b'), 'high', 'single'),
    (re.compile(r'этажност[ьи]\s*[:=–—-]?\s*(\d{1,2})\b'), 'high', 'single'),
    # «5-этажный», «5-этажное здание»
    (re.compile(r'\b(\d{1,2})\s*[-–]?\s*этажн\w*'), 'high', 'single'),
    # словесная высота: «пятиэтажный», «девятиэтажный»
    (re.compile(r'\b(' + '|'.join(SPELLED) + r')этажн\w*'), 'high', 'spelled'),
    # «5 этажей», «6 этажа»
    (re.compile(r'\b(\d{1,2})\s+этаж(?:ей|а|ов)\b'), 'medium', 'single'),
    # «этаж 3 из 5», «3/5 этаж» -> общее число = знаменатель
    (re.compile(r'этаж\w*\s+(\d{1,2})\s+из\s+(\d{1,2})'), 'medium', 'pair'),
    (re.compile(r'\b(\d{1,2})\s*/\s*(\d{1,2})\s*этаж'), 'medium', 'pair'),
]

REJECT_TEXT = (
    re.compile(r'на\s+\d{1,2}\s*[-–]?\s*этаже'),      # «на 5 этаже»
    re.compile(r'\d{1,2}\s*[–—-]\s*\d{1,2}\s*этаж'),  # диапазон «1-5 этажей»
    re.compile(r'от\s+\d{1,2}\s+до\s+\d{1,2}\s+этаж'),
    re.compile(r'\d{1,2}\s+из\s+\d{1,2}\s+этаж\w*\s*;\s*\d'),  # «2 из 5 этаж; 5 квартир»-списки
)


class CaptchaError(Exception):
    pass


def norm_ws(s: str) -> str:
    return re.sub(r'\s+', ' ', s).strip()


def street_aliases(street: str):
    words = [w for w in re.split(r'[\s,]+', street) if w and w.lower() not in TYPE_WORDS]
    return words or [street]


def parse_unknowns():
    rows = []
    with INPUT_CSV.open(encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f, delimiter=';'):
            if r['этажи_по_источнику']:
                continue
            rows.append({
                'osm_id': r['osm_way_id'],
                'street': r['улица_osm'],
                'number': r['номер_osm'],
                'name': r['название_osm'],
            })
    return rows


def describe(b):
    s = f"{CITY}, {b['street'] or 'улица не указана'}, {b['number'] or 'без номера'}"
    if b['name']:
        s += f" ({b['name']})"
    return s


def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={'User-Agent': UA,
                                               'Accept-Language': 'ru-RU,ru;q=0.9'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode('utf-8', 'ignore')


def strip_tags(page_html):
    class TextOnly(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []
            self.skip = 0

        def handle_starttag(self, tag, attrs):
            if tag in ('script', 'style'):
                self.skip += 1

        def handle_endtag(self, tag):
            if tag in ('script', 'style') and self.skip:
                self.skip -= 1

        def handle_data(self, data):
            if not self.skip:
                self.parts.append(data)

    p = TextOnly()
    p.feed(page_html)
    return norm_ws(html.unescape(' '.join(p.parts)))


def search(query):
    page = http_get(SEARCH_URL.format(q=urllib.parse.quote_plus(query)))
    body = page.lower()
    if 'captcha' in body or 'anomaly' in body or 'капча' in body:
        raise CaptchaError('поисковик показал капчу, остановка')
    results = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                         page, re.S):
        href = html.unescape(m.group(1))
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        url = urllib.parse.unquote(q['uddg'][0]) if 'uddg' in q else href
        title = norm_ws(re.sub(r'<[^>]+>', '', m.group(2)))
        if url.startswith('http'):
            results.append({'title': title, 'url': url})
        if len(results) >= 8:
            break
    return results


def context_reject(text, span):
    lo = max(0, span[0] - 90)
    hi = min(len(text), span[1] + 90)
    window = text[lo:hi].lower()
    if any(m in window for m in ORG_MARKERS):
        return True
    for rx in REJECT_TEXT:
        if rx.search(window):
            return True
    return False


def extract_candidates(text):
    """Все корректные упоминания этажности с дословными цитатами."""
    out = []
    for rx, conf, kind in NUM_PATTERNS:
        for m in rx.finditer(text):
            if context_reject(text, m.span()):
                continue
            if kind == 'pair':
                floors = int(m.group(2))
            elif kind == 'spelled':
                floors = SPELLED.get(m.group(1).lower())
            else:
                floors = int(m.group(1))
            if not floors or not 1 <= floors <= 80:
                continue
            lo = max(0, m.start() - 60)
            hi = min(len(text), m.end() + 60)
            quote = norm_ws(text[lo:hi])
            if str(floors) not in quote and kind != 'spelled':
                continue
            out.append({'floors': floors, 'confidence': conf, 'quote': quote})
    return out


def page_matches_building(text, b):
    low = text.lower()
    if CITY.lower() not in low:
        return False, 'на странице нет упоминания Новокузнецка'
    for alias in street_aliases(b['street']):
        if alias.lower() not in low:
            return False, f'на странице нет улицы «{alias}»'
    if b['number'] and b['number'].lower() not in low:
        return False, f'на странице нет номера «{b["number"]}»'
    return True, ''


def verify_text(text, b):
    """Возвращает подтверждённое значение или (None, причина)."""
    ok, why = page_matches_building(text, b)
    if not ok:
        return None, why
    cands = extract_candidates(text)
    if not cands:
        return None, 'нет этажности с допустимой цитатой'
    rank = {'high': 3, 'medium': 2, 'low': 1}
    best = max(cands, key=lambda c: rank[c['confidence']])
    note = ('Проверено скриптом verify_floors: цитата дословно найдена на странице; '
            'привязка по адресу предварительная')
    return {'floors': best['floors'], 'confidence': best['confidence'],
            'quote': best['quote'], 'note': note}, ''


def llm_extract(b, url, text):
    """Необязательная LLM-проверка: цитата всё равно валидируется по тексту."""
    key = os.environ.get('ANTHROPIC_API_KEY')
    if not key:
        return None
    body = json.dumps({
        'model': os.environ.get('LLM_MODEL', 'claude-sonnet-4-5'),
        'max_tokens': 300,
        'system': ('Ты извлекаешь этажность здания из текста страницы. Только JSON: '
                   '{"floors": число|null, "evidence": "дословная цитата из текста"}. '
                   'Не угадывай, используй только текст.'),
        'messages': [{'role': 'user', 'content':
                      f'Здание: {describe(b)}\nСтраница: {url}\n\nТекст:\n{text[:PAGE_TEXT_LIMIT]}'}],
    }).encode()
    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=body,
                                 headers={'x-api-key': key,
                                          'anthropic-version': '2023-06-01',
                                          'content-type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            answer = json.loads(resp.read())['content'][0]['text']
        m = re.search(r'\{.*\}', answer, re.S)
        data = json.loads(m.group()) if m else {}
    except Exception:
        return None
    ev = norm_ws(str(data.get('evidence') or ''))
    floors = data.get('floors')
    if not isinstance(floors, int) or not 1 <= floors <= 80:
        return None
    if len(ev) < 5 or ev.lower() not in norm_ws(text).lower():
        return None
    return {'floors': floors, 'confidence': 'high', 'quote': ev,
            'note': 'Проверено скриптом verify_floors (LLM): цитата дословно найдена на странице; '
                    'привязка по адресу предварительная'}


def process_building(b, use_llm=False):
    queries = [
        f'{CITY} "{b["street"]}, {b["number"]}" этажей',
        f'{CITY} {b["street"]} {b["number"]} {b["name"]} здание этажность',
    ]
    results = []
    for q in queries:
        try:
            results.extend(search(q))
        except CaptchaError:
            raise
        except Exception:
            continue
        if results:
            break
    if not results:
        return {'status': 'нет результатов'}

    seen = set()
    best = None
    pages = 0
    for r in results:
        if r['url'] in seen:
            continue
        seen.add(r['url'])
        if pages >= MAX_PAGES_PER_BUILDING:
            break
        pages += 1
        try:
            page_html = http_get(r['url'])
        except Exception:
            continue
        text = strip_tags(page_html)[:PAGE_TEXT_LIMIT]
        if len(text) < 200:
            continue
        found = None
        if use_llm:
            found = llm_extract(b, r['url'], text)
        if found is None:
            found, _ = verify_text(text, b)
        if found:
            found['source_url'] = r['url']
            rank = {'high': 3, 'medium': 2, 'low': 1}
            if best is None or rank[found['confidence']] > rank[best['confidence']]:
                best = found
            if best['confidence'] == 'high':
                break
    if best:
        return {'status': 'confirmed', **best}
    return {'status': 'not_found'}


def export(buildings, results):
    fields = ['osm_way_id', 'street', 'house_number', 'floors', 'source_url',
              'matching_note', 'quote', 'confidence', 'status']
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_CSV.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for b in buildings:
            res = results.get(b['osm_id'], {'status': 'не обработано'})
            w.writerow({
                'osm_way_id': b['osm_id'], 'street': b['street'],
                'house_number': b['number'], 'floors': res.get('floors', ''),
                'source_url': res.get('source_url', ''),
                'matching_note': res.get('note', ''), 'quote': res.get('quote', ''),
                'confidence': res.get('confidence', ''),
                'status': res.get('status', ''),
            })
    print(f'Экспорт: {OUTPUT_CSV}')


def apply_confirmed():
    """Влить status=confirmed из floor_candidates.csv в data/boundary_web_research.csv."""
    if not OUTPUT_CSV.exists():
        sys.exit('Сначала выполните живой прогон: нет data/floor_candidates.csv')
    with OUTPUT_CSV.open(encoding='utf-8-sig', newline='') as f:
        cands = [r for r in csv.DictReader(f)
                 if r['status'] == 'confirmed' and r['floors']]
    with RESEARCH_CSV.open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = list(reader)
    known = {r['osm_way_id'] for r in rows}
    added = 0
    for c in cands:
        if c['osm_way_id'] in known:
            continue
        rows.append({'osm_way_id': c['osm_way_id'], 'street': c['street'],
                     'house_number': c['house_number'], 'floors': c['floors'],
                     'source_url': c['source_url'], 'matching_note': c['matching_note']})
        added += 1
    if added:
        with RESEARCH_CSV.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=fields, lineterminator='\n')
            w.writeheader()
            w.writerows(rows)
    print(f'Добавлено в {RESEARCH_CSV}: {added}')


def selftest():
    b = {'osm_id': '1', 'street': 'улица Кутузова', 'number': '14', 'name': ''}

    def check(text, expect_floors, label):
        got, why = verify_text(text, b)
        value = got['floors'] if got else None
        ok = value == expect_floors
        print(('OK  ' if ok else 'FAIL'), label, '->', value if got else f'отклонено ({why})')
        return ok

    ok = True
    ok &= check('Многоквартирный дом г. Новокузнецк, улица Кутузова, 14. '
                'Здание состоит из 5 этажей. Количество этажей: 5.', 5, 'дословная цитата')
    ok &= check('г. Новокузнецк, ул. Кутузова, 14, пятиэтажный кирпичный дом 1959 года.',
                5, 'словесная этажность')
    ok &= check('Новокузнецк, улица Кутузова, 14. Квартира 3/5 этаж, 45 м².', 5,
                'объявление N/M -> общее M')
    ok &= check('г. Новокузнецк, улица Кутузова, 14. Сдам офис на 5 этаже, 30 м².',
                None, 'этаж организации не считается')
    ok &= check('г. Новокузнецк, улица Кутузова, 14. Здание 1-5 этажей.', None,
                'диапазон отклонён')
    ok &= check('Кутузова, 14. Санкт-Петербург. Пятиэтажный дом 1961 года.', None,
                'чужой город отклонён')
    ok &= check('Новокузнецк, улица Кутузова, 25. Пятиэтажное здание.', None,
                'чужой номер отклонён')
    print('selftest:', 'OK' if ok else 'FAILED')
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--llm', action='store_true')
    ap.add_argument('--apply', action='store_true')
    args = ap.parse_args()

    if args.selftest:
        sys.exit(0 if selftest() else 1)
    if args.apply:
        apply_confirmed()
        return

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    buildings = parse_unknowns()
    if args.limit:
        buildings = buildings[:args.limit]
    print(f'К обработке: {len(buildings)}')
    results = {}
    try:
        for i, b in enumerate(buildings, 1):
            cache = CACHE_DIR / f"{b['osm_id']}.json"
            if cache.exists():
                results[b['osm_id']] = json.loads(cache.read_text(encoding='utf-8'))
                print(f"[{i}/{len(buildings)}] {b['osm_id']} — из кэша")
                continue
            try:
                res = process_building(b, use_llm=args.llm)
            except CaptchaError as e:
                print(f'STOP: {e}. Обработанное сохранено в кэше.')
                break
            except Exception as e:
                res = {'status': f'ошибка: {e}'}
            results[b['osm_id']] = res
            if not res.get('status', '').startswith('ошибка'):
                cache.write_text(json.dumps(res, ensure_ascii=False), encoding='utf-8')
            print(f"[{i}/{len(buildings)}] {b['osm_id']} {describe(b)} -> "
                  f"{res.get('status')} {res.get('floors', '')}")
            time.sleep(random.uniform(*DELAY))
    finally:
        export(buildings, results)


if __name__ == '__main__':
    main()
