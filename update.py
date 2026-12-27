#!/usr/bin/env python3
"""Fetch official Senate floor records and write site/data.json.

Standard library only (Python 3.9+). This file only normalises facts: who filed
what, on which date, and how each vote went. All status, ripening and filtering
logic lives in site/engine.js, so the site can be replayed as of any date.

Sources
  floor_schedule.xml        convene/adjourn time of every session day, pro formas included
  cloture/<congress>.htm    the Senate's own table of cloture motions
  vote_menu_<c>_<s>.xml     roll call votes
  floor_activity/*.xml      daily floor actions (voice votes, unanimous consent, motions made)
  <year>_schedule.xml       tentative recess calendar
  democrats.senate.gov      nightly "Schedule for ..." posts with the next day's votes
  govinfo.gov, nominations  committee referrals (see committees.py)
  dailypress.senate.gov     the Press Gallery's running floor log, typed as things happen (see press.py)
"""
import concurrent.futures as cf
import datetime as dt
import html
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

import committees
import press

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, 'cache')
OUT = os.path.join(ROOT, 'site', 'data.json')
SEN = 'https://www.senate.gov/legislative'
PRESS_LIVE = 3          # sittings back to look for events senate.gov has not posted yet
DEM = 'https://www.democrats.senate.gov'
UA = 'Mozilla/5.0 (compatible; senate-floor-tracker)'
POST_PAGES = 4          # 20 schedule posts per page
MONTHS = {m: i + 1 for i, m in enumerate(
    'January February March April May June July August September October November December'.split())}


# ---------- fetching ----------

def tls():
    # python.org builds on macOS ship without CA certificates; use the system bundle then.
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs() and os.path.exists('/etc/ssl/cert.pem'):
        ctx.load_verify_locations('/etc/ssl/cert.pem')
    return ctx


TLS = tls()

def get(url, tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=30, context=TLS) as r:
                body = r.read()
            if b'404 Error Page' in body[:4000]:      # senate.gov sends its "not found" page with status 200
                raise FileNotFoundError(url)
            return body
        except FileNotFoundError:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise FileNotFoundError(url)
            if n == tries - 1:
                raise
        except OSError:
            if n == tries - 1:
                raise
        time.sleep(1.5 * (n + 1))


def cached(name, url, age):
    """Return the cached copy if younger than `age` seconds (None: any age); fall back to it if the site is down."""
    path = os.path.join(CACHE, name)
    if os.path.exists(path) and (age is None or time.time() - os.path.getmtime(path) < age):
        with open(path, 'rb') as f:
            return f.read()
    try:
        body = get(url)
    except OSError as e:
        if not os.path.exists(path):
            raise
        print(f'  ! using cached {name}: {e}', file=sys.stderr)
        with open(path, 'rb') as f:
            return f.read()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(body)
    return body


def clean(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()


def text(node, tag):
    n = node.find(tag)
    return clean(''.join(n.itertext())) if n is not None else ''


# ---------- parsing ----------

def now_eastern():
    """Washington time without needing a time zone database."""
    u = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    first = lambda m: dt.datetime(u.year, m, 1) + dt.timedelta(days=(6 - dt.datetime(u.year, m, 1).weekday()) % 7)
    summer = first(3) + dt.timedelta(days=7, hours=7) <= u < first(11) + dt.timedelta(hours=6)
    return u - dt.timedelta(hours=4 if summer else 5)


def parse_days(xml):
    root = ET.fromstring(xml)
    days = {}
    for s in root.iter('SessionDay'):
        start = dt.datetime.fromisoformat(s.findtext('ConveneDate'))
        end_raw = s.findtext('AdjournDate')
        end = dt.datetime.fromisoformat(end_raw) if end_raw else None
        key = start.date().isoformat()
        d = days.setdefault(key, {'d': key, 'open': start.strftime('%H:%M'), 'min': 0})
        d['close'] = end.strftime('%Y-%m-%dT%H:%M') if end else None
        d['min'] += round((end - start).total_seconds() / 60, 1) if end else 0
        nxt = s.findtext('NextConveneDate')
    for d in days.values():
        d['pf'] = bool(d['close']) and d['min'] < 5    # pro formas last seconds
    return int(root.get('Congress')), int(root.get('SessionNumber')), \
        sorted(days.values(), key=lambda x: x['d']), nxt


def parse_recess(xml):
    out = []
    for d in ET.fromstring(xml).iter('date'):
        a, b = text(d, 'beginDate'), text(d, 'endDate')
        if a:
            out.append({'a': a, 'b': b or a, 'label': text(d, 'action') or text(d, 'note') or 'Not in session'})
    return out


PRE = {'H.R.': 'HR', 'S.': 'S', 'S.J.Res.': 'SJRES', 'H.J.Res.': 'HJRES', 'S.Res.': 'SRES',
       'S.Con.Res.': 'SCONRES', 'H.Con.Res.': 'HCONRES', 'H.Res.': 'HRES'}
NICE = {v: k for k, v in PRE.items()}
FLOOR_PRE = {'HR': 'HR', 'SN': 'S', 'SJ': 'SJRES', 'HJ': 'HJRES', 'SE': 'SRES', 'SC': 'SCONRES', 'HC': 'HCONRES'}
GOVPATH = {'HR': 'house-bill', 'S': 'senate-bill', 'SJRES': 'senate-joint-resolution',
           'HJRES': 'house-joint-resolution', 'SRES': 'senate-resolution', 'HRES': 'house-resolution',
           'SCONRES': 'senate-concurrent-resolution', 'HCONRES': 'house-concurrent-resolution'}


def key_of(num):
    """'H.R. 11270' -> 'HR-11270'; 'PN1429-8' -> 'PN1429-8'."""
    n = re.sub(r'\s+', '', num)
    if n.startswith('PN'):
        return n
    m = re.match(r'(.*?\.)(\d+)$', n)
    return f'{PRE[m[1]]}-{m[2]}' if m and m[1] in PRE else None


def en_bloc(s):
    m = re.search(r'(?i)en bloc.*?S\.\s*Res\.\s*(\d+)', s)
    return f'ENBLOC-{m[1]}' if m else None


def parse_motions(page, session, year):
    """The official cloture table. Handles reconsidered votes (two days, two tallies)."""
    tid = 'id="ClotureMotions%s"' % ('1st' if session == 1 else '2nd')
    if tid not in page:
        return []
    s = page[page.index(tid):]
    s = s[s.index('<tbody>'):s.index('</tbody>')]
    day = lambda x: dt.datetime.strptime(f'{x} {year}', '%b %d %Y').date().isoformat()
    out = []
    for row in re.findall(r'(?s)<tr>(.*?)</tr>', s):
        raw = [re.sub(r'<span style="display:none">.*?</span>', '', c) for c in re.findall(r'(?s)<td.*?>(.*?)</td>', row)]
        c = [clean(x) for x in raw]
        if len(c) != 7:
            continue
        subj = clean(re.search(r'(?s)<subject>(.*?)</subject>', raw[2])[1]) if '<subject>' in raw[2] else c[2]
        extra = c[2][len(subj):].strip()
        filed = re.match(r'[A-Z][a-z]{2} \d+', c[0])[0]
        days = [day(x) for x in re.findall(r'[A-Z][a-z]{2} \d+', c[4])]
        votes = [(int(a), int(b), int(n)) for a, b, n in re.findall(r'(\d+)\s*-\s*(\d+)\s*No\.\s*(\d+)', c[5])]
        res = c[6].split()
        m = {'measure': c[1], 'subject': subj, 'extra': extra, 'full': c[2], 'by': c[3], 'filed': day(filed),
             'votes': [{'d': d, 'y': v[0], 'n': v[1], 'num': v[2], 'ok': r == 'I'}
                       for d, v, r in zip(days, votes, res)]}
        if res and res[-1] in 'WVN' and days:
            m['end'] = {'d': days[-1], 'how': {'W': 'withdrawn', 'V': 'vitiated', 'N': 'no action'}[res[-1]]}
        elif not votes and days and res:      # invoked or rejected by unanimous consent, with no tally
            m['votes'] = [{'d': days[-1], 'uc': True, 'ok': res[-1] == 'I'}]
        out.append(m)
    return out


def motion_stage(m):
    e = m['full']
    if re.search(r'(?i)motion to proceed', e):
        return 'hmsg' if re.search(r'(?i)house message', e) else 'mtp'
    if re.search(r'(?i)motion to (concur|recede)|house amendment', m['extra']):
        return 'concur'
    if re.search(r'(?i)conference report', e):
        return 'concur'
    if re.search(r'S\.\s*Amdt', m['extra']):
        return 'amdt'
    if re.search(r'(?i)executive resolution', e):
        return 'execres'
    return 'nom' if m['measure'].startswith('PN') or m['measure'] == 'Various' else 'final'


def parse_votes(xml, congress, session):
    root = ET.fromstring(xml)
    # Before a session's first vote, senate.gov answers with the previous session's file.
    if (root.findtext('congress'), root.findtext('session')) != (str(congress), str(session)):
        return []
    year = int(root.findtext('congress_year'))
    out = []
    for v in root.iter('vote'):
        t = v.find('vote_tally')
        d = dt.datetime.strptime(f"{text(v, 'vote_date')}-{year}", '%d-%b-%Y').date().isoformat()
        out.append({'num': int(text(v, 'vote_number')), 'd': d, 'issue': text(v, 'issue'),
                    'q': text(v, 'question'), 'res': text(v, 'result'), 'title': text(v, 'title'),
                    'y': int(text(t, 'yeas') or 0), 'n': int(text(t, 'nays') or 0)})
    return out


def vote_stage(v):
    """Return (stage, is_cloture)."""
    q, t = v['q'], v['title']
    clo = 'cloture' in (q + t[:60]).lower()
    if 'Veto' in q:
        return 'veto', False
    if 'Motion to Proceed' in q:
        return ('hmsg' if re.search(r'(?i)house message', t) else 'mtp'), clo
    if 'Discharge' in q:
        return 'discharge', False
    if re.search(r'(?i)en bloc nominations', t):
        return 'nom', clo
    if v['issue'].startswith('PN') and (clo or 'Nomination' in q):
        return 'nom', clo
    if clo:
        if re.search(r'(?i)concur', t):
            return 'concur', True
        return ('amdt' if 'Amdt' in q else 'execres' if 'executive resolution' in t else 'final'), True
    if q == 'On the Motion' and re.match(r'(?i)motion to (concur|recede)', t):
        return 'concur', False
    if re.match(r'On (Passage|the (Joint |Concurrent )?Resolution|the Conference)', q):
        return ('execres' if 'executive resolution' in t else 'final'), False
    if q.startswith('On the Amendment'):
        return 'amdt', False
    return 'other', False


def passed(v):
    if v['res']:
        return bool(re.search(r'(?i)agreed|passed|confirmed|overridden|well taken|sustained', v['res'])) \
            and not re.search(r'(?i)\bnot\b', v['res'])
    return v['y'] > v['n']      # en bloc votes are published with no result; majority threshold


SKIP = re.compile(r'(?i)mandatory quorum|record vote number|^cloture motion .*presented|^reported|placed on|'
                  r'^received in|order of procedure')


def classify(t):
    """Map a non-roll-call floor action to (stage, outcome). None means context only."""
    how = r'by (voice vote|unanimous consent)'
    if re.search(r'(?i)^motion to proceed to consideration of (the )?measure', t):
        for word, o in (('made', 'made'), ('agreed to', 'yes'), ('rejected', 'no'), ('withdrawn', 'off')):
            if word in t:
                return 'mtp', o
    if re.search(r'(?i)^measure laid before', t):
        return 'mtp', 'yes'
    if re.search(r'(?i)(passed senate|and passed|and agreed to|resolution agreed to in senate).*' + how, t):
        return 'final', 'yes'
    if re.search(r'(?i)^confirmed by the senate', t):
        return 'nom', 'yes'
    if re.search(r'(?i)returned to the president', t):
        return 'nom', 'returned'
    if re.search(r'(?i)^senate (agreed to|concurred in) the house amend', t):
        return 'concur', 'yes'
    if re.search(r'(?i)^motion by senator .*to concur in .* made in senate', t):
        return 'concur', 'made'
    if re.search(r'(?i)^considered by senate', t):
        return None, 'considered'
    return None, 'note'


def parse_floor(xml, year):
    """Yield (item key, date, title, sponsor, [texts]) for each document in a daily file."""
    root = ET.fromstring(xml)
    base = root.findtext('date_iso_8601')
    for sec in root.iter('section'):
        d = base
        # A legislative day can run past midnight; its later sections name their own calendar date.
        m = re.search(r'\((?:\w+day), (\w+) (\d+)\)', sec.findtext('section_title') or '')
        if m and m[1] in MONTHS:
            d = dt.date(year, MONTHS[m[1]], int(m[2])).isoformat()
        for doc in sec.iter('document'):
            p, n = text(doc, 'document_prefix'), text(doc, 'document_num')
            k = 'PN' + n if p == 'PN' else f'{FLOOR_PRE[p]}-{n}' if p in FLOOR_PRE else None
            if k:
                yield k, d, text(doc, 'document_title'), text(doc, 'sponsor_name'), \
                    [clean(''.join(x.itertext())) for x in doc.iter('document_status_text')]


def page_text(body):
    t = body.decode('utf-8', 'replace')
    t = re.sub(r'(?s)<(script|style).*?</\1>', '', t)
    t = re.sub(r'(?i)</?(p|li|br|div|h\d|ul|ol)\b[^>]*>', '\n', t)
    t = html.unescape(re.sub(r'<[^>]+>', '', t)).replace('\xa0', ' ')
    return [re.sub(r'\s+', ' ', x).strip() for x in re.split(r'\n\s*\n', t)]


def parse_post(body, url):
    """One nightly schedule post -> target date, vote sentences, listed pro forma days."""
    lines = page_text(body)
    flat = ' '.join(x for x in lines if x)
    i = flat.find('The Senate stands')
    if i < 0:
        return None
    j = flat.find('Print Email Share', i)
    flat = flat[i:j if j > 0 else i + 5000]
    posted = re.search(r'/(\d{4})/(\d+)/(\d+)/', url)
    posted = dt.date(*map(int, posted.groups()))

    def day(mon, num):
        y = posted.year + (1 if MONTHS[mon] < posted.month - 6 else 0)
        return dt.date(y, MONTHS[mon], int(num)).isoformat()

    names = '|'.join(MONTHS)
    dates = [(day(m[1], m[2]), clock(m[3])) for m in re.finditer(
        r'\w+day,? (%s) (\d+)(?:st|nd|rd|th)?(?:, \d{4})?,? at ([\d:]+ ?(?:[ap]\.?m\.?|noon))' % names, flat, re.I)]
    head = re.search(r'until (?:at )?([\d:]+ ?(?:[ap]\.?m\.?|noon)),? (?:on )?\w+day,? (%s) (\d+)' % names, flat, re.I)
    target = day(head[2], head[3]) if head else (dates[0][0] if dates else None)
    if not target:
        return None
    body_txt = re.split(r'(?i)cloture (?:has been|was) filed on', flat)[0]
    sents = re.split(r'(?<=[a-z\d)]\.)\s+(?=[A-Z])', body_txt)
    votes = [s.strip() for s in sents if re.search(r'(?i)\bvotes?\b', s) and not re.search(r'(?i)notified when|filing deadline', s)
             and not re.match(r'\w+day, \w+ \d+(st|nd|rd|th)', s)]     # trailing recap repeats the list
    return {'for': target, 'posted': posted.isoformat(), 'url': url, 'votes': votes,
            'open': clock(head[1]) if head else None,
            'pf': [{'d': d, 'open': t} for d, t in dates] if 'pro forma' in flat else []}


def clock(s):
    m = re.match(r'(\d+)(?::(\d+))? ?(am|pm|noon)', s.lower().replace('.', ''))
    if not m:
        return None
    h = int(m[1]) % 12 + (12 if m[3] in ('pm', 'noon') else 0)
    return f'{h:02d}:{m[2] or "00"}'


# ---------- assembling ----------

LEVEL1 = re.compile(
    r'to be (the )?(Secretary of (State|the Treasury|Defense|War|the Interior|Agriculture|Commerce|Labor|'
    r'Health and Human Services|Housing and Urban Development|Transportation|Energy|Education|Veterans Affairs|'
    r'Homeland Security)\b|Attorney General\b|United States Trade Representative|Commissioner of Social Security|'
    r'Director of National (Intelligence|Drug Control Policy)|Director of the Office of Management and Budget|'
    r'Chair(man)? of the Board of Governors of the Federal Reserve)')
CIRCUIT = re.compile(r'(?i)(circuit judge|supreme court of the united states)')


def new_item(k, congress):
    if k.startswith('ENBLOC'):
        n = k[7:]
        return {'id': k, 'kind': 'enbloc', 'num': f'S.Res. {n}', 'name': '', 'desc': '', 'hours': 30, 'maj': True,
                'url': f'https://www.congress.gov/bill/{congress}th-congress/senate-resolution/{n}', 'mot': [], 'ev': []}
    if k.startswith('PN'):
        a, _, b = k[2:].partition('-')
        return {'id': k, 'kind': 'nomination', 'num': k, 'name': '', 'desc': '', 'hours': 2, 'maj': True,
                'url': f'https://www.congress.gov/nomination/{congress}th-congress/{a}' + (f'/{b}' if b else ''),
                'mot': [], 'ev': []}
    p, n = k.split('-')
    return {'id': k, 'kind': 'bill' if p in ('HR', 'S') else 'resolution', 'num': f'{NICE[p]} {n}', 'name': '',
            'desc': '', 'hours': 30, 'maj': False,
            'url': f'https://www.congress.gov/bill/{congress}th-congress/{GOVPATH[p]}/{n}', 'mot': [], 'ev': []}


def tidy_title(t):
    t = re.sub(r'\s+([.,])', r'\1', t).rstrip('.')
    return t[0].upper() + t[1:] if t else t


def build(congress, session, days, nxt, motions, votes, floor, recess, posts, gallery=(), today=None):
    items = {}
    item = lambda k: items.setdefault(k, new_item(k, congress))
    execres = {re.search(r'\d+', m['measure'])[0] for m in motions if motion_stage(m) == 'execres'}
    execres |= {re.search(r'\d+', v['issue'])[0] for v in votes if 'executive resolution' in v['title']}

    def home(k):        # an executive resolution and its en bloc package are one item
        return f'ENBLOC-{k[5:]}' if k and k.startswith('SRES-') and k[5:] in execres else k

    by_num = {}
    for i, m in enumerate(reversed(motions)):
        k = en_bloc(m['full']) if m['measure'].startswith('Various') else home(key_of(m['measure']))
        if not k:
            print('  ! unrecognised cloture row:', m['measure'], file=sys.stderr)
            continue
        it, st = item(k), motion_stage(m)
        am = re.search(r'S\.\s*Amdt\.\s*(\d+)', m['extra'])
        it['mot'].append({'id': f'm{i}', 'stage': st, 'filed': m['filed'], 'by': m['by'], 'votes': m['votes'],
                          **({'end': m['end']} if 'end' in m else {}), **({'amdt': am[1]} if am else {})})
        for v in m['votes']:
            by_num[v.get('num')] = k
        if k.startswith('ENBLOC') and st == 'nom':
            it['nominees'] = [[a.strip(' ,'), b] for a, b in re.findall(r'([^()]+?) \( ?(PN[\d-]+) ?\)', m['full'].split(':', 1)[1])]
        elif k.startswith('PN'):
            it['name'] = re.sub(r'^(Judicial )?(nominee )?', '', m['subject'], flags=re.I)
        elif not k.startswith('ENBLOC'):
            veh = re.match(r'(?i)legislative vehicle for (.*)', m['subject'])
            it['name'] = tidy_title(veh[1] if veh else m['subject'])
            if veh:
                it['vehicle'] = True

    for v in sorted(votes, key=lambda x: x['num']):
        k = en_bloc(v['title']) if not v['issue'] else home(key_of(v['issue']))
        if not k:
            print('  ! unrecognised vote:', v['num'], v['issue'], v['title'][:60], file=sys.stderr)
            continue
        it, (st, clo) = item(k), vote_stage(v)
        if clo:
            if v['num'] not in by_num:
                print('  ! cloture vote missing from cloture table:', v['num'], file=sys.stderr)
                it['ev'].append({'d': v['d'], 's': st, 'o': 'cyes' if passed(v) else 'cno',
                                 'num': v['num'], 'y': v['y'], 'n': v['n']})
            continue
        ev = {'d': v['d'], 's': st, 'o': 'yes' if passed(v) else 'no', 'num': v['num'], 'y': v['y'], 'n': v['n']}
        if st in ('other', 'amdt'):
            ev['x'] = v['title'][:170]
        it['ev'].append(ev)
        if k.startswith('PN') and ':' in v['title']:
            it['desc'] = it['desc'] or v['title'].split(':', 1)[1].strip()
        elif not k.startswith('ENBLOC') and ';' in v['title'] and 'Amdt' not in v['title']:
            it['desc'] = it['desc'] or tidy_title(v['title'].split(';', 1)[1].strip())

    voted = {(k, e['d'], e['s']) for k, it in items.items() for e in it['ev'] if 'num' in e}
    for k, d, title, sponsor, texts in floor:
        k = home(k)
        acts = [(classify(t), t) for t in texts if not SKIP.search(t)]
        if k not in items:
            # Only things that were really fought over on the floor; quick UC passages stay out.
            if k.startswith('PN') or not any(c == ('mtp', 'made') for c, _ in acts):
                continue
        it = item(k)
        if title and not k.startswith('ENBLOC'):
            it['desc'] = tidy_title(title) if len(title) >= len(it['desc']) else it['desc']
        if sponsor:
            it['sponsor'] = sponsor
        for (st, o), t in acts:
            if st and o in ('yes', 'no') and (k, d, st) in voted:
                continue
            e = {'d': d, 's': st, 'o': o, 'x': t[:260]}
            if e not in it['ev']:
                it['ev'].append(e)

    for it in items.values():
        finish(it)
    # Days senate.gov has clearly finished with: a later vote, petition or floor record exists.
    settled = {'vote': max((v['d'] for v in votes), default=''), 'filed': max((m['filed'] for m in motions), default=''),
               'voice': max((f[1] for f in floor), default='')}
    live = press.merge(items, gallery, lambda k: new_item(k, congress), home, today, settled)
    for it in items.values():
        finish(it)

    future = {}
    for p in gallery:
        d, n = press.sitting(p)
        e = (p['entries'] or [None])[-1]
        if d and not d['close'] and today and (now_eastern() - dt.datetime.fromisoformat(f"{e['d']}T{e['t']}")).total_seconds() > 6 * 3600 \
                and d['d'] < today:
            d['close'] = f"{e['d']}T{e['t']}"       # the sign-off was never logged
        if d and d['d'] > days[-1]['d']:
            days.append(d)
        if n:
            future[n['d']] = n
    attach_schedule(items, posts + [press.announced(p) for p in gallery])
    for p in posts:
        if p['open'] and not p['pf']:
            future[p['for']] = {'d': p['for'], 'open': p['open']}
    last = days[-1]['d']
    if nxt:
        n = dt.datetime.fromisoformat(nxt)
        future[n.date().isoformat()] = {'d': n.date().isoformat(), 'open': n.strftime('%H:%M')}
    for p in posts:
        for x in p['pf']:
            if x['d'] > last:
                future[x['d']] = {**x, 'pf': True}
    return {'generated': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'congress': congress, 'session': session, 'days': days,
            'future': sorted((f for f in future.values() if f['d'] > last), key=lambda f: f['d']),
            'voting': live['voting'], 'live': [p['mod'] for p in gallery[-1:]], 'recess': recess, 'posts': posts, 'items': sorted(items.values(), key=lambda i: i['id'])}


def finish(it):
    """Order events and settle names, debate limits and House-message handling. Safe to run twice."""
    it['ev'].sort(key=lambda e: (e['d'], e.get('num', 0) or 1e6 * bool(e.get('src')), e.get('at', '')))
    taken = [e['d'] for e in it['ev'] if e['s'] in ('mtp', 'final') and e['o'] == 'yes' and 'laid before' not in e.get('x', '').lower()]
    for e in it['ev']:
        # Laid down again after the Senate already took it up: that is the House message or a resumption.
        if 'laid before' in e.get('x', '').lower() and (any(t < e['d'] for t in taken) or
                (not any(f['s'] == 'final' and f['d'] >= e['d'] for f in it['ev']) and
                 any(m['stage'] == 'concur' and m['filed'] >= e['d'] for m in it['mot']))):
            e['s'], e['o'] = None, 'note'
    if it['kind'] == 'nomination':
        m = re.match(r'([^,]{4,45}(?:, (?:Jr\.?|Sr\.?|I{2,3}|IV))?), (?:of|to be) ', it['desc'])
        it['name'] = m[1] if m else it['name'] or it['desc'][:60]   # the cloture table has typos
        if LEVEL1.search(it['desc']) or (CIRCUIT.search(it['desc']) and 'Veterans' not in it['desc']):
            it['hours'] = 30
    elif it['kind'] == 'enbloc':
        n = len(it.get('nominees', []))
        it['name'] = f'{n} nominations en bloc' if n else 'Nominations en bloc'
    elif not it['name']:
        it['name'] = short_title(it)


def attach_schedule(items, posts):
    """Link each announced vote to its item: it['sch'] = [{for, what, at, x}]."""
    surname = lambda n: re.sub(r',? (Jr\.?|Sr\.?|II|III|IV)$', '', n).split()[-1]
    for p in posts:
        for s in p['votes']:
            at = re.search(r'(?i)at (?:approximately |approx\.? )?(\d[\d:]* ?[ap]\.?m)', s)
            for part in re.split(r'(?i)(?<=\w)[,;]? (?:and|then) (?=(?:on )?(?:the motion|confirmation|passage))', s):
                for it in items.values():
                    if it['kind'] == 'nomination':
                        hit = it['name'] in part or re.search(r'\b%s nomination' % re.escape(surname(it['name'])), part)
                        # A surname alone is ambiguous across the year, so require a live petition.
                        hit = hit and any(m['filed'] <= p['posted'] and all(v['d'] >= p['posted'] for v in m['votes'])
                                          for m in it['mot']) if hit and it['name'] not in part else hit
                    elif it['kind'] == 'enbloc':
                        hit = re.search(r'(?i)en bloc', part) and re.search(r'S\. ?Res\. ?%s\b' % it['id'][7:], part)
                    else:
                        a, b = it['num'].rsplit(' ', 1)
                        hit = re.search(r'(?<![\w.])%s ?%s\b' % (re.escape(a).replace('\\.', r'\. ?'), b), part)
                    if hit:
                        what = 'cloture' if re.search(r'(?i)cloture on', part) else 'final'
                        it.setdefault('sch', []).append({'for': p['for'], 'what': what, 'at': at[1] if at else None,
                                                         'x': s[:320], 'url': p['url']})


def short_title(it):
    d = it['desc']
    for rx, out in (
            (r'(?i)congressional disapproval .*?rule (?:submitted|issued) by (?:the )?(.*?) relat(?:ing|ed) to (.*)', r'Disapprove \1 rule: \2'),
            (r'(?i)congressional disapproval of (.*)', r'Disapprove \1'),
            (r'(?i)to remove United States Armed Forces from (.*?)(?: that have not.*)?$', r'Remove U.S. forces from \1'),
            (r'(?i)removal of United States Armed Forces from (.*?)(?: that have not.*)?$', r'Remove U.S. forces from \1'),
            (r'(?i)requesting information (?:on|about|regarding) (.*?)(?: pursuant.*)?$', r'Request information on \1'),
            (r'(?i)setting forth the congressional budget for .*?(fiscal years? \d{4}).*', r'Budget resolution, \1'),
            (r'(?i)^(?:a|an(?: original)?) (?:bill|act|(?:joint |concurrent )?resolution) (?:to |making |providing for )?(.*)', r'\1')):
        m = re.search(rx, d)
        if m:
            d = m.expand(out)
            break
    d = tidy_title(d.strip(' "'))
    return d if len(d) <= 110 else d[:107].rsplit(' ', 1)[0].rstrip(',;') + '…'


# ---------- main ----------

def load_posts():
    urls = []
    for n in range(1, POST_PAGES + 1):
        body = cached(f'dem-{n}.html', f'{DEM}/floor/senate-schedule' + (f'?pagenum_rs={n}' if n > 1 else ''),
                      SOMETIMES if n == 1 else DAILY).decode('utf-8', 'replace')
        urls += re.findall(r'href="(%s/\d{4}/\d+/\d+/[^"]+)"' % re.escape(DEM), body)
    urls = list(dict.fromkeys(urls))
    out = []
    for i, u in enumerate(urls):
        name = 'posts/' + re.sub(r'[^\w-]+', '_', u[len(DEM) + 1:]) + '.html'
        try:
            p = parse_post(cached(name, u, SOMETIMES if i < 2 else None), u)   # newest posts get edited
        except (OSError, ValueError, KeyError) as e:
            print('  ! post skipped:', u, e, file=sys.stderr)
            continue
        if p:
            out.append(p)
    return sorted(out, key=lambda p: (p['posted'], p['for']))


def load_gallery(year):
    """Press Gallery floor logs of the session year, one post per sitting, oldest first."""
    folder = os.path.join(CACHE, 'press')
    os.makedirs(folder, exist_ok=True)

    def page(n, size, age):
        name = f'press-{size}-{n}.json'
        got = json.loads(cached(name, f'{press.API}?per_page={size}&page={n}&{press.FIELDS}', age))
        for p in got:
            with open(os.path.join(folder, f"{int(p['id'])}.json"), 'w', encoding='utf-8') as f:
                json.dump(p, f)
        return got

    try:
        page(1, 4, LIVE)
    except OSError as e:                    # refused or down: carry on with the logs already saved
        print('  ! Press Gallery not reachable:', e, file=sys.stderr)
    if len(os.listdir(folder)) < 10:        # first run: collect the year so far
        for n in range(1, 6):
            if page(n, 50, 86400)[-1]['date'][:4] < str(year):
                break
    out = {}
    for f in sorted(os.listdir(folder), key=lambda f: int(f[:-5])):
        with open(os.path.join(folder, f), encoding='utf-8') as h:
            p = press.parse_post(json.load(h))
        if p and (p['entries'] or p['plan']) and p['d'][:4] == str(year):
            out[p['d']] = p
    return [out[d] for d in sorted(out)]


def write(path, data):
    text_ = json.dumps(data, separators=(',', ':'), ensure_ascii=False)
    try:
        with open(path, encoding='utf-8') as f:
            if f.read() == text_:
                return
    except FileNotFoundError:
        pass
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        f.write(text_)
    os.replace(path + '.tmp', path)


# How old a copy may be before it is fetched again, in seconds.
LIVE, OFTEN, SOMETIMES, DAILY = 45, 240, 900, 86400


def main():
    print('Fetching Senate records ...')
    congress, session, days, nxt = parse_days(cached('floor_schedule.xml', f'{SEN}/schedule/floor_schedule.xml', OFTEN))
    year = 1786 + 2 * congress + session
    motions, votes = [], []         # neither page exists until a new session's first petition or vote
    try:
        motions = parse_motions(cached(f'cloture_{congress}.htm', f'{SEN}/cloture/{congress}.htm', OFTEN)
                                .decode('utf-8', 'replace'), session, year)
    except FileNotFoundError:
        print('  ! no cloture table yet', file=sys.stderr)
    try:
        votes = parse_votes(cached(f'votes_{congress}_{session}.xml',
                                   f'{SEN}/LIS/roll_call_lists/vote_menu_{congress}_{session}.xml', OFTEN), congress, session)
    except FileNotFoundError:
        print('  ! no roll call votes yet', file=sys.stderr)
    try:
        recess = parse_recess(cached(f'recess_{year}.xml', f'{SEN}/{year}_schedule.xml', DAILY))
    except (OSError, ET.ParseError) as e:
        print('  ! no recess calendar:', e, file=sys.stderr)
        recess = []

    recent = {d['d'] for d in days[-4:]}        # late corrections are common; older files are settled

    def one(d):
        y, m, a = d.split('-')
        f = f'{m}_{a}_{y}_Senate_Floor.xml'
        try:
            return list(parse_floor(cached(f'floor/{f}', f'{SEN}/LIS/floor_activity/{f}', SOMETIMES if d in recent else None), year))
        except (OSError, ET.ParseError) as e:
            if d not in recent:
                print(f'  ! no floor record for {d}: {e}', file=sys.stderr)
            return []

    with cf.ThreadPoolExecutor(2) as ex:
        floor = [x for part in ex.map(one, [d['d'] for d in days if not d['pf']]) for x in part]
    try:
        posts = load_posts()
    except OSError as e:
        print('  ! schedule posts unavailable:', e, file=sys.stderr)
        posts = []

    try:
        gallery = load_gallery(year)
    except (OSError, ValueError, KeyError) as e:
        print('  ! Press Gallery log unavailable:', e, file=sys.stderr)
        gallery = []

    data = build(congress, session, days, nxt, motions, votes, floor, recess, posts, gallery[-PRESS_LIVE:],
                 now_eastern().date().isoformat())
    try:
        committees.tag(data['items'], congress, cached, os.path.join(CACHE, 'committees.json'))
    except Exception as e:                  # a nicety: never let it hold up the floor records
        print('  ! committees not tagged:', repr(e), file=sys.stderr)
    # data.json is the current session; each session also keeps its own file so it can still be replayed.
    site, name = os.path.dirname(OUT), f'{congress}-{session}'
    old = {m[1] for m in (re.match(r'data-(\d+-\d)\.json$', f) for f in os.listdir(site)) if m}
    data['sessions'] = sorted(old | {name}, reverse=True)
    os.makedirs(os.path.join(site, 'log'), exist_ok=True)
    data['logs'] = [p['d'] for p in gallery]
    # A few bytes for the scheduler: when we last ran, the newest log edit seen, and which days matter.
    try:
        with open(os.path.join(CACHE, 'press-4-1.json'), encoding='utf-8') as f:
            newest = max(p['modified_gmt'] for p in json.load(f))
    except (OSError, ValueError):
        newest = ''
    write(os.path.join(site, 'status.json'), {
        'generated': data['generated'], 'newest': newest, 'open': not data['days'][-1]['close'],
        'sits': [x['d'] for x in data['days'][-1:] + data['future'] if not x.get('pf')]})
    for p in gallery:
        write(os.path.join(site, 'log', p['d'] + '.json'), p)
    write(OUT, data)
    # The committed copy changes only when the records do, not on every check; a new timestamp
    # alone would make the copies on GitHub and on this machine conflict.
    archive = os.path.join(site, f'data-{name}.json')
    try:
        with open(archive, encoding='utf-8') as f:
            same = {**json.load(f), 'generated': ''} == {**data, 'generated': ''}
    except (OSError, ValueError):
        same = False
    if not same:
        write(archive, data)
    print(f"{len(data['items'])} items, {sum(len(i['mot']) for i in data['items'])} cloture motions, "
          f"{len(votes)} votes, {len(days)} session days, {len(posts)} schedule posts, {len(gallery)} floor logs -> {OUT}")


if __name__ == '__main__':
    main()
