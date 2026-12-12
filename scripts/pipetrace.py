"""Follow drawn pipe lines from a pipe label to the structures at each end.

A pipe label's leader lands on the drawn pipe. The piece it lands on fixes the pipe's
drawing style (stroke width or filled dash). From there the trace follows pieces of the same
style, dash to dash, in roughly the same direction, until it reaches a structure (the point a
structure label's leader lands on). The traced length times the sheet scale is compared to
the printed length.

A trace only ever links a pipe when:
  - both ends stop at exactly one structure each, and
  - traced length agrees with the printed length (within 5% + 2 ft), and
  - the sheet scale was read from the drawing near the label.
Otherwise it reports what it found and links nothing.
"""
import math
import re

SCALE = re.compile(r'1"\s*=\s*(\d+(?:\.\d+)?)\s*\'')


def pieces(page):
    """Every drawn piece as (centre-line a, b, style). Stroked lines keep their own segments;
    a filled dash (a thin closed shape) becomes its long centre line."""
    out = []
    for d in page.get_drawings():
        items = d['items']
        if d.get('fill') is not None and d['type'] in ('f', 'fs'):
            r = d['rect']
            pts = [(q.x, q.y) for it in items for q in it[1:] if hasattr(q, 'x')]
            pts = list(dict.fromkeys((round(x, 2), round(y, 2)) for x, y in pts))
            if 4 <= len(pts) <= 6:
                a, b = long_axis(pts)
                lng = math.dist(a, b)
                wid = 2 * max(seg_point_dist(q, a, b) for q in pts)
                if wid < 7 and lng > 1.4 * wid:          # thin filled shape = a pipe dash
                    out.append((a, b, ('fill', tuple(round(c, 2) for c in d['fill']))))
                    continue
        if d['type'] in ('s', 'fs'):
            w = round(d.get('width') or 0, 2)
            col = tuple(round(c, 2) for c in (d.get('color') or ()))
            for it in items:
                if it[0] == 'l':
                    out.append(((it[1].x, it[1].y), (it[2].x, it[2].y), ('line', w, col, d.get('dashes'))))
    return out


def long_axis(pts):
    """Centre line of a thin quad: midpoints of its two short sides."""
    best = None
    n = len(pts)
    for i in range(n):
        for j in range(i + 1, n):
            d = math.dist(pts[i], pts[j])
            if best is None or d > best[0]:
                best = (d, pts[i], pts[j])
    _, p, q = best
    # corners near p and near q pair up as the two short sides
    near_p = sorted(pts, key=lambda t: math.dist(t, p))[:2]
    near_q = sorted(pts, key=lambda t: math.dist(t, q))[:2]
    mid = lambda u, v: ((u[0] + v[0]) / 2, (u[1] + v[1]) / 2)
    return mid(*near_p), mid(*near_q)


def seg_point_dist(p, a, b):
    ab = math.dist(a, b)
    if ab == 0:
        return math.dist(p, a)
    t = max(0, min(1, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / ab ** 2))
    return math.dist(p, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))


def unit(a, b):
    d = math.dist(a, b) or 1
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)


def scale_bars(page):
    """Graphic scale bars: a run of tick labels 0, 10', 20', 40' ... on one line. Returns
    [(centre, ft per point)]. A bar shrinks with the sheet, so it stays true on half-size
    prints where the written '1" = 20'' does not."""
    words = [w for w in page.get_text('words')]
    # plain ticks ("0 10 20") count only right next to a "SCALE IN FEET" / "FT" caption;
    # a bar captioned VERTICAL is the profile's exaggerated scale and is never used
    cap = [((w[0] + w[2]) / 2, (w[1] + w[3]) / 2, w[4].upper()) for w in words
           if re.fullmatch(r'(SCALE|FEET|FT\.?|VERTICAL|VERT\.?|HORIZ\.?|HORIZONTAL)', w[4], re.I)]

    def captioned(x, y):
        # a caption in line with the bar ('HORIZ 0 20 40' / 'VERT 0 5 10', either orientation) decides
        inline = [c for c in cap if c[2].startswith(('HORIZ', 'VERT')) and
                  ((abs(c[0] - x) < 4 and abs(c[1] - y) < 220) or (abs(c[1] - y) < 4 and abs(c[0] - x) < 220))]
        if inline:
            return min(inline, key=lambda c: math.dist(c[:2], (x, y)))[2].startswith('HORIZ')
        near = [c for c in cap if abs(c[1] - y) < 25 and abs(c[0] - x) < 120]
        return any(not c[2].startswith('VERT') for c in near) and not any(c[2].startswith('VERT') for c in near)
    nums = []
    for x0, y0, x1, y1, t, *_ in words:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)'?", t)
        if m:
            x, y = (x0 + x1) / 2, (y0 + y1) / 2
            if t.endswith("'") or t == '0':
                nums.append((float(m[1]), x, y, t))
            elif captioned(x, y):
                nums.append((float(m[1]), x, y, t + "'"))
    bars = []
    for v0, x, y, t in nums:
        if v0 != 0:
            continue
        for horiz in (True, False):
            row = [(v, xx, yy) for v, xx, yy, tt in nums if tt.endswith("'") and
                   (abs(yy - y) < 2 if horiz else abs(xx - x) < 2) and 0 < (abs(xx - x) if horiz else abs(yy - y)) < 300]
            if len(row) < 2:
                continue
            pos = lambda r: abs(r[1] - x) if horiz else abs(r[2] - y)
            ratios = [r[0] / pos(r) for r in row]
            if max(ratios) - min(ratios) < 0.05 * max(ratios):
                bars.append(((x, y), sum(ratios) / len(ratios)))
    return bars


def sheet_scale(page, near):
    """ft per PDF point from the nearest graphic scale bar. The written '1" = N'' is NOT used:
    it is only true on a full-size print, and half-size PDFs are common (Peoria, Ogden 28th St
    both measured exactly 2x short with it). No bar = no length check."""
    bars = scale_bars(page)
    if bars:
        return min(bars, key=lambda b: math.dist(b[0], near))[1]
    return None


def follow(segs, start, gap, ends):
    """Walk from piece `start` in both directions. Returns (polyline points, stop points)."""
    style = segs[start][2]
    same = [i for i, s in enumerate(segs) if s[2] == style and math.dist(s[0], s[1]) > 0.5]

    def walk(tip, dirn, used):
        path = [tip]
        for _ in range(400):
            hit = [e for e in ends if math.dist(e, tip) <= gap * 1.5]
            if hit:
                return path, min(hit, key=lambda e: math.dist(e, tip))
            best = None
            for i in same:
                if i in used:
                    continue
                a, b = segs[i][0], segs[i][1]
                for p, q in ((a, b), (b, a)):
                    d = math.dist(tip, p)
                    if d > gap:
                        continue
                    u = unit(p, q)
                    turn = u[0] * dirn[0] + u[1] * dirn[1]
                    if turn < 0.5:          # more than 60 degrees: not this pipe
                        continue
                    score = d - turn
                    if best is None or score < best[0]:
                        best = (score, i, p, q)
            if best is None:
                return path, None
            _, i, p, q = best
            used.add(i)
            path += [p, q]
            dirn = unit(p, q)
            tip = q
        return path, None

    a, b = segs[start][0], segs[start][1]
    used = {start}
    fwd, end_f = walk(b, unit(a, b), used)
    back, end_b = walk(a, unit(b, a), used)
    line = list(reversed(back)) + fwd
    return line, end_b, end_f


def length(pts):
    return sum(math.dist(pts[k], pts[k + 1]) for k in range(len(pts) - 1))


def trace_pipe(page, segs, label_anchor, struct_points, gap=14):
    """struct_points: [(name, point)] on this page. Returns a dict describing the trace."""
    if label_anchor is None:
        return dict(status='no leader')
    # the drawn piece the leader lands on
    near = sorted(range(len(segs)), key=lambda i: seg_point_dist(label_anchor, segs[i][0], segs[i][1]))[:40]
    near = [i for i in near if seg_point_dist(label_anchor, segs[i][0], segs[i][1]) < 10 and math.dist(segs[i][0], segs[i][1]) > 1]
    if not near:
        return dict(status='no pipe line at leader')
    ends = [tuple(v) for _, v in struct_points]
    names = {tuple(v): k for k, v in struct_points}
    # try each drawing style under the leader tip (arrowheads, hatching and the pipe can all
    # touch it); keep the styles whose trace reaches a structure at both ends
    found = []
    for style in {segs[i][2] for i in near}:
        start = next(i for i in near if segs[i][2] == style)
        line, e1, e2 = follow(segs, start, gap, ends)
        if e1 and e2 and e1 != e2:
            found.append((style, line, e1, e2))
    # several styles can draw one pipe (dash + outline); fine if they all end at the same pair
    pairs = {frozenset((names[tuple(f[2])], names[tuple(f[3])])) for f in found}
    if len(pairs) != 1:
        return dict(status='no trace reaches a structure at both ends' if not found else
                    'drawn lines under the leader reach different structures')
    style, line, e1, e2 = max(found, key=lambda f: len(f[1]))
    a, b = names[tuple(e1)], names[tuple(e2)]
    pts = [e1] + line + [e2]
    return dict(status='traced', ends=[a, b], length_pt=length(pts), points=pts, style=style)


def apply_traces(doc, raw_structs, structs, pipes):
    """Trace every pipe label that has an anchor, then:
    - text-linked pipe: the trace is a check (agrees / goes elsewhere);
    - pipe with several text candidates: the trace picks one, if its length agrees;
    - pipe with no slope printed: the trace links it, if its length agrees.
    Flow direction comes from the inverts; if they cannot say, the ends are listed unordered."""
    pts = {}
    for c in raw_structs:
        if c.get('anchor') and c.get('merged'):
            pts.setdefault(c['page'], []).append((c['merged'], c['anchor']))
    S = {s['name']: s for s in structs}
    cache = {}
    for p in pipes:
        L = float(p['len'])
        results = []
        for pg, anc in p.get('anchors', []):
            page = doc[pg - 1]
            if pg not in cache:
                cache[pg] = pieces(page)
            r = trace_pipe(page, cache[pg], anc, pts.get(pg, []))
            if r['status'] == 'traced':
                sc = sheet_scale(page, anc)
                r['ft'] = round(r['length_pt'] * sc, 1) if sc else None
                r['length_ok'] = None if r['ft'] is None else abs(r['ft'] - L) <= 0.1 * L + 12
                r['page'] = pg
            results.append(r)
        traced = [r for r in results if r['status'] == 'traced']
        if not traced:
            p['trace'] = dict(status=results[0]['status'] if results else 'no leader found')
            continue
        pairs = {frozenset(r['ends']) for r in traced}
        if len(pairs) > 1:
            p['trace'] = dict(status='traces on different views reach different structures')
            continue
        pair = next(iter(pairs))
        oks = [r['length_ok'] for r in traced]
        t = dict(status='traced', ends=sorted(pair), ft=traced[0]['ft'], page=traced[0]['page'],
                 points=[tuple(round(c, 1) for c in q) for q in traced[0]['points']],
                 length_ok=None if None in oks else all(oks))
        p['trace'] = t
        if p['link'] == 'inferred':
            t['agrees'] = {p['up'], p['down']} == set(pair)
            continue
        if not t['length_ok']:
            continue
        match = [c for c in p.get('candidates', []) if {c['up'], c['down']} == set(pair)]
        if p.get('candidates'):
            if len(match) == 1:
                p.update(link='inferred', tie_broken_by='traced pipe line', **match[0])
                p.pop('note', None)
                t['agrees'] = True
            continue
        if p['slope'] is not None:
            continue          # the numbers rule this pair out; a trace does not overrule them
        a, b = sorted(pair)

        def inv(name):
            ivs = [iv for iv in S[name]['inverts'] if iv['value'] and (iv['dia'] in (None, p['dia']))]
            return ivs[0]['value'] if len(ivs) == 1 else None
        ia, ib = inv(a), inv(b)
        p['link'] = 'traced'
        if ia and ib and float(ia) != float(ib):
            up, dn = (a, b) if float(ia) > float(ib) else (b, a)
            iu, idn = (ia, ib) if up == a else (ib, ia)
            p.update(up=up, down=dn, up_inv=iu, down_inv=idn,
                     implied_slope=round((float(iu) - float(idn)) / L * 100, 3))
        else:
            p.update(up=a, down=b)
            p['note'] = 'flow direction not shown by the inverts'


_PIECES = {}          # drawn pieces per (document, page), shared between calls
SIZE_ONLY = re.compile(r'^\s*(?P<dia>\d{1,2})\s*(?:"|”|IN\.?)\s*(?P<mat>RCP|HDPE|PVC|CMP|DIP|PP|RCPP|CPP|ADS|N-12|SRCP)\s*$', re.I)


def read_size_only(doc, pages=None):
    """Pipe labels that give a size and material but no length ('18" RCP'), one per text line."""
    out = []
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for b in page.get_text('dict')['blocks']:
            if b.get('type') != 0:
                continue
            for ln in b['lines']:
                t = ''.join(sp['text'] for sp in ln['spans']).strip()
                m = SIZE_ONLY.match(t)
                # grey / screened text is existing work (survey base): never a bid quantity
                c = ln['spans'][0]['color'] if ln['spans'] else 0
                rgb = ((c >> 16) & 255, (c >> 8) & 255, c & 255)
                if m and max(rgb) < 90 and not re.search(r'\bEX', t, re.I):
                    out.append(dict(dia=m['dia'], mat=m['mat'].upper(), len=None, page=pi + 1,
                                    bbox=[round(v, 1) for v in ln['bbox']], lbox=list(ln['bbox']), raw=t))
    return out


def measure_size_only(doc, raw_structs, labels, pipes):
    """Length of each size-only label = its traced drawn line, between two named structures,
    measured with the sheet's graphic scale bar. Kept only when the trace is clean; one entry
    per (size, structure pair) so a pipe drawn on several sheets is counted once. A pair that a
    printed-length label already covers is skipped (no double count)."""
    pts = {}
    for c in raw_structs:
        if c.get('anchor') and c.get('merged'):
            pts.setdefault(c['page'], []).append((c['merged'], c['anchor']))
    covered = {(p['dia'], frozenset((p.get('up'), p.get('down')))) for p in pipes if p.get('up')}
    seen, out, skipped = {}, [], []
    cache = _PIECES.setdefault(id(doc), {})
    for l in labels:
        anc = l.get('anchor')
        if anc is None:
            skipped.append((l, 'no leader')); continue
        pg = l['page']
        if pg not in cache:
            cache[pg] = pieces(doc[pg - 1])
        r = trace_pipe(doc[pg - 1], cache[pg], anc, pts.get(pg, []))
        if r['status'] != 'traced':
            skipped.append((l, r['status'])); continue
        sc = sheet_scale(doc[pg - 1], anc)
        if not sc:
            skipped.append((l, 'no graphic scale bar on the sheet')); continue
        key = (l['dia'], frozenset(r['ends']))
        if key in covered:
            continue
        ft = round(r['length_pt'] * sc, 1)
        # a printed label of this size with about this length may BE this pipe (just not
        # linked to its structures): adding the measured run would count it twice
        twin = [p for p in pipes if p['dia'] == l['dia'] and p.get('len') and
                abs(float(p['len']) - ft) <= 0.1 * ft + 12]
        if twin:
            skipped.append((l, f"a printed {l['dia']}\" label of {twin[0]['len']}' may be this pipe (measured {ft}')"))
            continue
        if key in seen:
            prev = seen[key]
            prev['copies'] += 1
            prev['where'].append((pg, l['bbox']))
            if abs(prev['ft_all'][0] - ft) > 0.1 * ft + 5:
                prev['disagree'] = True
            prev['ft_all'].append(ft)
            continue
        e = dict(dia=l['dia'], mat=l['mat'], len=str(ft), measured=True, ends=sorted(r['ends']),
                 where=[(pg, l['bbox'])], copies=1, ft_all=[ft], existing=False)
        seen[key] = e
        out.append(e)
    # copies that measured differently on different sheets are not trusted
    good = [e for e in out if not e.get('disagree')]
    skipped += [(e, 'traced length differs between sheets') for e in out if e.get('disagree')]
    return good, skipped


def plan_tags(doc, raw_structs, pages=None):
    """Plan views often mark a structure with just its ID in a bubble ('7003') and print the
    full label elsewhere (profile). Each lone word equal to a known structure ID becomes a
    tag label; add_anchors then follows its leader to the structure symbol."""
    ids = {}
    for c in raw_structs:
        if c.get('merged'):
            m = re.match(r'\s*([A-Z]{0,3}-?\d{2,5}[A-Z]?)\b', c['merged'])
            if m:
                ids.setdefault(m[1], set()).add(c['merged'])
    ids = {k: v.pop() for k, v in ids.items() if len(v) == 1}
    out = []
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for b in page.get_text('dict')['blocks']:
            if b.get('type') != 0 or len(b['lines']) != 1:
                continue
            t = ''.join(sp['text'] for sp in b['lines'][0]['spans']).strip()
            if t in ids:
                out.append(dict(name=t, merged=ids[t], page=pi + 1, lbox=list(b['bbox']), tag=True))
    return out
