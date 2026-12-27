"""Senate committee of jurisdiction for each item on the board.

Order of preference, recorded in item['cmteBy']:
  referral   the Senate's own referral: GovInfo bill status for measures, senate.gov for nominations
  agency     nominations: the committee that handles that agency. senate.gov drops the referral
             from its lists once a nominee is confirmed, so older ones are matched this way
  subject    measures never referred in the Senate, or bills whose text was swapped for something
             else (the official referral is then about the old text): set by hand in BY_HAND
  house      never referred in the Senate: the Senate counterpart of the House committee

To correct an item, add it to BY_HAND.
"""
import concurrent.futures as cf
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

NOMS = 'https://www.senate.gov/legislative/LIS/nominations/'
BILLS = 'https://www.govinfo.gov/bulkdata/BILLSTATUS'
LISTS = {'NomCivilianPendingCalendar': 3600, 'NomCivilianPendingCommittee': 21600, 'NomCivilianConfirmed': 21600,
         'NomFailedOrReturned': 86400, 'NomWithdrawn': 86400}

# The letters inside the Senate's own committee codes (SSJU00 and so on).
CODES = {'AF': 'Agriculture', 'AP': 'Appropriations', 'AS': 'Armed Services', 'BK': 'Banking', 'BU': 'Budget',
         'CM': 'Commerce', 'EG': 'Energy', 'EV': 'Environment', 'FI': 'Finance', 'FR': 'Foreign Relations',
         'HR': 'HELP', 'GA': 'Homeland Security', 'IA': 'Indian Affairs', 'IN': 'Intelligence', 'JU': 'Judiciary',
         'RA': 'Rules', 'SB': 'Small Business', 'VA': 'Veterans'}

BY_HAND = {
    # Text replaced: the official referral belongs to the original bill.
    '119/HR-1520': 'AP', '119/HR-2913': 'AP', '119/HR-6500': 'AP',
    '119/HR-2290': 'FI HR',                 # health care extenders
    '119/HR-2347': 'EV EG',                 # permitting reform
    '119/HR-5334': 'BK',                    # Russia sanctions; S. 5025 and S. 1241 went to Banking
    '119/S-1353': 'JU IN',                  # FISA extension
    '119/S-1383': 'RA',                     # SAVE Act; S. 128 went to Rules
    # Placed straight on the calendar: companion bill's committee, or the subject.
    '119/S-4344': 'JU IN',                  # FISA; S. 4342 went to Intelligence
    '119/S-5271': 'RA',                     # voter ID; S. 4155
    '119/S-3627': 'HR',
    '119/HR-185': 'JU',                     # Epstein files; S. 5005
    '119/HR-7008': 'GA',                    # insider trading; S. 4134
    '119/HR-6644': 'BK',                    # housing
    '119/HR-9340': 'EG',                    # ratepayers; S. 5028
    '119/HJRES-142': 'GA',                  # D.C. tax; S.J. Res. 102
    '119/HJRES-210': 'EV', '119/HJRES-213': 'EV',      # S.J. Res. 209 and 210
}

# First match wins. Searched in "<agency> | <position>".
AGENCY = [(re.compile(rx, re.I), c) for rx, c in (
    (r'transportation security administration', 'CM GA'),
    (r'national reconnaissance office', 'AS IN'),
    (r'national intelligence|central intelligence|counterterrorism center', 'IN'),
    (r'drug control policy', 'JU'),
    (r'council of economic advisers', 'BK'),
    (r'office of management and budget', 'GA BU'),
    (r'trade representative', 'FI'),
    (r'environmental quality', 'EV'),
    (r'science and technology policy', 'CM'),
    (r'executive office of the president', 'GA'),
    (r'indian health service|indian affairs|indian gaming', 'IA'),
    (r'tax court|social security|international trade commission', 'FI'),
    (r'sentencing commission|the judiciary|department of justice|circuit judge|district judge|justice of the supreme|'
     r'attorney general|united states (attorney|marshal)|citizenship and immigration', 'JU'),
    (r'federal transit|financial research|housing and urban|consumer financial|export-import|federal reserve|'
     r'securities and exchange|credit union|deposit insurance|housing finance|comptroller of the currency', 'BK'),
    (r'farm credit|agricultural mortgage|commodity futures|department of agriculture', 'AF'),
    (r'coast guard|national aeronautics|surface transportation|maritime|consumer product|federal trade commission|'
     r'communications commission|national transportation safety|department of transportation|amtrak', 'CM'),
    (r'commerce for (industry and security|export)', 'BK'),
    (r'commerce for (international trade)', 'FI'),
    (r'department of commerce', 'CM'),
    (r'nuclear regulatory|environmental protection|tennessee valley|fish and wildlife|chemical safety', 'EV'),
    (r'energy regulatory|department of energy|department of the interior', 'EG'),
    (r'medicare|department of the treasury|(deputy )?secretary of health and human services', 'FI'),
    (r'health and human services|public health|centers for disease|food and drug|department of (labor|education)|'
     r'labor relations board|mediation|occupational safety|equal employment|national endowment|science foundation|'
     r'museum|library services', 'HR'),
    (r'election commission|government publishing|librarian of congress', 'RA'),
    (r'small business', 'SB'),
    (r'veterans', 'VA'),
    (r'postal|merit systems|office of special counsel|federal labor relations|archiv|government ethics|'
     r'personnel management|homeland security|emergency management|general services|accountability office', 'GA'),
    (r'department of state|ambassador|foreign service|development bank|bank for reconstruction|african development|'
     r'inter-american|millennium challenge|peace corps|monetary fund|international development|global media', 'FR'),
    (r'department of (defense|war)|secretary of (the )?(army|navy|air force|defense|war)|'
     r'\b(general|admiral|lieutenant general|vice admiral)$|appointment .* (army|navy|air force|marine)|to be (general|admiral)', 'AS'),
)]

HOUSE = {'ag': 'AF', 'ap': 'AP', 'as': 'AS', 'ba': 'BK', 'bu': 'BU', 'ed': 'HR', 'if': 'CM', 'fa': 'FR', 'hm': 'GA',
         'ha': 'RA', 'ii': 'EG', 'ju': 'JU', 'go': 'GA', 'sy': 'CM', 'sm': 'SB', 'pw': 'EV', 'vr': 'VA', 'wm': 'FI', 'ru': 'RA'}


def by_agency(agency, position):
    hay = f'{agency or ""} | {position or ""}'
    return next((c.split() for rx, c in AGENCY if rx.search(hay)), [])


def load_nominations(cached):
    """PN -> {'org', 'what', 'c': [official committee codes]}"""
    out = {}
    for name, age in LISTS.items():
        try:
            root = ET.fromstring(cached(f'noms/{name}.xml', f'{NOMS}{name}.xml', age))
        except (OSError, ET.ParseError) as e:
            print(f'  ! nominations list {name} unavailable:', e, file=sys.stderr)
            continue
        for x in root.iter('Nomination'):
            pn = (x.findtext('NominationDisplayNumber') or '').strip()
            codes = [(c.text or '')[2:4] for c in x.iter('SenateCommitteeCode')]
            new = {'org': x.findtext('Organization'), 'what': ' '.join((x.findtext('ReportingDescription') or '').split()).split(', to be ', 1)[-1],
                   'c': [c for c in dict.fromkeys(codes) if c in CODES]}
            if pn and (pn not in out or new['c']):
                out[pn] = new
    return out


def bill_status(body):
    bill = ET.fromstring(body).find('bill')
    sen, house = [], []
    for c in bill.findall('committees/item'):
        code = (c.findtext('systemCode') or '')[2:4]
        if c.findtext('chamber') == 'Senate' and code.upper() in CODES:
            sen.append(code.upper())
        elif c.findtext('chamber') == 'House' and code in HOUSE:
            house.append(HOUSE[code])
    return list(dict.fromkeys(sen)), list(dict.fromkeys(house))


def tag(items, congress, cached, memory):
    """Set item['cmte'] and item['cmteBy']. `memory` is a file that keeps official referrals after senate.gov drops them."""
    try:
        with open(memory, encoding='utf-8') as f:
            known = json.load(f)
    except (OSError, ValueError):
        known = {}
    was = json.dumps(known, sort_keys=True)
    noms = load_nominations(cached)
    for pn, n in noms.items():
        if n['c']:
            known[f'{congress}/{pn}'] = n['c']

    def nominee(pn, desc=''):
        if f'{congress}/{pn}' in BY_HAND:
            return BY_HAND[f'{congress}/{pn}'].split(), 'agency'
        if known.get(f'{congress}/{pn}'):
            return known[f'{congress}/{pn}'], 'referral'
        n = noms.get(pn, {})
        return by_agency(n.get('org'), n.get('what') or desc), 'agency'

    def measure(it):
        key = f"{congress}/{it['id']}"
        if key in BY_HAND:
            return BY_HAND[key].split(), 'subject'
        if known.get(key) and not it.get('vehicle'):
            return known[key], 'referral'
        p, n = it['id'].lower().split('-')
        try:
            sen, house = bill_status(cached(f'bills/{congress}{p}{n}.xml', f'{BILLS}/{congress}/{p}/BILLSTATUS-{congress}{p}{n}.xml', 43200))
        except (OSError, ET.ParseError, AttributeError) as e:
            print(f"  ! no bill status for {it['id']}:", e, file=sys.stderr)
            sen, house = [], []
        if re.search(r'(?i)appropriations|continuing resolution', it['name']):
            return ['AP'], 'subject' if 'AP' not in sen else 'referral'
        if it.get('vehicle'):
            return [], 'subject'            # the referral is about the replaced text; wait for BY_HAND
        if sen:
            known[key] = sen
            return sen, 'referral'
        house = [c for c in house if c != 'BU'] or house
        return (house, 'house') if len(house) == 1 else ([], 'house')

    def one(it):
        if it['kind'] == 'enbloc':
            for n in it.get('nominees', []):
                n[2:] = [' '.join(nominee(n[1])[0])]
            return list(dict.fromkeys(c for n in it.get('nominees', []) for c in n[2].split())), 'nominees'
        return nominee(it['id'], it['desc']) if it['kind'] == 'nomination' else measure(it)

    with cf.ThreadPoolExecutor(4) as ex:
        for it, (codes, how) in zip(items, ex.map(one, items)):
            it['cmte'], it['cmteBy'] = sorted(codes, key=lambda c: CODES[c]), how
            if not codes:
                print(f"  ! no committee for {it['id']} {it['name'][:50]}", file=sys.stderr)
    if json.dumps(known, sort_keys=True) != was:
        os.makedirs(os.path.dirname(memory), exist_ok=True)
        with open(memory, 'w', encoding='utf-8') as f:
            json.dump(known, f, sort_keys=True)
