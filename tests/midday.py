"""Rebuild the board as it would have stood partway through a past day: official records stop the
night before, and only Press Gallery entries typed by the given minute are used.

    python3 tests/midday.py                          run the checks
    python3 tests/midday.py 2026-12-16T15:20 DIR     write a viewable copy of the site to DIR
"""
import contextlib, copy, datetime as dt, glob, io, json, os, re, shutil, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, ROOT)
import press as P, update as U
rd = lambda n: open(os.path.join(U.CACHE, n), 'rb').read()


def freeze(stamp):
    day = stamp[:10]
    U.now_eastern = lambda: dt.datetime.fromisoformat(stamp)
    c, s, days, _ = U.parse_days(rd('floor_schedule.xml'))
    year = 1786 + 2 * c + s
    motions = []
    for m in U.parse_motions(rd(f'cloture_{c}.htm').decode('utf-8', 'replace'), s, year):
        if m['filed'] < day:
            m['votes'] = [v for v in m['votes'] if v['d'] < day]
            if 'end' in m and m['end']['d'] >= day:
                del m['end']
            motions.append(m)
    votes = [v for v in U.parse_votes(rd(f'votes_{c}_{s}.xml'), c, s) if v['d'] < day]
    floor = [x for f in glob.glob(os.path.join(U.CACHE, 'floor', '*.xml')) for x in U.parse_floor(open(f, 'rb').read(), year) if x[1] < day]
    logs = []
    for f in glob.glob(os.path.join(U.CACHE, 'press', '*.json')):
        p = P.parse_post(json.load(open(f, encoding='utf-8')))
        if p and str(year) <= p['d'] <= day:
            if p['d'] == day:
                p['entries'], p['head'] = [e for e in p['entries'] if e['d'] + 'T' + e['t'] <= stamp], []
            if p['entries']:
                logs.append(p)
    logs.sort(key=lambda p: p['d'])
    posts = []
    for f in glob.glob(os.path.join(U.CACHE, 'posts', '*.html')):
        y, m, d = re.search(r'(\d{4})_(\d+)_(\d+)', os.path.basename(f)).groups()
        q = U.parse_post(open(f, 'rb').read(), f'https://www.democrats.senate.gov/{y}/{m}/{d}/x')
        if q and q['posted'] < day:
            posts.append(q)
    with contextlib.redirect_stderr(io.StringIO()):
        data = U.build(c, s, [d for d in days if d['d'] < day], None, motions, votes, floor,
                       U.parse_recess(rd(f'recess_{year}.xml')), sorted(posts, key=lambda q: q['posted']), logs[-U.PRESS_LIVE:], day)
    data['logs'], data['sessions'] = [p['d'] for p in logs], [f'{c}-{s}']
    return data, logs


def check():
    bad = 0

    def eq(got, want, name):
        nonlocal bad
        if got != want:
            bad += 1
            print('FAIL', name, '\n   got ', got, '\n   want', want)
    d, _ = freeze('2026-12-16T15:20')
    it = {i['name']: i for i in d['items']}
    eq((d['days'][-1]['d'], d['days'][-1]['close']), ('2026-12-16', None), 'sitting in progress')
    eq([m['stage'] for m in it['Farm, Food, and National Security Act of 2026']['mot'] if m.get('src')], [], 'outline text is not a new petition')
    axt = it['Philip Axt']
    eq([(v['y'], v['n'], v.get('src')) for v in axt['mot'][-1]['votes']], [(49, 47, 'press')], 'cloture vote at 12:22')
    eq([(e['o'], e['y'], e['n'], e.get('src')) for e in axt['ev'] if e['s'] == 'nom'], [('yes', 51, 47, 'press')], 'confirmed at 3:00')
    eq((d['voting'] or {}).get('clo'), True, 'cloture vote under way at 3:02')
    d, _ = freeze('2026-12-16T15:55')
    eq(d['voting'], None, 'vote closed at 3:50')
    d, _ = freeze('2026-12-16T23:50')
    new = sorted(i['name'] for i in d['items'] if any(m.get('src') and m['filed'] == '2026-12-16' for m in i['mot']))
    print('petitions seen by 11:50 p.m. Dec 16:', new)
    eq(len(new) >= 4, True, 'evening petitions appear the same night')
    d, _ = freeze('2026-12-02T14:00')
    eq([m.get('src') for i in d['items'] if i['id'] == 'ENBLOC-979' for m in i['mot']], ['press'], 'en bloc petition appears at 1:21')
    print(f'{bad} midday checks failed' if bad else 'all midday checks passed')
    return bad


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(bool(check()))
    data, logs = freeze(sys.argv[1])
    out = sys.argv[2]
    shutil.copytree(os.path.join(ROOT, 'site'), out, ignore=shutil.ignore_patterns('*.json', 'log'))
    os.makedirs(os.path.join(out, 'log'))
    for p in logs:
        U.write(os.path.join(out, 'log', p['d'] + '.json'), p)
    U.write(os.path.join(out, 'data.json'), data)
    app = open(os.path.join(out, 'app.js'), encoding='utf-8').read()
    app = re.sub(r"const eastern = .*", f"const eastern = () => '{sys.argv[1][:10]}';", app)
    open(os.path.join(out, 'app.js'), 'w', encoding='utf-8').write(app)
