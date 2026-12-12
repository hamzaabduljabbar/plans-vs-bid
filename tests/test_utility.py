"""Water / utility items (keyed-note bubbles + station-tagged fitting callouts) on the public
Ogden 28th St plans with the real bid tab, plus planted bid errors.
Run: python -I tests/test_utility.py
"""
import copy
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
import bidtab as B  # noqa: E402

V = os.path.join(HERE, '..', 'test-drawings', 'validation3')
PLANS, BID = os.path.join(V, 'ogden-28th-utility.pdf'), os.path.join(V, 'ogden-28th-bidtab.pdf')
fails = []


def check(name, ok):
    print(('PASS ' if ok else 'FAIL ') + name)
    if not ok:
        fails.append(name)


def rows_for(items):
    t = tempfile.mkdtemp()
    csv = os.path.join(t, 'b.csv')
    import csv as _c
    with open(csv, 'w', newline='', encoding='utf-8') as h:
        w = _c.writer(h)
        w.writerow(['item', 'description', 'quantity', 'unit'])
        for i in items:
            w.writerow([i['item'], i['desc'], i['qty'], i['unit']])
    return {r['items'][0]['item']: r for r in B.run(PLANS, csv, os.path.join(t, 'o')) if r['kind'] == 'utility'}


BIDS = B.read_bid(BID)
real = rows_for(BIDS)
want = {'304': 'MATCH', '305': 'MATCH', '307': 'MATCH', '309': 'MATCH', '310': 'MATCH',   # hydrants, meters, valves, connections
        '303': 'DIFFERENT',      # remove valve box: bid 9, plans show 7 bubbles (a real question)
        '306': 'CHECK'}          # 8" water main: drawn, no length printed
for item, st in want.items():
    r = real.get(item)
    check(f'real: item {item} {r and r["what"][:35]} -> {st} (got {r and r["status"]}, plan {r and r["plan"]})', r and r['status'] == st)
check('real: sewer manhole adjustments are not matched to new storm manholes', '122' not in real)


def planted(item, qty):
    b = copy.deepcopy(BIDS)
    for i in b:
        if i['item'] == item:
            i['qty'] = qty
    return rows_for(b)[item]['status']


check('planted: 8 gate valves instead of 9 -> DIFFERENT', planted('307', 8) == 'DIFFERENT')
check('planted: 4 meters instead of 5 -> DIFFERENT', planted('305', 4) == 'DIFFERENT')
check('planted: 4 hydrants instead of 3 -> DIFFERENT', planted('310', 4) == 'DIFFERENT')

# sewer + water with quantity-tagged bubbles: Lincoln Ave 25th-26th (Ogden, 2025), real bid tab
U = os.path.join(HERE, '..', 'test-drawings', 'utility')


def run_set(name):
    t = tempfile.mkdtemp()
    return {r['what']: r for r in B.run(os.path.join(U, name + '-plans.pdf'), os.path.join(U, name + '-bidtab.pdf'),
                                       os.path.join(t, 'o')) if r['kind'] != 'other'}


if os.path.exists(os.path.join(U, 'lincoln-plans.pdf')):
    L = run_set('lincoln')
    for what, st in (('10" SDR 35', 'MATCH'), ('8"SDR 35', 'MATCH'), ("5' SSMH", 'MATCH'), ('CLEANOUT', 'MATCH'),
                     ('12" BUTTERFLY VALVE', 'MATCH'), ('RAISE & COLLAR SSMH', 'MATCH'), ('RELOCATE WATER METER', 'MATCH'),
                     ("4' SSMH", 'DIFFERENT'),                      # plans bubble 2 (STA 14+78, 11+37), bid 1
                     ('12" DUCTILE IRON CLASS 350 PIPE', 'CHECK')):  # 640 lf tagged in two views
        r = L.get(what)
        check(f'lincoln: {what} -> {st} (got {r and r["status"]}, plan {r and r["plan"]}, bid {r and r["bid"]})', r and r['status'] == st)
    # paving / concrete from quantity tags
    for what, st in (('3" "WARPED" HMA', 'MATCH'), ('4" HMA/12" UTBC', 'MATCH'), ('6" CONCRETE SIDEWALK', 'MATCH'),
                     ('REMOVE CONCRETE APRON', 'MATCH'), ('DEMO CONCRETE FLATWORK', 'MATCH'),
                     ('REMOVE ASPHALT', 'CHECK')):                  # bubbles without tags: incomplete, never MATCH
        r = L.get(what)
        check(f'lincoln surface: {what} -> {st} (got {r and r["status"]}, plan {r and r["plan"]}, bid {r and r["bid"]})', r and r['status'] == st)
if os.path.exists(os.path.join(U, 'jefferson-plans.pdf')):
    J = run_set('jefferson')
    r = J.get('REMOVE CONCRETE PAVEMENT')
    check(f'jefferson: concrete pavement not matched to the asphalt note ({r and r["why"][:70]})', r and 'ASPHALT' not in r['why'].upper())
    for what in ('12" BUTTERFLY VALVE (CLASS 250)', '16" BUTTERFLY VALVE (CLASS 250)'):   # "(2) 16\" BF VALVE" callouts
        r = J.get(what)
        check(f'jefferson: {what} -> MATCH (got {r and r["status"]}, plan {r and r["plan"]})', r and r['status'] == 'MATCH')
if os.path.exists(os.path.join(U, '4275s-plans.pdf')):
    F = run_set('4275s')
    r = next((v for k, v in F.items() if 'FIRE HYDRANT' in k.upper()), None)
    check(f'4275s: hydrant bubbled twice at one hydrant -> CHECK, not DIFFERENT (got {r and r["status"]})', r and r['status'] == 'CHECK')
    check('4275s: "3/8\" MINUS ... PIPE BEDDING SAND" is not 8" pipe', not any(k == '8" pipe' for k in F))
print('\nRESULT:', 'PASS' if not fails else f'FAIL ({len(fails)})')
sys.exit(1 if fails else 0)
