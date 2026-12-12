"""Planted-error tests for the plans-vs-bid-tab check (scripts/bidtab.py), on the public
Ogden 28th St Utility Improvements plans + its real bid tab (both from ogdencity.gov).

The real pair must come out clean. Then one bid-tab mistake is planted at a time (the kind
estimators say slip through) and each must be caught, never shown as MATCH.

Run: python tests/test_bidtab.py
"""
import copy, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import bidtab as B
import callouts as C

V = os.path.join(os.path.dirname(__file__), '..', 'test-drawings', 'validation3')
PLANS, BID = os.path.join(V, 'ogden-28th-utility.pdf'), os.path.join(V, 'ogden-28th-bidtab.pdf')
if not (os.path.exists(PLANS) and os.path.exists(BID)):
    sys.exit('SKIP: download the Ogden 28th St plans + bid tab into test-drawings/validation3 first')

doc, sl, pl = C.read(PLANS)
C.add_anchors(doc, sl, pl)
S = C.merge_structures(sl)
P = C.link_pipes(S, C.merge_pipes(pl))
BIDS = B.read_bid(BID)
fails = []


def check(name, cond):
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond:
        fails.append(name)


import re  # noqa: E402
import pymupdf  # noqa: E402
NOTES = [re.sub(r'\s+', ' ', b[4]).upper() for pg in pymupdf.open(PLANS) for b in pg.get_text('blocks')
         if re.search(r'ELLIP|EQUIV|ARCH', b[4], re.I)]


def run(bid):
    return B.compare(copy.deepcopy(bid), S, P, shape_notes=NOTES)


def row(rows, what):
    return next((r for r in rows if r['what'] == what), None)


def edit(item, **kw):
    b = copy.deepcopy(BIDS)
    for it in b:
        if it['item'] == item:
            it.update(kw)
    return b


# 0. the real pair
rows = run(BIDS)
storm = [r for r in rows if r['kind'] in ('pipe', 'structure')]
check('real: 55 bid items read (101-1xx, 201-218, 3xx)', len(BIDS) == 55)
# 15" is CHECK by design: 436 LF has no class on its label and no general note states the
# default class, so the class 3 / class 5 split cannot be confirmed from the plans alone
r15 = row(rows, '15" pipe')
check('real: 15" CHECK only because the default class is not stated',
      r15['status'] == 'CHECK' and 'no general note states the default' in r15['why'] and '(OFF)' not in r15['why']
      and abs(r15['plan'] - r15['bid']) <= 10)
check('real: every other storm line MATCH', storm and all(r['status'] == 'MATCH' for r in storm if r is not r15))
check('real: 7 storm lines (15", 45", 5 structure types)', len(storm) == 7)

# 1. a structure count typed wrong
r = row(run(edit('207', qty=4)), '2X3 CB')
check('2X3 CB bid 4, plans 5 -> DIFFERENT', r['status'] == 'DIFFERENT')

# 2. a whole structure line left out of the bid
r = row(run([i for i in BIDS if i['item'] != '211']), '72 MH')
check('72" MH line missing -> MISSING FROM BID', r and r['status'] == 'MISSING FROM BID')

# 3. a pipe size left out of the bid (the Fayetteville addendum question)
r = row(run([i for i in BIDS if i['item'] != '212']), '45" pipe')
check('45" pipe line missing -> MISSING FROM BID', r and r['status'] == 'MISSING FROM BID')

# 4. pipe length typo (440 -> 340)
r = row(run(edit('213', qty=340)), '15" pipe')
check('15" LF typo 440->340 -> DIFFERENT', r['status'] == 'DIFFERENT')

# 5. pipe length moderately off (560 -> 610 total)
r = row(run(edit('213', qty=490)), '15" pipe')
check('15" LF 8% high -> CHECK', r['status'] == 'CHECK')

# 6. right total, wrong class split (class 3 500 / class 5 60)
b = edit('213', qty=500)
for it in b:
    if it['item'] == '214':
        it['qty'] = 60
r = row(run(b), '15" pipe')
check('class split wrong, total right -> CHECK', r['status'] == 'CHECK' and '(OFF)' in r['why'])

# 7. a bid line for something the plans do not show
b = copy.deepcopy(BIDS) + [dict(item='299', desc='18" RCP STORM DRAIN CLASS III', qty=100.0, unit='LF')]
r = row(run(b), '18" pipe')
check('18" bid line not on plans -> NOT IN PLANS', r and r['status'] == 'NOT IN PLANS')

# 8. a combo box count typed wrong
r = row(run(edit('209', qty=2)), '4X6 COMBO BOX')
check('combo box bid 2, plans 3 -> DIFFERENT', r['status'] == 'DIFFERENT')

# no planted mistake may show MATCH
print('\nRESULT:', 'PASS' if not fails else f'FAIL ({len(fails)})')
sys.exit(1 if fails else 0)
