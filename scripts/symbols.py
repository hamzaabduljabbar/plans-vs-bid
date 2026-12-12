"""Count a legend symbol on a plan sheet: a second, independent count for EA items.

The legend draws each item's symbol next to its name (a bench = an 18 x 3.6 pt rectangle, a light
pole = a small circle with ticks). Plan copies are the same drawing, moved and rotated, so each
part is compared by its side lengths (rotation-invariant), and a copy counts only when most of the
symbol's other parts sit around it. The legend's own swatch is never counted.
"""
import math
import re

import pymupdf


def _lens(d):
    """sorted side lengths of one drawn path (rotation-invariant signature)."""
    out = []
    for it in d['items']:
        if it[0] == 'l':
            out.append(math.dist(it[1], it[2]))
        elif it[0] == 'c':
            out.append(math.dist(it[1], it[4]))
        elif it[0] == 're':
            r = it[1]
            out += [r.width, r.height, r.width, r.height]
        elif it[0] == 'qu':
            q = it[1]
            out += [math.dist(q.ul, q.ur), math.dist(q.ur, q.lr), math.dist(q.lr, q.ll), math.dist(q.ll, q.ul)]
    return sorted(out)


def _same(a, b):
    return len(a) == len(b) and all(abs(x - y) <= max(0.35, 0.05 * max(x, y)) for x, y in zip(a, b))


def _scale(a, b):
    """b is a scaled copy of a (legends are not drawn at plan scale): the factor, or None."""
    if len(a) != len(b) or not sum(a):
        return None
    k = sum(b) / sum(a)
    if not 0.6 < k < 1.7:
        return None
    return k if all(abs(y - k * x) <= max(0.4, 0.07 * y) for x, y in zip(a, b)) else None


_DR = {}


def _drawings(page):
    k = (id(page.parent), page.number)
    if k not in _DR:
        _DR[k] = page.get_drawings()
    return _DR[k]


def legend_swatch(page, name):
    """the drawn parts left of a legend entry whose words match name: [(lens, centre)], legend box."""
    ws = page.get_text('words')
    target = [w for w in re.findall(r'[A-Z0-9]+', name.upper()) if len(w) > 2 and w not in ('INSTALL', 'FURNISH', 'NEW', 'AND', 'PROPOSED')][:3]
    if not target:
        return None, None
    heads = [w for w in ws if w[4].upper() == 'LEGEND']
    for h in heads:
        rows = {}
        for w in ws:
            if w[1] > h[3] and w[1] - h[3] < 250 and w[0] >= h[0] - 5:
                rows.setdefault(round(w[1]), []).append(w)
        for y, row in rows.items():
            words = [w[4].upper() for w in sorted(row, key=lambda w: w[0])]
            if words[:len(target)] != target:
                continue
            x0 = min(w[0] for w in row)
            band = pymupdf.Rect(x0 - 45, min(w[1] for w in row) - 5, x0 - 1, max(w[3] for w in row) + 5)
            parts = [d for d in _drawings(page) if band.contains(d['rect']) and d['rect'].width + d['rect'].height > 1.5]
            if not parts:
                continue
            sw = [(_lens(d), ((d['rect'].x0 + d['rect'].x1) / 2, (d['rect'].y0 + d['rect'].y1) / 2)) for d in parts]
            return [p for p in sw if p[0]], band
    return None, None


def count_symbol(page, name):
    """(count, centres) of the legend symbol for `name` on this sheet, or None when no legend entry."""
    sw, band = legend_swatch(page, name)
    if not sw:
        return None
    # a swatch made of many tiny repeated marks is a hatch pattern, not a countable symbol
    if len(sw) > 12 or max(sum(p[0]) for p in sw) < 6:
        return None
    # the anchor: the swatch part with the most perimeter (the body of the symbol)
    anchor = max(sw, key=lambda p: sum(p[0]))
    others = [p for p in sw if p is not anchor]
    span = max((math.dist(anchor[1], p[1]) for p in others), default=0) + 2
    drs = [d for d in _drawings(page) if not band.intersects(d['rect'])]
    sigs = [(_lens(d), ((d['rect'].x0 + d['rect'].x1) / 2, (d['rect'].y0 + d['rect'].y1) / 2)) for d in drs]
    hits = []
    for lens, c in sigs:
        k = _scale(anchor[0], lens)
        if k is None:
            continue
        if others:
            near = [l2 for l2, c2 in sigs if math.dist(c, c2) <= span * k * 1.3 and l2 is not lens]
            found = sum(any(_scale(o[0], l2) and abs(_scale(o[0], l2) - k) < 0.12 * k for l2 in near) for o in others)
            if found < 0.7 * len(others):
                continue
        if all(math.dist(c, h[0]) > 1.0 for h in hits):     # a filled + stroked copy of one shape is one symbol
            hits.append((c, k))
    if not hits:
        return 0, []
    # every copy of one symbol on one sheet shares one scale: keep the main cluster
    ks = sorted(h[1] for h in hits)
    km = ks[len(ks) // 2]
    hits = [h for h in hits if abs(h[1] - km) <= 0.06 * km]
    return len(hits), [h[0] for h in hits]
