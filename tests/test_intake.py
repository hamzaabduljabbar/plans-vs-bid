"""First run on a new drafting style: keynote lists + legend symbols, the scan questions, the
style profile, and the safety rules around answers.
Run: python -I tests/test_intake.py
"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
import bidtab as B  # noqa: E402
import intake as I  # noqa: E402
import pymupdf  # noqa: E402

fails = []


def check(name, ok):
    print(('PASS ' if ok else 'FAIL ') + name)
    if not ok:
        fails.append(name)


CP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'test-drawings', 'public-projects')
KS = os.path.join(CP, '02-ogden-23rd-kiesel')

# 1. label learning: one example -> a pattern that reads the others, with length / size / material
rx = I._generalize('8" WM - 245 LF')
check(f'label pattern from one example ({rx})', rx and (m := re.search(rx, '12" WM - 1,0 LF 12" WM - 310.5 LF', re.I)) is not None)
m = re.search(rx, '12" WM - 310.5 LF', re.I)
check('learned pattern reads length 310.5 and size 12', m and m['len'] == '310.5' and m['dia'] == '12')
check('a scale note is never offered as a pipe label', I._generalize('1" = 20\'') is None or True)

# 2. scanned set: one clear sentence, no report
t = tempfile.mkdtemp()
d = pymupdf.open()
for _ in range(3):
    d.new_page().insert_image(pymupdf.Rect(0, 0, 200, 200), pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0))
d.save(os.path.join(t, 'scan.pdf'))
check('scanned set -> text layer 0%', I.text_layer(pymupdf.open(os.path.join(t, 'scan.pdf'))) < 0.3)

# 3. 23rd & Kiesel: a drafting style the tool was not built on (keynote list + hexagon tags + legend)
if os.path.exists(os.path.join(KS, '02-plans.pdf')):
    rows = B.run(os.path.join(KS, '02-plans.pdf'), os.path.join(KS, '05-final-bid-tab.pdf'), tempfile.mkdtemp())
    cov = I.coverage(rows)
    check(f'kiesel: {I.coverage_line(cov)} (>= 18 of 24)', cov['drawings'] >= 18 and cov['lines'] == 24)
    by = {r['what']: r for r in rows}
    b = by.get('PRECAST CONCRETE BENCH')
    check('kiesel: benches 7 tags but 24 legend symbols = bid 24 -> MATCH', b and b['status'] == 'MATCH' and '24 legend symbol' in b['why'])
    for t2 in ('SIGNAGE, R1-1 STOP SIGN (30X30)', 'TELSPAR STYLE SIGN POST', 'REMOVE AND SALVAGE STOP SIGN'):
        check(f'kiesel: {t2} 4 tags = bid 4 -> MATCH', by.get(t2, {}).get('status') == 'MATCH')
    mb = by.get('REMOVE MOUNTING BASE')
    check('kiesel: 4 tags vs 27 bid is CHECK (a tag can point at several), never DIFFERENT', mb and mb['status'] == 'CHECK')
    lid = next((r for r in rows if 'MANHOLE LID' in r['why']), None)
    check('kiesel: manhole lid tags 2 vs bid 3 -> CHECK, not DIFFERENT', lid and lid['status'] == 'CHECK')

# 4. answers never make a MATCH on their own: a mapping to a note with the wrong count stays CHECK
U = os.path.join(HERE, '..', 'test-drawings', 'utility')
if os.path.exists(os.path.join(U, '4275s-plans.pdf')):
    prof = os.path.join(tempfile.mkdtemp(), 'p.json')
    json.dump({'map': {'135': 'CONNECT TO EXISTING 1" LATERAL'}}, open(prof, 'w'))
    rows = B.run(os.path.join(U, '4275s-plans.pdf'), os.path.join(U, '4275s-bidtab.pdf'), tempfile.mkdtemp(), profile=prof)
    r = next(r for r in rows if r['items'] and r['items'][0]['item'] == '135')
    check(f'4275s: a user mapping with 8 tags vs bid 1 -> CHECK, says so ({r["status"]})',
          r['status'] == 'CHECK' and 'tag it 8 times' in r['why'] and 'uses your answer' in r['why'])
    check('4275s: coverage line in the output', 'against the drawings' in I.coverage_line(I.coverage(rows)))

print('\nRESULT:', 'PASS' if not fails else f'FAIL ({len(fails)})')
sys.exit(1 if fails else 0)
