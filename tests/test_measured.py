"""Size-only pipe labels ('18" RCP') get their length from the drawn line + scale bar.

Builds a small synthetic plan sheet: two structures, a 100 ft pipe drawn between them,
a graphic scale bar (0 / 10' / 20'), an 18" RCP label with a leader, then checks:
  1. bid 100 LF  -> CHECK (never MATCH from a measured length), flagged as measured
  2. bid 150 LF  -> DIFFERENT
  3. bid 112 LF  -> CHECK (12% off: measured lengths get a wider CHECK band)
  4. a printed 18" label of 98' also on the sheet -> measured run NOT added (no double count)
  5. grey (existing) size-only label -> ignored
  6. no scale bar -> not measured
Run: python -I tests/test_measured.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
import pymupdf  # noqa: E402
import bidtab as B  # noqa: E402

FT_PER_PT = 20 / 72          # scale bar: 20' over 72 pt


def sheet(path, bar=True, printed=False, grey=False):
    doc = pymupdf.open()
    pg = doc.new_page(width=1224, height=792)
    a, b = (200, 400), (200 + 100 / FT_PER_PT, 400)      # 100 ft apart
    pg.draw_line((a[0] + 6, a[1]), (b[0] - 6, b[1]), color=(0, 0, 0), width=1.5)   # the pipe, rim to rim
    for (x, y), name, inv in ((a, 'CB 1', '95.00'), (b, 'MH 2', '94.50')):
        pg.draw_circle((x, y), 6, color=(0, 0, 0), width=0.7)
        pg.insert_text((x + 40, y - 80), name, fontsize=8)
        pg.insert_text((x + 40, y - 70), 'RIM= 100.00', fontsize=8)
        pg.insert_text((x + 40, y - 60), f'INV {"OUT" if name == "CB 1" else "IN"} = {inv}', fontsize=8)
        pg.draw_line((x + 38, y - 72), (x + 3, y - 5), color=(0, 0, 0), width=0.5)   # leader to the symbol
    # size-only label with a leader to the middle of the pipe
    col = (0.6, 0.6, 0.6) if grey else (0, 0, 0)
    pg.insert_text((330, 330), '18" RCP', fontsize=8, color=col)
    pg.draw_line((345, 334), (360, 400), color=(0, 0, 0), width=0.5)
    if printed:
        pg.insert_text((700, 600), "98' of 18\" RCP @ 0.50%", fontsize=8)
    if bar:
        for x, t in ((100, '0'), (136, "10'"), (172, "20'")):
            pg.insert_text((x - pymupdf.get_text_length(t, fontsize=7) / 2, 700), t, fontsize=7)
        pg.draw_line((100, 690), (172, 690), color=(0, 0, 0), width=1)
    doc.save(path)


def bid(path, qty):
    open(path, 'w').write('Item,Description,Unit,Quantity\n'
                          f'1,18" RCP Storm Drain,LF,{qty}\n2,Catch Basin,EA,1\n3,48" Manhole,EA,1\n')


def check(name, rows, want_status, want_measured=True):
    r = next((r for r in rows if r['kind'] == 'pipe' and r['what'].startswith('18"')), None)
    st = r['status'] if r else None
    meas = bool(r and 'MEASURED' in r['why'])
    ok = st == want_status and meas == want_measured
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {st} plan={r and r['plan']} measured={meas}")
    return ok


def main():
    t = tempfile.mkdtemp()
    p, c, o = os.path.join(t, 'p.pdf'), os.path.join(t, 'b.csv'), os.path.join(t, 'out')
    res = []
    sheet(p)
    # a measured length never gives MATCH (blind test on real sets: too often off by 10-20%)
    for q, want in ((100, 'CHECK'), (150, 'DIFFERENT'), (112, 'CHECK')):
        bid(c, q)
        res.append(check(f'bid {q} LF', B.run(p, c, o), want))
    sheet(p, printed=True); bid(c, 98)
    res.append(check('printed 98\' label present -> no double count', B.run(p, c, o), 'MATCH', False))
    sheet(p, grey=True); bid(c, 100)
    res.append(check('grey existing label ignored', B.run(p, c, o), 'NOT IN PLANS', False))
    sheet(p, bar=False); bid(c, 100)
    res.append(check('no scale bar -> not measured', B.run(p, c, o), 'NOT IN PLANS', False))
    print('ALL PASS' if all(res) else 'SOME FAILED')
    sys.exit(0 if all(res) else 1)


if __name__ == '__main__':
    main()
