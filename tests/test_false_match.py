"""False-MATCH regression tests, from the Dec 11 Codex review (CODEX_FINDINGS.md).

Each case is a tiny vector PDF + bid CSV where the plans and bid really differ (or the
evidence is ambiguous). None may come out MATCH.
Run: python -I tests/test_false_match.py
"""
import csv
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
import pymupdf  # noqa: E402
import bidtab as B  # noqa: E402

# name: (one label per page, bid lines (desc, qty, unit), pages filter, allowed statuses for the 18" row)
CASES = {
    'existing pipe label is not new pipe': (['EXISTING 100\' of 18" RCP @ 1.00%'], [('18" RCP', 100, 'LF')], None, {'NOT IN PLANS'}),
    'remove-only note is not new pipe': (['REMOVE 100 LF OF 18" RCP'], [('18" RCP', 100, 'LF')], None, {'NOT IN PLANS'}),
    'two runs in one note both count': (['100 LF OF 18" RCP\n200 LF OF 18" RCP'], [('18" RCP', 100, 'LF')], None, {'DIFFERENT'}),
    'same no-slope length twice -> check': (['100 LF OF 18" RCP', '100 LF OF 18" RCP'], [('18" RCP', 200, 'LF')], None, {'CHECK'}),
    'unknown plan material -> check': (['100\' of 18" ADS @ 1.00%'], [('18" PVC', 100, 'LF')], None, {'CHECK'}),
    'material split wrong -> check': (['80\' of 18" RCP @ 1.00%', '20\' of 18" PVC @ 2.00%'],
                                      [('18" RCP', 20, 'LF'), ('18" PVC', 80, 'LF')], None, {'CHECK'}),
    'single wrong class -> check': (['100\' of 18" CLASS III RCP @ 1.00%'], [('18" RCP CLASS V', 100, 'LF')], None, {'CHECK'}),
    'partial pages never match': (['100\' of 18" RCP @ 1.00%', '200\' of 18" RCP @ 2.00%'], [('18" RCP', 100, 'LF')], [1], {'CHECK'}),
    'negative bid line -> check': (['100\' of 18" RCP @ 1.00%'], [('18" RCP', 200, 'LF'), ('18" RCP', -100, 'LF')], None, {'CHECK'}),
    'underdrain is not solid pipe': (['100\' of 18" RCP @ 1.00%'], [('18" RCP UNDERDRAIN', 100, 'LF')], None, {'MISSING FROM BID', 'NOT IN PLANS'}),
    # second batch (open findings 1, 6, 12, 19, 20)
    'same label 3x on one sheet, unlinked -> check': ([['100\' of 18" RCP @ 1.00%'] * 3], [('18" RCP', 100, 'LF')], None, {'CHECK'}),
    'class split with no default-class note -> check': (['80\' of 18" RCP @ 1.00%', '20\' of 18" CLASS V RCP @ 2.00%'],
                                                         [('18" RCP CLASS IV', 80, 'LF'), ('18" RCP CLASS V', 20, 'LF')], None, {'CHECK'}),
    'default class note contradicts bid -> check': ([['100\' of 18" RCP @ 1.00%', 'ALL STORM RCP SHALL BE CLASS III UNLESS NOTED']],
                                                    [('18" RCP CLASS II', 100, 'LF')], None, {'CHECK'}),
    'class minimum note met -> match allowed': ([['100\' of 18" RCP @ 1.00%', '(RCP CLASS 3 MINIMUM)']],
                                               [('18" RCP CLASS V', 100, 'LF')], None, {'MATCH'}),
    'unmeasured size-only labels -> check': ([['100\' of 18" RCP @ 1.00%', '18" RCP', '18" RCP']], [('18" RCP', 100, 'LF')], None, {'CHECK'}),
    'ellipse needs the other axis': (['100\' of 45" RCP @ 1.00%'], [('45" X 99" ELLIPTICAL RCP', 100, 'LF')], None, {'CHECK'}),
}


def main():
    t = tempfile.mkdtemp()
    ok_all = True
    for name, (labels, items, pages, allowed) in CASES.items():
        d = pymupdf.open()
        for lab in labels:
            pg = d.new_page()
            for k, one in enumerate(lab if isinstance(lab, list) else [lab]):
                pg.insert_text((60 + 150 * (k % 3), 100 + 200 * (k // 3) + 40 * k), one, fontsize=11)
        pdf, bid = os.path.join(t, 'p.pdf'), os.path.join(t, 'b.csv')
        d.save(pdf)
        with open(bid, 'w', newline='') as h:
            w = csv.writer(h)
            w.writerow(['item', 'description', 'quantity', 'unit'])
            w.writerows((k, *it) for k, it in enumerate(items, 1))
        rows = B.run(pdf, bid, os.path.join(t, 'o'), pages)
        got = {r['status'] for r in rows if r['kind'] == 'pipe' and r['what'].startswith(('18"', '45"', '99"'))}
        ok = bool(got) and (got <= allowed if 'MATCH' in allowed else ('MATCH' not in got and got & allowed))
        ok_all &= bool(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {sorted(got)}")
    # structures: two copies of one name with different rims, no station -> may be two structures
    d = pymupdf.open()
    for rim in ('100.00', '110.00'):
        d.new_page().insert_text((60, 100), f'60IN MH 1\nRIM:{rim}', fontsize=11)
    d.save(pdf)
    with open(bid, 'w', newline='') as h:
        csv.writer(h).writerows([['item', 'description', 'quantity', 'unit'], ['1', '60" Storm manhole', '1', 'EA']])
    st = {r['status'] for r in B.run(pdf, bid, os.path.join(t, 'o')) if r['kind'] == 'structure'}
    ok = st == {'CHECK'}
    ok_all &= ok
    print(f"{'PASS' if ok else 'FAIL'}  one MH name, two different rims -> check: {sorted(st)}")
    # removals: material differs, and the same note printed on two sheets
    for name, notes, desc in (('removal material differs -> check', ['REMOVE 100 LF OF 18" CMP'], 'REMOVE 18" RCP STORM PIPE'),
                              ('same removal note on 2 sheets -> check', ['REMOVE 100 LF OF 18" RCP'] * 2, 'REMOVE 18" RCP STORM PIPE')):
        d = pymupdf.open()
        for n in notes:
            d.new_page().insert_text((60, 100), n, fontsize=11)
        d.save(pdf)
        with open(bid, 'w', newline='') as h:
            csv.writer(h).writerows([['item', 'description', 'quantity', 'unit'], ['1', desc, '100', 'LF']])
        st = {r['status'] for r in B.run(pdf, bid, os.path.join(t, 'o')) if r['kind'] == 'removal'}
        ok = st == {'CHECK'}
        ok_all &= ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {sorted(st)}")
    # bid: a storm line whose quantity cell cannot be read is kept (as 0), not dropped
    items = B.rows_to_items([['item', 'description', 'quantity', 'unit'], ['1', '18" RCP', '=A1*2', 'LF'], ['2', 'Paving', '', 'SY']])
    ok = len(items) == 1 and items[0].get('unread') and items[0]['qty'] == 0
    ok_all &= bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  unreadable storm quantity kept and flagged: {items}")
    # bid header: "estimated cost" must not be read as the quantity
    items = B.rows_to_items([['item', 'description', 'estimated cost', 'quantity', 'unit'], ['1', '18" RCP', '100', '200', 'LF']])
    ok = items[0]['qty'] == 200
    ok_all &= ok
    print(f"{'PASS' if ok else 'FAIL'}  quantity column, not estimated cost: {items[0]['qty']}")
    print('ALL PASS' if ok_all else 'SOME FAILED')
    sys.exit(0 if ok_all else 1)


if __name__ == '__main__':
    main()
