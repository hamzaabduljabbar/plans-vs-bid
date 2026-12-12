"""Blind test of measured pipe lengths on REAL plan sets.

Every printed pipe label ("113 LF 42" RCP @ 0.40%") is treated as if it said only '42" RCP':
its printed length is hidden, the length is measured from the drawn line with the scale bar,
then compared with the printed length (per pipe).
Usage: python -I tests/blind_measure.py PLANS.pdf [PLANS2.pdf ...]
"""
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'scripts'))
import callouts as C  # noqa: E402
import pipetrace as PT  # noqa: E402


def blind(pdf):
    doc, sl, pl = C.read(pdf)
    C.add_anchors(doc, sl, pl)
    C.merge_structures(sl)
    tags = PT.plan_tags(doc, sl)
    C.add_anchors(doc, tags, [])
    labels = [dict(dia=p['dia'], mat=p['mat'], len=None, page=p['page'], bbox=p['bbox'], lbox=p['lbox'],
                   anchor=p.get('anchor'), truth=float(p['len'])) for p in pl if not p.get('existing')]
    # measure each label on its own (no dedupe) so every one is scored against its own truth
    rows, why = [], Counter()
    for l in labels:
        got, sk = PT.measure_size_only(doc, sl + tags, [l], [])
        if got:
            m = float(got[0]['len'])
            rows.append((l['dia'], l['truth'], m, (m - l['truth']) / l['truth'] * 100, l['page']))
        else:
            why[sk[0][1]] += 1
    return len(labels), rows, why


if __name__ == '__main__':
    allr = []
    for pdf in sys.argv[1:]:
        n, rows, why = blind(pdf)
        allr += rows
        print(f'== {os.path.basename(pdf)}: {n} labels, {len(rows)} measured; not measured: {dict(why)}')
        for d, t, m, e, pg in rows:
            print(f'   {d}"  printed {t:8.2f}  measured {m:8.1f}  {e:+6.1f}%  sheet {pg}')
    if allr:
        errs = sorted(abs(r[3]) for r in allr)
        print(f'\nTOTAL measured {len(allr)}: median error {errs[len(errs) // 2]:.1f}%, '
              f'within 5%: {sum(e <= 5 for e in errs)}, within 10%: {sum(e <= 10 for e in errs)}, '
              f'over 20%: {sum(e > 20 for e in errs)}')
