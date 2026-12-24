"""Live layer: the Senate Daily Press Gallery's running floor log.

The Gallery types the log by hand while the Senate is sitting, so it is hours ahead of
senate.gov's records and occasionally wrong (bill numbers, a.m./p.m., spellings).
Everything taken from it is therefore provisional: it only fills gaps, is flagged
`src: press`, and gives way as soon as the official record of the same event appears.
"""
import datetime as dt
import difflib
import html
import re

API = 'https://www.dailypress.senate.gov/wp-json/wp/v2/posts'
FIELDS = '_fields=id,date,modified_gmt,title,link,content'
MONTHS = {m: i + 1 for i, m in enumerate(
    'January February March April May June July August September October November December'.split())}
TIMED = re.compile(r'^(\d{1,2}):(\d\d) ?([ap])\.? ?m\b\.?[:,]?\s*(.*)', re.I)
TALLY = re.compile(r'(?<![\d#.])(\d{1,2}) ?[-–] ?(\d{1,2})(?:-\d)?(?![\d-])')
NUM = re.compile(r'(?<![\w.])(H\.? ?J\.? ?Res\.?|S\.? ?J\.? ?Res\.?|H\.? ?Con\.? ?Res\.?|S\.? ?Con\.? ?Res\.?|S\.? ?Res\.?|H\.? ?R\.?|S\.?) ?(\d{1,5})\b')
CODE = {'HJRES': 'HJRES', 'SJRES': 'SJRES', 'HCONRES': 'HCONRES', 'SCONRES': 'SCONRES', 'SRES': 'SRES', 'HR': 'HR', 'S': 'S'}
NO = re.compile(r'(?i)\b(did not|not (?:agreed|adopted|invoked|confirmed|approved|passed)|was not|failed|rejected|not agree)\b')


def lines(content):
    c = re.sub(r'(?i)<br\s*/?>|</(p|li|h\d|div|tr)>', '\n', content)
    c = html.unescape(re.sub(r'<[^>]+>', '', c)).replace('\xa0', ' ').replace('’', "'")
    return [x for x in (re.sub(r'\s+', ' ', y).strip() for y in c.split('\n')) if x]


def parse_post(p):
    """-> {'d': date the session began, 'entries': [{d, t, x, more}] oldest first, 'plan': [...]}"""
    m = re.search(r'(\w+) (\d{1,2})(?:st|nd|rd|th)?\b.*?(\d{4})', re.sub(r'^\w+day,? ', '', html.unescape(p['title']['rendered'])))
    if not m or m[1] not in MONTHS:
        return None
    day = dt.date(int(m[3]), MONTHS[m[1]], int(m[2]))
    slug = dt.date.fromisoformat(p['date'][:10])
    if 0 < abs((slug - day).days) <= 1 and slug.strftime('%A') in p['title']['rendered']:
        day = slug                      # headline typo such as "Thursday, September 16"
    entries, head, plan, tail = [], [], [], False
    ls = lines(p['content']['rendered'])
    for i, l in enumerate(ls):
        if re.match(r'^[*_-]{4,}$', l):
            tail = sum(bool(TIMED.match(x)) for x in ls[i + 1:]) < 3     # some logs have a rule halfway down
            continue
        t = TIMED.match(l)
        if t and not tail:
            mins = (int(t[1]) % 12 + (12 if t[3].lower() == 'p' else 0)) * 60 + int(t[2])
            entries.append({'m': mins, 'x': t[4], 'more': []})
        elif tail:
            plan.append(l)
        elif not entries:
            head.append(l)              # wrap-up notes typed above the log: tomorrow's plan, tonight's filings
        else:
            entries[-1]['more'].append(l)
    entries.reverse()
    date_entries(entries, day)
    return {'d': day.isoformat(), 'url': p['link'], 'mod': p['modified_gmt'] + 'Z', 'entries': entries, 'head': head, 'plan': plan}


def date_entries(es, day):
    """Fix a.m./p.m. slips, then roll to the next date when the log passes midnight."""
    for i, e in enumerate(es):
        prev = es[i - 1]['m'] if i else None
        nxt = es[i + 1]['m'] if i + 1 < len(es) else None
        flip = (e['m'] + 720) % 1440
        if prev is not None and nxt is not None and prev <= nxt and not prev <= e['m'] <= nxt and prev <= flip <= nxt:
            e['m'] = flip
    d, prev = day, None
    for e in es:
        if prev is not None and prev >= 19 * 60 and e['m'] < 9 * 60:
            d += dt.timedelta(days=1)
        prev = e['m']
        e['d'], e['t'] = d.isoformat(), '%02d:%02d' % divmod(e.pop('m'), 60)


# ---------- reading an entry ----------

def measures(s):
    out = []
    for m in NUM.finditer(s):
        k = CODE.get(re.sub(r'[ .]', '', m[1]).upper())
        if k:
            out.append(f'{k}-{m[2]}')
    return out


def words(s):
    return {w for w in re.findall(r'[a-z]{4,}', s.lower())} - {
        'senate', 'united', 'states', 'nomination', 'motion', 'cloture', 'proceed', 'house', 'amendment', 'invoke',
        'legislative', 'vehicle', 'with', 'from', 'that', 'this', 'district', 'judge', 'year', 'fiscal', 'following', 'resolution'}


def one_off(a, b):
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def surname(n):
    return re.sub(r',? (Jr\.?|Sr\.?|I{2,3}|IV)$', '', n).split()[-1].lower()


PERSON = re.compile(
    r"((?:[A-Z][\w.'-]*,? ){1,4}?(?:[A-Z][\w'-]+)(?:,? (?:Jr\.?|Sr\.?|I{2,3}|IV))?)(?:,? of [A-Z][\w ]+?)?,? (?:(?:to )?b[ey]|for(?= United)) (.+)")
LEAD = re.compile(r'^(?:(?:the|nominations? of|confirmation of|motion to invoke|cloture on|on|executive calendar|calendar|exec\.? cal(?:endar)?\.?|#\d+,?|\d+\.) ?)+', re.I)


def resolve(s, items, home, aliases):
    """Find which item a phrase refers to. Returns (key, new item fields or None)."""
    s = re.sub(r' ?[“"][^”"]*[”"]', '', s)      # Walter “Jay” Clayton
    bloc = re.search(r'(?i)en bloc|executive resolution', s)
    nums = [home(k) for k in measures(s)]
    # Cloture is all but never filed on an ordinary S.Res., so a bare one is an en bloc nominations resolution.
    if nums and nums[0].startswith('SRES-') and nums[0] not in items and (bloc or re.match(r'S\. ?Res\. ?\d+\W*$', s.strip())):
        n = nums[0][5:]
        typo = [k for k in items if k.startswith('ENBLOC') and one_off(k[7:], n)]
        return (typo[0], None) if typo else ('ENBLOC-' + n, {})
    if bloc or (nums and nums[0].startswith('ENBLOC')):
        hit = [k for k in nums if k.startswith('ENBLOC')]
        if hit:
            return hit[0], None
        live = [k for k in items if k.startswith('ENBLOC')]        # number mistyped or missing: newest package
        return (max(live, key=lambda k: int(k[7:])), None) if live and bloc else (None, None)
    if nums and nums[0] in items:
        return nums[0], None
    # Unknown number, one digit away from a bill whose name is in the text: a typo.
    low = s.lower()
    for k, i in items.items():
        n = re.sub(r'(?i) (act)?( of \d{4})?$', '', i['name']).lower()
        if nums and k.split('-')[0] == nums[0].split('-')[0] and one_off(k.split('-')[1], nums[0].split('-')[1]) and len(n) > 11 and n in low:
            return k, None
    if nums:
        m = re.search(r'\d(?: ?[-–:,(]|, the| ?– ?| )\s*(?:the )?(.+?)(?:\)|\.(?:\s|$)|, upon| by voice|$)', s[NUM.search(s).start():])
        return nums[0], {'name': m[1].strip(' .,') if m else ''}
    p = PERSON.search(LEAD.sub('', re.sub(r'(?i)^.*?(?=nominations? of|confirmation of|cloture on|confirmed )', '', s) or s))
    m = re.search(r"\b([A-Z][\w'-]+) nomination\b", s)
    name = p[1].strip(' ,') if p else m[1] if m else None
    if name:
        name = re.sub(r'^(?:Confirmed|Executive|Calendar|Senate|The|Nominations?|Nomination|Exec\.?|Cal\.?) (?:of )?', '', name)
        sur = surname(name)
        def same(i):
            full, o = ' ' in name, surname(i['name'])
            return (o == sur or full and difflib.SequenceMatcher(None, o, sur).ratio() > .82) \
                and (not full or i['name'][:2].lower() == name[:2].lower())
        c = [k for k, i in items.items() if i['kind'] == 'nomination' and same(i)]
        c = c or [k for k in aliases if k[0] == sur] and [aliases[k] for k in aliases if k[0] == sur]
        if c:
            job = words(p[2]) if p else set()
            open_ = lambda k: any(not m['votes'] and 'end' not in m for m in items[k]['mot'])
            return max(c, key=lambda k: (len(job & words(items[k]['desc'])), open_(k))), None
        if p:
            return 'PRESS-' + re.sub(r'\W+', '-', p[1].strip(' ,').lower()), {
                'name': p[1].strip(' ,'), 'desc': f"{p[1].strip(' ,')}, to be {p[2].rstrip('. ')}"}
    return None, None


def stage_of(s, key, it, kind):
    if key.startswith(('PN', 'PRESS')):
        return 'nom'
    if key.startswith('ENBLOC'):
        # Two steps under one number: the resolution first, then the nominations it covers.
        done = any(e['s'] == 'execres' and e['o'] == 'yes' for e in it['ev'])
        return 'nom' if done else 'execres'
    if not re.search(r'(?i)con?[cu]*ur\b|discharge|passed|passage|proceed', s) and key.split('-')[0] in ('SJRES', 'HJRES', 'HCONRES') \
            and NO.search(s) and not any(e['s'] == 'mtp' and e['o'] == 'yes' for e in it['ev']) and key[0] == 'S':
        return 'mtp'                    # "did not agree to S.J.Res. 103": it never got past the motion to proceed
    if re.search(r'(?i)lay before', s) and re.search(r'(?i)house message', s):
        return 'hmsg'
    if re.search(r'(?i)motion to pro[ce]+d|pro[ce]+d to', s):
        return 'hmsg' if re.search(r'(?i)house message', s) else 'mtp'
    if re.search(r'(?i)con?[cu]*ur\b', s):
        return 'concur'
    if re.search(r'(?i)discharge', s):
        return 'discharge'
    if re.search(r'(?i)override|objections of the president|\bveto\b', s):
        return 'veto'
    if kind == 'filed' and [m for m in it.get('mot', []) if m['stage'] == 'mtp' and m['votes']][-1:] and \
            not [m for m in it['mot'] if m['stage'] == 'mtp' and m['votes']][-1]['votes'][-1]['ok'] and not any(e['s'] == 'mtp' and e['o'] == 'yes' for e in it['ev']):
        return 'mtp'                    # refiled after a failed vote, with "motion to proceed" left out
    if re.search(r'(?i)amendment(,? #?\d| to \w)', s) or re.search(r'(?i)substitute amendment', s) and kind in ('filed', 'cvote'):
        return 'amdt'
    return 'final'


def outcome(info, key, st, clo):
    """Decide from the tally and the threshold; the wording is full of 'did not vote'."""
    y, n = info['y'], info['n']
    if clo and not key.startswith(('PN', 'PRESS', 'ENBLOC')):
        return y >= 60
    if st == 'veto':
        return y * 3 >= (y + n) * 2
    return y > n or y == n and info['ok']       # a tie carries only with the Vice President


SIDE = re.compile(r'(?i)waive|to table|point of order|motion to commit|motion to recommit|reconsider the vote|suspend|proceed(?:ed)? to (?:legislative|executive) session')
ASK = re.compile(r'(?i)\b(object(?:ed|ion)|asked (?:for )?unanimous consent|will vote|would vote|ask(?:ed)? for passage)\b')


def read(e):
    """Turn one log entry into raw claims: (kind, phrase, details)."""
    x, out = e['x'], []
    full = [x] + e['more']
    # --- petitions filed ---
    for i, l in enumerate(full):
        if re.search(r'(?i)please (?:also )?note|reminder', l):
            break                       # the outline recalling last night's petitions; see overnight()
        for m in re.finditer(r'(?i)\bfiled cloture(?: and [\w ]*?tree)?(?: filed cloture)?(?: on)?(?: the (?=motion|nomination|en bloc))?[ :]*(.*?)(?=(?:\. (?:He|She|Senat|Major)\b)|$)', l):
            obj = m[1].strip()
            if re.match(r'(?i)(the )?(motion)? ?and filled|^the motion\b(?! to)', obj) or not obj and not l.endswith(':'):
                obj = l                 # "called up S. 4668, motion to concur ..., filed cloture on the motion"
            if re.search(r'(?i)following|^[.: ]*$', obj):
                rest = re.sub(r'(?i)^.*?following[^:.]*[:.]+\s*', '', obj).strip()
                kids = ([rest] if len(rest) > 8 else []) + full[i + 1:]
                for k in kids:
                    if re.search(r'(?i)filled|not voting|spoke|received|reading|adopted|agreed|passed|discharged|asked|further|post-cloture', k) or 'filed' in k:
                        break
                    out.append(('filed', re.sub(r'^\d+\. ', '', k), {}))
                break
            for part in re.split(r',? and (?=the en bloc|the nomination|the motion|on )', obj):
                out.append(('filed', part, {}))
    if out and not TALLY.search(x):
        return out
    if re.search(r'(?i)(withdr[ae]w|withdrew) the cloture|cloture (motion|petition)s? .*withdrawn', x):
        out.append(('withdrawn', x, {}))
    # --- results ---
    lead = x
    if SIDE.search(lead):
        return out
    t = TALLY.search(lead)
    voice = re.search(r'(?i)voice vote|unanimous consent', lead)
    if t and not ASK.search(lead[:t.start()]) and int(t[1]) + int(t[2]) <= 100 and int(t[1]) + int(t[2]) > 50:
        clo = re.search(r'(?i)invok|cloture (?:vote|on)', lead)
        ok = not NO.search(lead)
        if re.search(r'(?i)amendment #?\d', lead) and not clo and not re.search(r'(?i)concur|passed|as amended', lead):
            return out                  # individual amendment votes are not tracked live
        out.append(('cvote' if clo else 'vote', lead, {'y': int(t[1]), 'n': int(t[2]), 'ok': ok}))
    elif voice and not ASK.search(lead) and re.search(r'(?i)agreed to|adopted|confirmed|passed|concur', lead):
        out.append(('voice', lead, {'ok': not NO.search(lead)}))
    elif re.search(r'(?i)\b(?:now|currently|began|begins?|started)\b.{0,12}\b(?:voting|(?:roll ?call )?vote)\b', lead) and not re.search(r'(?i)amendment #?\d', lead):
        out.append(('voting', lead, {'clo': bool(re.search(r'(?i)cloture', lead))}))
    return out


def overnight(p, posts):
    """Each morning's outline lists petitions filed at the last sitting, some never logged live."""
    before = [q['d'] for q in posts if q['d'] < p['d']]
    out = []
    recap = next((e['more'] for e in p['entries'][:2] if 'convene' in e['x'].lower()), [])
    for d, rows in ((before[-1:], recap), (before[-1:], p['plan']), ([e['d'] for e in p['entries'][-1:]], p['head'])):
        claims = listed(rows)
        if claims and d:
            out.append({'d': d[0], 't': None, 'x': '', 'claims': claims})
    return out


def listed(rows):
    out, on = [], False
    for l in rows:
        if re.search(r'(?i)(filed cloture|cloture (?:was|has been|were)? ?filed)\b.*(following|:$)', l):
            on = True
        elif on and (NUM.search(l) or re.search(r'(?i) (to )?be |en bloc', l)) and not re.search(r'(?i)\bwill\b|vote|further|filed', l):
            out.append(('filed', re.sub(r'^\d+\. ', '', l), {}))
        elif on:
            on = False
    return out


# ---------- sittings and schedules ----------

WD = 'Monday Tuesday Wednesday Thursday Friday Saturday Sunday'.split()
CLOCK = re.compile(r'(\d{1,2})(?::(\d\d))? ?(?:([ap])\.? ?m\b|(noon))', re.I)


def hhmm(s):
    m = CLOCK.search(s)
    return '%02d:%s' % (int(m[1]) % 12 + (12 if m[4] or m[3].lower() == 'p' else 0), m[2] or '00') if m else None


def sitting(p):
    """(day record, next convening) as the log tells it, for when senate.gov has not caught up."""
    es = p['entries']
    if not es:
        return None, None
    start = next((e for e in es if re.search(r'(?i)\bconvened\b', e['x'])), es[0])
    pf = len(es) < 4 and any('pro forma' in e['x'].lower() for e in es) and not any(TALLY.search(e['x']) for e in es)
    d = {'d': p['d'], 'open': start['t'], 'min': 0 if pf else 60 * len(es) or 60, 'pf': pf, 'close': None, 'src': 'press'}
    if pf:
        return {**d, 'close': f"{es[-1]['d']}T{es[-1]['t']}"}, None
    for e in reversed(es[-6:]):
        if not re.search(r'(?i)\badjourn(?:ed|s)\b|(?:stands|is|stood) in recess until .*(?:tomorrow|day\b)|\brecessed until .*(?:tomorrow|day\b)|^the senate (?:will )?(?:re)?convenes? .*(?:tomorrow|day\b)', e['x']) \
                or re.search(r'(?i)spoke|asked|motion to adjourn', e['x']):
            continue
        d['close'] = f"{e['d']}T{e['t']}"
        m = re.search(r'(?i)(?:until|at|reconvene|convene)[^.]{0,12}?(\d{1,2}(?::\d\d)? ?(?:[ap]\.? ?m\b|noon))\.?(?:[^.]{0,20}?)\b(tomorrow|%s)' % '|'.join(WD), e['x']) \
            or re.search(r'(?i)convene on (?P<w>%s)[^.]*? at (?P<t>\d{1,2}(?::\d\d)? ?(?:[ap]\.? ?m\b|noon))' % '|'.join(WD), e['x'])
        if not m or 'pro forma' in e['x'].lower():
            return d, None
        t, w = (m['t'], m['w']) if 'w' in m.groupdict() else (m[1], m[2])
        n = dt.date.fromisoformat(p['d']) + dt.timedelta(days=1)
        if w.lower() != 'tomorrow':
            while n.strftime('%A').lower() != w.lower():
                n += dt.timedelta(days=1)
            mon = re.search(w + r',? (?:the )?(%s)\.? (\d+)' % '|'.join(MONTHS), e['x'], re.I)
            if mon and MONTHS[mon[1].title()] != n.month or mon and int(mon[2]) - n.day >= 7:
                n = dt.date(n.year + (MONTHS[mon[1].title()] < n.month), MONTHS[mon[1].title()], int(mon[2]))
        return d, {'d': n.isoformat(), 'open': hhmm(t)}
    return d, None


VOTE = re.compile(r'(?i)\bvotes?\b|^votes:')
STEP = re.compile(r'(?i)^(?:\d+\. ?|[-•*] ?)?(?:confirmation|(?:the )?motion to (?:invoke|proceed|concur|discharge)|passage|adoption|cloture on)')


def announced(p):
    """Votes set for this sitting: the morning outline, then anything locked in during the day."""
    def group(rows, always):
        out, head = [], None
        for l in rows:
            if STEP.match(l) and head:
                out.append(f"{head.rstrip(':. ')}: {re.sub('^[0-9]+[.] ?', '', l)}")
            elif VOTE.search(l) and (always or CLOCK.search(l)) and not re.search(r'(?i)not voting|voted|did not vote|cloture was filed|by a vote', l):
                head = l
                if NUM.search(l) or re.search(r'(?i)nomination|confirmation|to be ', l):
                    out.append(l)
            elif not STEP.match(l):
                head = None
        return out
    votes, later = group(p['plan'], True), []
    for e in p['entries']:
        x = e['x']
        if re.search(r'(?i)locked in|(?:unanimous )?consent .*\bvotes?\b.*|will vote|votes? (?:will|scheduled)', x) and not TALLY.search(x) \
                and not re.search(r'(?i)object|adjourn|convene|in favor|against', x):
            later += group([x] + e['more'], False)
    return {'for': p['d'], 'posted': p['d'], 'url': p['url'], 'votes': votes + later, 'open': None, 'pf': []}


# ---------- merging ----------

def merge(items, posts, new_item, home, today, settled=None):
    """Add provisional events from the last two sittings that the official record lacks."""
    aliases, stats = {}, {'added': [], 'voting': None}
    settled = settled or {'filed': '', 'vote': '', 'voice': ''}
    n = 0
    for p in posts:
        for e in p['entries'] + overnight(p, posts):
            for kind, phrase, info in e.get('claims') or read(e):
                if e['d'] < settled['filed' if kind in ('filed', 'withdrawn') else 'voice' if kind == 'voice' else 'vote']:
                    continue            # senate.gov has moved past this day: its record stands alone
                key, fresh = resolve(phrase, items, home, aliases)
                if not key and kind == 'cvote' and re.search(r'(?i)substitute|amendment', phrase):
                    only = [k for k, i in items.items() for m in i['mot'] if m['stage'] == 'amdt' and not m['votes'] and 'end' not in m
                            and not any(x['s'] == 'final' and x['o'] == 'yes' for x in i['ev'])]
                    key = only[0] if len(only) == 1 else None
                if not key and kind in ('vote', 'cvote') and stats['voting']:
                    # "The motion was not agreed to, 47-53": the entry before said what the vote was on.
                    key, phrase = stats['voting']['id'], stats['voting']['x']
                if not key:
                    continue
                known = key in items
                # Quick passages of measures nobody is tracking stay out, as in the official layer.
                if not known and (kind in ('voice', 'voting') or key.startswith('PRESS') and kind == 'withdrawn'):
                    continue
                st = stage_of(phrase, key, items.get(key) or {'ev': []}, kind)
                if 'y' in info:
                    info['ok'] = outcome(info, key, st, kind == 'cvote')
                near = lambda d: abs((dt.date.fromisoformat(d) - dt.date.fromisoformat(e['d'])).days) <= 1
                if kind in ('vote', 'cvote'):
                    # Same tally around the same date in the official roll calls: already covered, whatever the typos.
                    hit = any(v.get('num') and (v.get('y'), v.get('n')) == (info['y'], info['n'])
                              and (near(v['d']) if k == key else v['d'] == e['d'])
                              for k, i in items.items()
                              for v in ([w for m in i['mot'] for w in m['votes']] if kind == 'cvote' else i['ev']))
                    if hit:
                        continue
                if not known:
                    it = new_item(key) if not key.startswith('PRESS') else {
                        'id': key, 'kind': 'nomination', 'num': '', 'name': '', 'desc': '', 'hours': 2, 'maj': True,
                        'url': 'https://www.congress.gov/search?q=%7B%22source%22%3A%22nominations%22%7D', 'mot': [], 'ev': []}
                    it.update({a: b for a, b in (fresh or {}).items() if b})
                    it['src'] = 'press'
                    items[key] = it
                    if key.startswith('PRESS'):
                        aliases[(surname(it['name']), key)] = key
                it, mark = items[key], {'src': 'press', **({'at': e['t']} if e['t'] else {})}
                pets = [m for m in it['mot'] if m['stage'] == st]
                if kind == 'filed':
                    am = re.search(r'#?(\d{3,5}) to ', phrase) if st == 'amdt' else None
                    if not e['t'] and (any(not m['votes'] and 'end' not in m for m in pets) or any(m['filed'] >= e['d'] for m in pets)):
                        continue            # the outline repeats a petition we already have
                    if any(near(m['filed']) for m in pets):
                        for m in pets:
                            if near(m['filed']):
                                e['t'] and m['filed'] == e['d'] and m.setdefault('at', e['t'])
                        continue
                    n += 1
                    it['mot'].append({'id': f'p{n}', 'stage': st, 'filed': e['d'], 'by': 'Thune' if 'Thune' in e['x'] else '',
                                      'votes': [], **({'amdt': am[1]} if am else {}), **mark})
                elif kind == 'withdrawn':
                    for m in pets:
                        if not m['votes'] and 'end' not in m:
                            m['end'] = {'d': e['d'], 'how': 'withdrawn', **mark}
                elif kind == 'cvote':
                    open_ = [m for m in pets if not m['votes'] and 'end' not in m] or \
                            ([m for m in pets if not m['votes'][-1]['ok']] if pets and pets[-1]['votes'] else [])
                    v = {'d': e['d'], 'y': info['y'], 'n': info['n'], 'ok': info['ok'], **mark}
                    if open_:
                        open_[-1]['votes'].append(v)
                    elif not any(near(w['d']) for m in pets for w in m['votes']):
                        it['ev'].append({'d': e['d'], 's': st, 'o': 'cyes' if info['ok'] else 'cno', 'y': info['y'], 'n': info['n'], 'x': phrase[:300], **mark})
                    else:
                        continue
                elif kind in ('vote', 'voice'):
                    if any(x['s'] == st and x['o'] in ('yes', 'no') and near(x['d']) for x in it['ev']):
                        continue
                    ev = {'d': e['d'], 's': st, 'o': 'yes' if info['ok'] else 'no', **mark}
                    ev['x'] = phrase[:300]
                    if kind == 'vote':
                        ev.update({'y': info['y'], 'n': info['n']})
                    it['ev'].append(ev)
                elif kind == 'voting':
                    stats['voting'] = {'id': key, 's': st, 'clo': info['clo'], 'at': e['t'], 'd': e['d'], 'x': phrase}
                    continue
                stats['added'].append((e['d'], e['t'], key, st, kind, info.get('ok')))
                v = stats['voting']
                if v and v['id'] == key:
                    stats['voting'] = None
        last = p['entries'][-1] if p['entries'] else None
        if last and re.search(r'(?i)adjourned|stands in recess until .*tomorrow', last['x']):
            stats['voting'] = None
    v = stats['voting']
    if v:                               # a vote that finished without a parsed result must not linger
        tail = posts[-1]['entries']
        idx = max((i for i, e in enumerate(tail) if (e['d'], e['t']) == (v['d'], v['at'])), default=None)
        if posts[-1]['d'] != today or idx is None or any(TALLY.search(e['x']) for e in tail[idx:]):
            stats['voting'] = None
    return stats
