"""Hide each day's official records, rebuild the day from the Press Gallery log alone,
and compare with what the Senate later published. Usage: python3 tests/holdout.py [-v]"""
import copy, difflib, datetime, glob, json, os, sys, io, contextlib, re
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import update as U, press as P
rd = lambda n: open(os.path.join(U.CACHE, n), 'rb').read()
C, S, days, nxt = U.parse_days(rd('floor_schedule.xml')); year = 1786 + 2 * C + S
mo = U.parse_motions(rd(f'cloture_{C}.htm').decode('utf-8', 'replace'), S, year)
vo = U.parse_votes(rd(f'votes_{C}_{S}.xml'), C, S)
fl = []
for f in glob.glob(os.path.join(U.CACHE, 'floor', '*.xml')):
    fl += list(U.parse_floor(open(f, 'rb').read(), year))
posts = [P.parse_post(json.load(open(f))) for f in glob.glob(os.path.join(U.CACHE, 'press', '*.json'))]
posts = sorted((p for p in posts if p and p['d'][:4] == str(year)), key=lambda p: p['d'])
sur = lambda i: P.surname(i['name']) if i['kind'] == 'nomination' else i['id']
def facts(data, lo, hi):
    out = set()
    for i in data['items']:
        for m in i['mot']:
            if lo <= m['filed'] <= hi: out.add(('filed', sur(i), m['stage']))
            for v in m['votes']:
                if lo <= v['d'] <= hi and not v.get('uc'): out.add(('cloture vote', sur(i), m['stage'], v['ok'], v['y'], v['n']))
        for e in i['ev']:
            if lo <= e['d'] <= hi and e['s'] not in (None, 'other', 'amdt') and e['o'] in ('yes', 'no') and 'y' in e:
                out.add(('final vote', sur(i), e['s'], e['o'] == 'yes', e['y'], e['n']))
    return out
def build(cut, gallery):
    cutm = []
    for m in mo:
        if m['filed'] >= cut: continue
        m = copy.deepcopy(m); m['votes'] = [v for v in m['votes'] if v['d'] < cut]
        if 'end' in m and m['end']['d'] >= cut: del m['end']
        cutm.append(m)
    with contextlib.redirect_stderr(io.StringIO()):
        return U.build(C, S, copy.deepcopy(days), None, cutm, [v for v in vo if v['d'] < cut],
                       [f for f in fl if f[1] < cut], [], [], gallery, None)
truth = build('9999', [])
tot = {}
days_ = [p['d'] for p in posts if len(p['entries']) > 3]
for d in days_:
    # What the site would have shown by the next morning, with nothing official for the day itself.
    n = [p for p in posts if p['d'] > d][:1]
    g = [p for p in posts if p['d'] < d][-1:] + [p for p in posts if p['d'] == d] + n
    want, got = facts(truth, d, d), facts(build(d, g), d, d)
    sh = lambda n: (datetime.date.fromisoformat(d) + datetime.timedelta(n)).isoformat()
    near, near_got = facts(truth, sh(-1), sh(1)), facts(build(d, g), sh(-1), sh(1))
    for k in ('filed', 'cloture vote', 'final vote'):
        w, h = {x for x in want if x[0] == k}, {x for x in got if x[0] == k}
        # Spelling and after-midnight dating differ harmlessly: pair near-identical names, and filings one day apart.
        for x in list(w - h):
            m = [y for y in h - w if x[2:] == y[2:] and difflib.SequenceMatcher(None, x[1], y[1]).ratio() > .8 and '-' not in x[1]]
            if m: h.remove(m[0]); h.add(x)
        if k == 'filed':
            h -= {x for x in h - w if x in near}; w -= {x for x in w - h if x in near_got}
        t = tot.setdefault(k, [0, 0, 0]); t[0] += len(w & h); t[1] += len(w - h); t[2] += len(h - w)
        if '-v' in sys.argv:
            for x in sorted(w - h, key=str): print(d, 'MISSED', x)
            for x in sorted(h - w, key=str): print(d, 'EXTRA ', x)
for k, (a, b, c) in tot.items():
    print(f'{k:13} found {a:3} of {a+b:3} ({100*a/(a+b):.0f}%), not in official record: {c}')
