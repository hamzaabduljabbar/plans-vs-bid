"""Hatched / shaded work areas: measure them and tie each one to its keyed-note bubble.

A shaded area is read only when it is DRAWN as its own object, never guessed from a photo:
  - an image whose transparency mask is the shape (how CAD exports transparent hatches): the
    area is the count of mask pixels x the image's placed size, which is exact;
  - a filled vector polygon in a non-black, non-white colour (or partly transparent).
Aerial photos have no mask and are never measured.

Scale comes from the alignment stationing printed on the sheet (14+00, 13+00 ...): those are
the engineer's own dimensions. The graphic scale bar is only a cross-check, because on half-size
PDFs bars are sometimes left at full-size values (Lincoln Ave: bar says 0.278 ft/pt, stations
0.556 ft/pt; the stations reproduce the printed SF tags).

Each area is linked to the bubble whose leader line ends inside it. An area no leader reaches is
reported, not assigned. Measured areas are never a MATCH on their own: the bid tool turns them
into CHECK rows with the number, or confirms printed tags.
"""
import math
import re
from statistics import median

import pymupdf


def station_scale(page):
    """ft per PDF point from station labels along an alignment ('13+00' ... '14+00')."""
    labs = []
    for w in page.get_text('words'):
        m = re.fullmatch(r'(\d{1,3})\+00', w[4])
        if m:
            labs.append((int(m[1]) * 100, (w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
    est = []
    for i, a in enumerate(labs):
        for b in labs[i + 1:]:
            dv = abs(a[0] - b[0])
            if dv != 100:
                continue
            d = math.dist(a[1:], b[1:])
            # consecutive stations on one alignment: one axis nearly constant
            if d > 20 and (abs(a[1] - b[1]) < 3 or abs(a[2] - b[2]) < 3):
                est.append(dv / d)
    if len(est) < 2:
        return None
    m = median(est)
    good = [e for e in est if abs(e - m) <= 0.03 * m]
    return median(good) if len(good) >= 2 and len(good) >= 0.6 * len(est) else None


def regions(doc, page, k):
    """[(area_sf, visual_rect, kind, key)] of the drawn shaded areas on this page."""
    m = page.rotation_matrix
    out = []
    for im in page.get_image_info(xrefs=True):
        x = im.get('xref')
        if not x:
            continue
        try:
            sm = doc.extract_image(x).get('smask')
        except Exception:
            sm = 0
        if not sm:
            continue                      # no mask: a photo / logo, never measured
        mask = pymupdf.Pixmap(doc, sm)
        s = mask.samples
        vals = set(s[::97])
        if len(vals - {0}) > 2:
            continue                      # a soft (anti-aliased) mask is a picture, not a hatch
        filled = 1 - bytes(s).count(0) / len(s)
        bb = pymupdf.Rect(im['bbox'])
        area = bb.width * bb.height * k * k * filled
        if area > 1:
            out.append((area, bb * m, 'image', (x, pymupdf.Matrix(im['transform']), mask)))
    for d in page.get_drawings():
        if d.get('fill') is None or d['type'] not in ('f', 'fs'):
            continue
        col, op = tuple(d['fill']), d.get('fill_opacity') or 1
        if min(col) > 0.9 or (op >= 1 and max(col) < 0.05):
            continue
        r = d['rect']
        if r.width < 3 or r.height < 3:
            continue
        a = _poly_area(d['items']) * k * k
        if a > 4:
            out.append((a, r * m, 'vector', (round(r.x0), round(r.y0), round(r.x1), round(r.y1))))
    return out


def _inside(page, reg, pt):
    """pt (visual coords) is on the shaded area itself, not just in its bounding box."""
    r = reg[1]
    if not (r.x0 - 1 <= pt[0] <= r.x1 + 1 and r.y0 - 1 <= pt[1] <= r.y1 + 1):
        return False
    if reg[2] != 'image':
        return True
    _, tm, mask = reg[3]
    W, H = mask.width, mask.height
    for dx in (0, -1.5, 1.5, -3, 3):                          # a leader tip may stop a hair short (points)
        for dy in (0, -1.5, 1.5, -3, 3):
            p = pymupdf.Point(pt[0] + dx, pt[1] + dy) * page.derotation_matrix * ~tm
            x, y = int(p.x * W), int(p.y * H)
            if 0 <= x < W and 0 <= y < H and mask.pixel(x, y)[0]:
                return True
    return False


def _depth(page, reg, pt):
    """how far (points, up to 12) the tip sits inside the area: the nearest ring with an unshaded point."""
    if reg[2] != 'image':
        r = reg[1]
        return min(pt[0] - r.x0, r.x1 - pt[0], pt[1] - r.y0, r.y1 - pt[1], 12)
    _, tm, mask = reg[3]
    W, H = mask.width, mask.height

    def on(x, y):
        p = pymupdf.Point(x, y) * page.derotation_matrix * ~tm
        i, j = int(p.x * W), int(p.y * H)
        return 0 <= i < W and 0 <= j < H and mask.pixel(i, j)[0]
    for rad in (1, 2, 3, 4, 6, 8, 10, 12):
        if not all(on(pt[0] + rad * math.cos(a), pt[1] + rad * math.sin(a)) for a in [i * math.pi / 8 for i in range(16)]):
            return rad - 1
    return 12


def _poly_area(items):
    tot, pts = 0.0, []

    def flush():
        nonlocal tot, pts
        if len(pts) > 2:
            tot += abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                           for i in range(len(pts)))) / 2
        pts = []
    for it in items:
        if it[0] == 're':
            flush()
            tot += it[1].width * it[1].height
            continue
        if it[0] == 'qu':
            flush()
            q = it[1]
            pts = [(p.x, p.y) for p in (q.ul, q.ur, q.lr, q.ll)]
            flush()
            continue
        a, b = it[1], it[-1]
        if pts and math.dist(pts[-1], (a.x, a.y)) > 0.01:
            flush()
        if not pts:
            pts.append((a.x, a.y))
        pts.append((b.x, b.y))
    flush()
    return tot


_SEGS = {}


def _segments(page):
    """stroked line pieces in visual coords, with an endpoint grid for fast lookup (cached per page)."""
    key = (id(page.parent), page.number)
    if key not in _SEGS:
        m = page.rotation_matrix
        segs = []
        for d in page.get_drawings():
            if d['type'] != 's':
                continue
            for it in d['items']:
                if it[0] == 'l':
                    p, q = it[1] * m, it[2] * m
                    segs.append(((p.x, p.y), (q.x, q.y)))
        grid = {}
        for i, (p, q) in enumerate(segs):
            for pt in (p, q):
                grid.setdefault((int(pt[0] // 8), int(pt[1] // 8)), []).append(i)
        _SEGS[key] = (segs, grid)
    return _SEGS[key]


def _near(grid, pt, rad):
    gx, gy = int(pt[0] // 8), int(pt[1] // 8)
    n = int(rad // 8) + 1
    for x in range(gx - n, gx + n + 1):
        for y in range(gy - n, gy + n + 1):
            yield from grid.get((x, y), ())


def leader_ends(page, bubble, words=()):
    """Far ends of line chains that start on the bubble's edge (visual coords)."""
    segs, grid = _segments(page)
    c = ((bubble[0] + bubble[2]) / 2, (bubble[1] + bubble[3]) / 2)
    r = max(bubble[2] - bubble[0], bubble[3] - bubble[1]) / 2
    ends = []
    for i in set(_near(grid, c, r + 4)):
        p, q = segs[i]
        for a, b in ((p, q), (q, p)):
            # leaders start on the edge or at the centre (drawn under the circle)
            if math.dist(a, c) <= r + 3 and math.dist(b, c) > r + 6:
                # follow a short polyline: a leader can bend once or twice
                tip, seen = b, {i}
                for _ in range(6):
                    nxt = None
                    for j in _near(grid, tip, 1):
                        if j in seen:
                            continue
                        x, y = segs[j]
                        for u, v in ((x, y), (y, x)):
                            if math.dist(u, tip) < 0.6 and math.dist(v, c) > math.dist(tip, c) - 1:
                                nxt = (j, v)
                                break
                        if nxt:
                            break
                    if not nxt:
                        break
                    seen.add(nxt[0])
                    tip = nxt[1]
                # the underline beneath the quantity tag ('13,000 sf') is not a leader
                if abs(tip[1] - b[1]) < 0.6 and abs(tip[1] - a[1]) < 0.6 and any(
                        w[0] - 4 <= tip[0] <= w[2] + 4 and 0 <= tip[1] - w[3] <= 6 or abs(w[2] - tip[0]) < 6 and w[1] - 2 <= tip[1] <= w[3] + 6
                        for w in words):
                    continue
                ends.append(tip)
    return ends


_TPL = {}


def _template(doc):
    """filled vector rectangles that repeat on 3+ sheets: title block / viewport frames."""
    if id(doc) not in _TPL:
        seen = {}
        for pg in doc:
            for d in pg.get_drawings():
                if d.get('fill') is not None and d['type'] in ('f', 'fs'):
                    r = d['rect']
                    key = (round(r.x0), round(r.y0), round(r.x1), round(r.y1))
                    seen.setdefault(key, set()).add(pg.number)
        _TPL[id(doc)] = {k for k, v in seen.items() if len(v) >= 3}
    return _TPL[id(doc)]


def measure_notes(doc, notes, pages=None):
    """notes: count_keyed() output. Returns {note text: dict(sf, pieces, unlinked_pages, scale, src)}
    for notes whose bubbles have leaders ending in drawn shaded areas."""
    out = {}
    by_page = {}
    import keyed as K
    surf = {t for t in notes if K.surface_sig(t)[1]}
    for text, r in notes.items():
        # only surface notes own areas (manhole / pipe leaders land in pavement all the time)
        if text not in surf:
            continue
        for e in r['ev']:
            by_page.setdefault(e[0], []).append((text, tuple(pymupdf.Rect(e[2]) * doc[e[0] - 1].rotation_matrix)))
    for pno, bubs in by_page.items():
        if pages and pno not in pages:
            continue
        page = doc[pno - 1]
        k, src = station_scale(page), 'stations'
        if not k:
            import pipetrace as PT
            bars = {round(b[1], 4) for b in PT.scale_bars(page)}
            if len(bars) != 1:
                continue                  # no bar, or bars that disagree: no scale, no measurement
            k, src = bars.pop(), 'scale bar only'
        regs = [g for g in regions(doc, page, k) if g[2] != 'vector' or g[3] not in _template(doc)]
        if not regs:
            continue
        taken = {}
        mm = page.rotation_matrix
        words = [tuple(pymupdf.Rect(w[:4]) * mm) for w in page.get_text('words')]
        for text, bb in bubs:
            for e in leader_ends(page, bb, words):
                inside = [i for i, g in enumerate(regs) if _inside(page, g, e)]
                if not inside:
                    continue
                i = min(inside, key=lambda i: regs[i][1].width * regs[i][1].height)
                d = _depth(page, regs[i], e)
                taken.setdefault(i, {})
                taken[i][text] = max(taken[i].get(text, -1), d)
        for i, by in taken.items():
            ranked = sorted(by.items(), key=lambda kv: -kv[1])
            # several notes point at one area: the leader that ends well inside it owns it; a tie owns nothing.
            # the owner must be a surface note, and its leader must reach 2 pt inside (not graze the edge)
            if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 2:
                continue
            t = ranked[0][0]
            if t not in surf or ranked[0][1] < 2:
                continue
            o = out.setdefault(t, dict(sf=0.0, pieces=[], scale=k, src=set()))
            o['src'].add(src)
            o['sf'] += regs[i][0]
            o['pieces'].append((pno, round(regs[i][0]), regs[i][2]))
    return out
