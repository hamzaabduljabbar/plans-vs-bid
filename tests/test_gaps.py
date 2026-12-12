"""Gap-closing checks on real public Ogden sets (Dec 12):
water-main run labels with no slope, curly-quote bid tabs, sheets that name a size but print no
length, fire lines / couplers / air valves, service lines drawn with no length, tons -> area,
base volume from the bid's own layered lines, and plan notes with no bid line.
Run: python -I tests/test_gaps.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
import bidtab as B  # noqa: E402

U = os.path.join(HERE, '..', 'test-drawings', 'utility')
BID = os.path.join(HERE, '..', 'test-drawings', 'bid')
fails = []


def check(name, ok):
    print(('PASS ' if ok else 'FAIL ') + name)
    if not ok:
        fails.append(name)


def run(plans, bid):
    import tempfile
    return B.run(plans, bid, tempfile.mkdtemp())


def find(rows, text, kind=None):
    return next((r for r in rows if text.upper() in r['what'].upper() and (kind is None or r['kind'] == kind)), None)


# curly quotes in a bid tab are inch marks
items = B.read_bid(os.path.join(U, '4275s-bidtab.pdf'))
check('bid: 8” PVC read as 8" PVC', any(i['desc'] == 'FURNISH & INSTALL 8" PVC C900 DR-18 PIPE' for i in items))

if os.path.exists(os.path.join(U, '4275s-plans.pdf')):
    r = run(os.path.join(U, '4275s-plans.pdf'), os.path.join(U, '4275s-bidtab.pdf'))
    m = find(r, '8" PVC C900')
    check('4275s: "100.2\' OF 8" PVC C900 WATER MAIN" labels read (678.6 LF printed)', m and '678.60 LF from 9 pipe labels' in m['why'])
    check('4275s: sheet 5 has no run lengths -> alignment stations 0+03.38 to 10+37.27 = 1033.89 LF vs bid 1040 -> MATCH',
          m and m['status'] == 'MATCH' and abs(m['plan'] - 1033.89) < 0.05 and 'sheet(s) 5' in m['why'])
    import pymupdf
    for f in ('jefferson-plans.pdf', 'lincoln-plans.pdf'):
        if os.path.exists(os.path.join(U, f)):
            check(f'{f}: several alignments / no station titles -> no station span used', B.station_spans(pymupdf.open(os.path.join(U, f))) == {})
    lat = find(r, '1" AWWA C901 WATER LATERAL')
    check('4275s: service lines drawn with no length -> CHECK', lat and lat['status'] == 'CHECK')
    base = find(r, 'ROADBASE', 'tonnage')
    check('4275s: roadbase tons -> implied area, consistent with asphalt removed', base and base['severity'] == 'LOW' and 'ratio 1.1' in base['why'])
    check('4275s: 2 concrete pads with no bid line are raised', find(r, "4' X 4' CONCRETE PAD", 'plan-only') is not None)
    check('4275s: ADA tactile pad is covered by the detectable warning bid line', find(r, 'TACTILE', 'plan-only') is None)
    check('4275s: borrow note is covered by the pit run bid line', find(r, 'GRANULAR IMPORT BORROW', 'plan-only') is None)

if os.path.exists(os.path.join(U, 'lincoln-plans.pdf')):
    r = run(os.path.join(U, 'lincoln-plans.pdf'), os.path.join(U, 'lincoln-bidtab.pdf'))
    for t, st in (('6" FIRELINE', 'MATCH'), ('4" FIRELINE', 'MATCH'), ('12" COUPLER', 'MATCH'), ('8" COUPLER', 'MATCH'),
                  ('8" FIRELINE', 'DIFFERENT')):     # 4 bubbles of note 34 at 4 stations, each '1 ea'; bid 1 (checked on sheet 4)
        x = find(r, t, 'utility')
        check(f'lincoln: {t} -> {st} (got {x and x["status"]}, plan {x and x["plan"]})', x and x['status'] == st)
    base = find(r, 'ROADBASE', 'tonnage')
    check('lincoln: 1000 CY roadbase vs ~358 CY the layered surface lines need -> MEDIUM',
          base and base['severity'] == 'MEDIUM' and abs(base['plan'] - 358) <= 2)
    check('lincoln: fittings with no bid line are raised (tees / bends / reducers)', find(r, '12"x6" Tee', 'plan-only') is not None)

if os.path.exists(os.path.join(U, 'jefferson-plans.pdf')):
    r = run(os.path.join(U, 'jefferson-plans.pdf'), os.path.join(U, 'jefferson-bidtab.pdf'))
    for t in ('1" COMBO AIR VAC', '2" COMBO AIR VAC', 'DRAINAGE BOX - ADJUST'):
        x = find(r, t, 'utility')
        check(f'jefferson: {t} -> MATCH (got {x and x["status"]})', x and x['status'] == 'MATCH')
    lat = find(r, '1" AWWA C901 WATER LATERAL')
    check('jefferson: 43 services drawn, 1350 LF bid -> CHECK with LF each', lat and lat['status'] == 'CHECK' and '31 LF each' in lat['why'])
    tp = [x for x in r if x['kind'] == 'tonnage' and 'TEMPORARY' in x['what']]
    check('jefferson: temporary patch is not judged against the removal area', tp and 'not compared' in tp[0]['why'])
    small = [x for x in r if x['kind'] == 'tonnage' and x['bid'] == 25]
    check('jefferson: schedule 200 lines are not compared with schedule 100 removals', small and all('ratio' not in x['why'] for x in small))

if os.path.exists(os.path.join(BID, 'mtogden-park-plans.pdf')):
    r = run(os.path.join(BID, 'mtogden-park-plans.pdf'), os.path.join(BID, 'mtogden-park-bidtab.pdf'))
    x = find(r, '12" SDR-35')
    check('mtogden: a revision-block "12\\" PVC" entry does not soften the 43 vs 70 LF flag', x and x['status'] == 'DIFFERENT')

# ---- hatched areas: drawn shaded objects measured, scale from stationing (Lincoln sheet 6 has printed tags to prove it)
import pymupdf  # noqa: E402
import keyed as K  # noqa: E402
import hatch as H  # noqa: E402
import specs as S  # noqa: E402
if os.path.exists(os.path.join(U, 'lincoln-plans.pdf')):
    d = pymupdf.open(os.path.join(U, 'lincoln-plans.pdf'))
    check('lincoln: scale from stations 0.556 ft/pt (the graphic bar is left at full-size values)', abs(H.station_scale(d[5]) - 0.5556) < 0.002)
    m = H.measure_notes(d, K.count_keyed(d))
    w = m.get('3" "Warped" HMA')
    check(f'lincoln: warped HMA measured {w and round(w["sf"])} SF vs printed tags 1070 (within 2%)', w and abs(w['sf'] - 1070) <= 21)
    b = m.get('3" HMA/8" UTBC')
    check(f'lincoln: 3" HMA measured {b and round(b["sf"])} SF vs tags 13,490 (within 3%)', b and abs(b['sf'] - 13490) <= 405)
    check('lincoln: no pipe / valve / hydrant note owns a shaded area', all(K.surface_sig(t)[1] for t in m))
if os.path.exists(os.path.join(BID, '1100n-plans-rev1.pdf')):
    d = pymupdf.open(os.path.join(BID, '1100n-plans-rev1.pdf'))
    m = H.measure_notes(d, K.count_keyed(d))
    check('1100n: a flatwork leader grazing the asphalt-patch band does not claim it', 'R&R SIDEWALK/FLATWORK (6" THICK)' not in m)

# ---- spec sections (public Ogden contracts)
CP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'test-drawings', 'public-projects')
CH = os.path.join(CP, '01-ogden-childs-storm')
if os.path.exists(os.path.join(CH, '01-contract-bid-schedule.pdf')):
    sec = S.read_sections(os.path.join(CH, '01-contract-bid-schedule.pdf'))
    check(f'childs spec: 22 pay item sections read (got {len(sec)})', len(sec) == 22)
    check('childs spec: T-patch = existing 6" + 1", capped at 7"', S.thickness(sec['22'], sec)[0] == 7.0)
    bid = B.read_bid(os.path.join(CH, '04-final-bid-tab.pdf'))
    rows = S.check(bid, sec)
    check('childs spec: every bid line has its section and unit agrees', all(r['status'] == 'SPEC OK' for r in rows))
    import copy
    b2 = copy.deepcopy(bid)
    next(i for i in b2 if i['item'] == '7')['unit'] = 'SF'          # planted: remove asphalt bid by SF, spec says SY
    b2.append(dict(item='23', desc='EXTRA ITEM NOBODY WROTE UP', qty=1.0, unit='LS'))
    r2 = {r['item']['item']: r for r in S.check(b2, sec)}
    check('childs spec: planted unit SF vs spec SY -> DIFFERENT', r2['7']['status'] == 'DIFFERENT')
    check('childs spec: bid line with no payment section -> CHECK', r2['23']['status'] == 'CHECK')
    full = run(os.path.join(CH, '02-plans.pdf'), os.path.join(CH, '04-final-bid-tab.pdf')) if False else None
KS = os.path.join(CP, '02-ogden-23rd-kiesel')
if os.path.exists(os.path.join(KS, '01-contract-bid-schedule.pdf')):
    sec = S.read_sections(os.path.join(KS, '01-contract-bid-schedule.pdf'))
    rows = S.check(B.read_bid(os.path.join(KS, '05-final-bid-tab.pdf')), sec)
    ok = sum(r['status'] == 'SPEC OK' for r in rows)
    check(f'kiesel spec (blind): at least 23 of 24 lines matched to their sections (got {ok})', ok >= 23)

print('\nRESULT:', 'PASS' if not fails else f'FAIL ({len(fails)})')
sys.exit(1 if fails else 0)
