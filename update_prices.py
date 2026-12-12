#!/usr/bin/env python3
"""Weekly market price updater for the NOVA DIGI price tracker.
Asks Claude (with the web_search tool) to find CURRENT public offers for each product in Algeria,
validates them strictly, and rewrites data.json. Nothing unverifiable is written:
an offer needs a real URL, a price in DZD and (optionally) a duration. If fewer than 2 valid offers
are found for a product, its previous offers are kept and the product is reported as 'not updated'."""
import os, sys, json, re, time, datetime, urllib.request, urllib.error
from urllib.parse import urlparse
from statistics import median

API = 'https://api.anthropic.com/v1/messages'
MODEL = os.environ.get('MODEL', 'claude-sonnet-5-5')
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data.json')
BLOCKED = ('facebook.com', 'fb.com', 'instagram.com', 'tiktok.com', 't.me', 'telegram.me', 'whatsapp.com')
TODAY = datetime.date.today().isoformat()

PROMPT = """You are a price researcher. Find CURRENT public offers for the digital product "{name}" sold by small sellers and online stores in ALGERIA (Ouedkniss, Algerian web shops). Use web search.
Rules:
- Only public pages. Never use private groups, never use Facebook/Instagram/TikTok/Telegram.
- Every offer MUST have the exact page URL where the price is visible and a price in Algerian dinars (DZD).
- "months" = duration of the offer in months (1, 3, 6, 12...) or null if the page does not say. Never guess.
- If a price or duration is unclear, leave that offer out. Never invent anything.
- Prefer offers published in the last 90 days; mention the listing date in "note" if visible.
Return ONLY this JSON, no other text:
{{"offers":[{{"seller":"...","price_dzd":0,"months":1,"type":"short description or empty","url":"https://...","note":"short note or empty"}}]}}"""

def call_api(prompt):
    key = os.environ['ANTHROPIC_API_KEY']
    body = {'model': MODEL, 'max_tokens': 4000,
            'tools': [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 6}],
            'messages': [{'role': 'user', 'content': prompt}]}
    for attempt in range(4):
        req = urllib.request.Request(API, json.dumps(body).encode(), {
            'content-type': 'application/json', 'x-api-key': key, 'anthropic-version': '2023-06-01'})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                resp = json.load(r)
            return ''.join(b.get('text', '') for b in resp.get('content', []) if b.get('type') == 'text')
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 529) and attempt < 3:
                time.sleep(20 * (attempt + 1)); continue
            raise
    return ''

def parse(text):
    a, b = text.find('{'), text.rfind('}')
    if a < 0 or b <= a: return []
    try: return json.loads(text[a:b + 1]).get('offers', [])
    except Exception: return []

def valid(o):
    try:
        url = str(o.get('url', '')).strip()
        host = (urlparse(url).hostname or '').lower()
        if not url.startswith('http') or not host or any(host == d or host.endswith('.' + d) for d in BLOCKED): return None
        price = float(o['price_dzd'])
        if not (50 <= price <= 500000): return None
        m = o.get('months'); m = None if m in (None, '', 0) else float(m)
        if m is not None and not (0.2 <= m <= 60): return None
        seller = str(o.get('seller', '')).strip()[:60] or 'بائع غير مسمّى'
        return {'seller': seller, 'price_dzd': round(price), 'months': m, 'type': str(o.get('type', ''))[:80],
                'url': url, 'note': str(o.get('note', ''))[:120], 'host': host}
    except Exception:
        return None

def per_month(o):
    return o['price_dzd'] / o['months'] if o.get('months') else None

def update(data, ask, sleep=2):
    names = [p['name'] for p in data.get('products', [])] + [o['product'] for o in data['offers']]
    names = [n for n in dict.fromkeys(names) if n not in data.get('removed', [])]
    report = {'updated': [], 'kept': []}
    for name in names:
        old = [o for o in data['offers'] if o['product'] == name]
        try: raw = parse(ask(PROMPT.format(name=name)))
        except Exception as e:
            print('ERR', name, e, file=sys.stderr); raw = []
        seen, new = set(), []
        for o in raw:
            v = valid(o)
            if v and v['url'] + str(v['price_dzd']) not in seen:
                seen.add(v['url'] + str(v['price_dzd'])); new.append(v)
        if len(new) < 2:
            report['kept'].append(name); time.sleep(sleep); continue
        prev = [per_month(o) for o in old if o.get('months') and o.get('price_dzd')]
        pm = median(prev) if prev else None
        cat = old[0]['category'] if old else next((p['category'] for p in data['products'] if p['name'] == name), 'أخرى')
        out = []
        for v in new:
            note = v['note']
            x = per_month(v)
            if pm and x and not (0.25 * pm <= x <= 4 * pm):
                note = (note + ' · ' if note else '') + 'تغيّر كبير عن السعر السابق، تحقق'
            out.append({'product': name, 'category': cat, 'seller': v['seller'], 'price_dzd': v['price_dzd'],
                        'months': v['months'], 'type': v['type'],
                        'platform': 'Ouedkniss' if 'ouedkniss' in v['host'] else 'متجر إلكتروني',
                        'url': v['url'], 'checked': TODAY, 'note': note})
        data['offers'] = [o for o in data['offers'] if o['product'] != name] + out
        report['updated'].append(name); time.sleep(sleep)
    data['collected'] = TODAY
    data['updateReport'] = {'date': TODAY, 'updated': report['updated'], 'notUpdated': report['kept']}
    return report

if __name__ == '__main__':
    with open(DATA, encoding='utf8') as f: data = json.load(f)
    rep = update(data, call_api)
    with open(DATA, 'w', encoding='utf8') as f: json.dump(data, f, ensure_ascii=False, indent=1)
    print('updated:', len(rep['updated']), '| kept old prices:', len(rep['kept']), rep['kept'])
