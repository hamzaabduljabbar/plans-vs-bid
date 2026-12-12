"""Keyed notes: count work items from numbered note bubbles.

Many civil sets (water especially) do not label each valve / hydrant / meter. Instead a
"KEYED NOTES" list says what each number means ("22  INSTALL NEW WATER METER ASSEMBLY AND TAP")
and the plan places a bubble with that number at every item. Count of item = count of its
bubbles on the plan sheets (the list's own bubble is not counted).

Also reads fitting callouts tagged with a station ("STA 9+08.18 8"X8" CROSS FL (4) 8" GATE
VALVE FLxMJ"): the count in brackets is the number of that fitting. A bare item name with no
station (a legend line) is never counted.
"""
import math
import re

HEAD = re.compile(r'^(KEYED|CONSTRUCTION|KEY)\s*NOTES?:?$', re.I)


def _visual(page):
    """Words in visual (as-printed) coordinates, so rotated sheets read left-to-right."""
    m = page.rotation_matrix
    out = []
    for w in page.get_text('words'):
        r = (__import__('pymupdf').Rect(w[:4]) * m)
        out.append((r.x0, r.y0, r.x1, r.y1, w[4], tuple(w[:4])))   # + page coords for crops
    return out


def _bubbles(page, ws, wide=False):
    """Number words that sit inside a small closed shape (circle, hexagon, diamond). wide=True also
    accepts elongated tags (a 3-digit keynote in a 27 x 13 pt hexagon)."""
    m = page.rotation_matrix
    shapes = []
    hi = 2.4 if wide else 1.7
    for d in page.get_drawings():
        r = d['rect']
        if 4 < r.width < (40 if wide else 30) and 4 < r.height < 30 and 1 / hi < r.width / r.height < hi:
            shapes.append(r * m)
    out = []
    for w in ws:
        if not re.fullmatch(r'\d{1,3}', w[4]):
            continue
        cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        box = next((r for r in shapes if r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1 and r.width >= (w[2] - w[0])), None)
        if box is not None:
            out.append((w, box))
    return out


def _text_right(ws, x_from, w0, limit=None):
    """The run of words on w0's visual line starting just right of x_from (gap <= 12 pt)."""
    mid = (w0[1] + w0[3]) / 2
    cand = sorted([w for w in ws if abs((w[1] + w[3]) / 2 - mid) < 3 and x_from - 1 < w[0] < x_from + 20 + (limit or 400)],
                  key=lambda w: w[0])
    if not cand or cand[0][0] - x_from > 16:
        return []
    seq = [cand[0]]
    for w in cand[1:]:
        if w[0] - seq[-1][2] > 12:
            break
        seq.append(w)
    return seq


def keyed_notes(page):
    """{number: text} for the note list(s) on this sheet, plus the list's own bubbles.
    A list entry is a numbered bubble followed by text, in a column with 2+ other entries
    (with or without a 'KEYED NOTES' heading). A continuation line starts right under the
    text, at the same x, before the next entry."""
    ws = _visual(page)
    cands = []
    for w, box in _bubbles(page, ws):
        seq = _text_right(ws, box.x1, w)
        if seq and re.match(r'[A-Za-z0-9("\']', seq[0][4]) and not re.fullmatch(r'[\d.,]+', seq[0][4]) \
                and not re.fullmatch(r'(?i)\d+(\.\d+)?\s*(lf|ea|sf|sy|cy)', ' '.join(x[4] for x in seq[:2])):
            cands.append((w, box, seq))
    notes, own = {}, set()
    taken = {id(x) for c in cands for x in c[2]} | {id(c[0]) for c in cands}
    for w, box, seq in cands:
        col = [c for c in cands if abs(c[1].x0 - box.x0) < 4 and c is not None]
        if len(col) < 3:
            continue
        below = sorted([c[0][1] for c in col if c[0][1] > w[1] + 1])
        nxt_y = below[0] if below else w[3] + 1.6 * (w[3] - w[1])
        text, x_start, y_prev = ' '.join(x[4] for x in seq), seq[0][0], seq[0][1]
        h = w[3] - w[1]
        while True:
            line = sorted([x for x in ws if y_prev + 0.5 * h < x[1] < y_prev + 1.8 * h and x[1] < nxt_y - 1
                           and abs(x[0] - x_start) < 3], key=lambda x: x[0])
            if not line or id(line[0]) in taken:
                break
            more = _text_right(ws, line[0][0] - 1, line[0])
            text += ' ' + ' '.join(x[4] for x in more)
            y_prev = line[0][1]
        if w[4] not in notes:
            notes[w[4]] = text.strip()
        own.add((round(w[0]), round(w[1])))
    if not notes:
        notes, own = _plain_list(ws)
    return notes, own


def _plain_list(ws):
    """Keynote lists written as plain numbers ('206  PRECAST CONCRETE BENCH') under a heading that
    says KEYNOTES: a column of 3+ entries. Their placed tags are numbers inside wide hexagons."""
    heads = [w for w in ws if re.fullmatch(r'(?i)KEYNOTES?|KEYED', w[4])]
    if not heads:
        return {}, set()
    cands = []
    for w in ws:
        if not re.fullmatch(r'\d{1,3}', w[4]):
            continue
        if not any(0 < w[1] - h[3] < 260 and abs(w[0] - h[0]) < 120 for h in heads):
            continue
        seq = _text_right(ws, w[2] + 2, w, 300)
        if seq and re.match(r'[A-Za-z("]', seq[0][4]):
            cands.append((w, seq))
    notes, own = {}, set()
    for w, seq in cands:
        col = [c for c in cands if abs(c[0][0] - w[0]) < 4]
        if len(col) < 3:
            continue
        below = sorted(c[0][1] for c in col if c[0][1] > w[1] + 1)
        nxt_y = below[0] if below else w[3] + 1.6 * (w[3] - w[1])
        text, x_start, y_prev, h = ' '.join(x[4] for x in seq), seq[0][0], seq[0][1], w[3] - w[1]
        while True:
            line = sorted([x for x in ws if y_prev + 0.5 * h < x[1] < y_prev + 1.8 * h and x[1] < nxt_y - 1
                           and abs(x[0] - x_start) < 3], key=lambda x: x[0])
            if not line:
                break
            text += ' ' + ' '.join(x[4] for x in _text_right(ws, line[0][0] - 1, line[0]))
            y_prev = line[0][1]
        notes.setdefault(w[4], text.strip())
        own.add((round(w[0]), round(w[1])))
    return notes, own


QTY = re.compile(r'^(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(LF|L\.F\.?|FT|EA|EACH|SF|SY|CY)\.?$', re.I)


def count_keyed(doc, pages=None):
    """{note text: dict(count, ev, qty={unit: sum}, tagged, untagged)} over the plan sheets.
    count = placed bubbles; a bubble with a quantity tag next to it ("169 lf", "1 ea") adds
    that quantity."""
    out = {}
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        notes, own = keyed_notes(page)
        if not notes:
            continue
        ws = _visual(page)
        plain = not any(w[4] in notes for w, _ in _bubbles(page, ws) if (round(w[0]), round(w[1])) in own)
        placed = [(w, box) for w, box in _bubbles(page, ws, wide=plain) if w[4] in notes and (round(w[0]), round(w[1])) not in own]
        # quantity tags: "169 lf" as one word or two
        tags = []
        srt = sorted(ws, key=lambda w: (round((w[1] + w[3]) / 6), w[0]))
        for k, w in enumerate(srt):
            m = QTY.match(w[4])
            if not m and re.fullmatch(r'\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?', w[4]) and k + 1 < len(srt):
                nx = srt[k + 1]
                if abs(nx[1] - w[1]) < 3 and 0 <= nx[0] - w[2] < 6:
                    m = QTY.match(w[4] + ' ' + nx[4])
            if m:
                tags.append((float(m[1].replace(',', '')), {'L': 'LF', 'F': 'LF', 'E': 'EA'}.get(m[2][0].upper(), m[2].upper()),
                             ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)))
        # each tag goes to its nearest placed bubble (within 40 pt); each bubble keeps one tag
        got = {}
        for q, u, (tx, ty) in tags:
            # tags sit BESIDE their bubble ("(43) 169 lf"): vertical offset counts 3x
            def dist(b):
                return ((b[1].x0 + b[1].x1) / 2 - tx) ** 2 + (3 * ((b[1].y0 + b[1].y1) / 2 - ty)) ** 2
            best = min(placed, key=dist, default=None)
            if best is None:
                continue
            d = dist(best)
            second = sorted(dist(b) for b in placed if b is not best and notes[b[0][4]] != notes[best[0][4]])
            amb = bool(second) and second[0] < 1.7 * d        # another note's bubble almost as close
            if d < 45 ** 2 and (id(best[0]) not in got or d < got[id(best[0])][2]):
                got[id(best[0])] = (q, u, d, amb)
        for w, box in placed:
            t = notes[w[4]]
            r = out.setdefault(t, dict(count=0, ev=[], qty={}, tagged=0, untagged=0, tags=[], ambiguous=0))
            r['count'] += 1
            r['ev'].append((pi + 1, w[4], [round(v, 1) for v in w[5]]))
            if plain:
                r['plain'] = True      # keynote tags: one tag can point at several items
            # the same note bubbled twice within ~70 pt (at the symbol and again at its callout)
            # is probably ONE item: remember it so the check can say so
            cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
            r.setdefault('pts', [])
            if any(pg == pi + 1 and (cx - x) ** 2 + (cy - y) ** 2 < 70 ** 2 for pg, x, y in r['pts']):
                r['near_dups'] = r.get('near_dups', 0) + 1
            r['pts'].append((pi + 1, cx, cy))
            if id(w) in got:
                q, u, _, amb = got[id(w)]
                if u in ('SF', 'SY') and q >= 1000 and (q, u, pi + 1) in r['tags']:
                    # the same big area printed twice on one sheet (the work runs across two views
                    # and each view labels the total): counted once, and the check says so
                    r['dup_tags'] = r.get('dup_tags', []) + [(q, u, pi + 1)]
                    r['tagged'] += 1
                    continue
                r['qty'][u] = r['qty'].get(u, 0) + q
                r['tagged'] += 1
                r['tags'].append((q, u, pi + 1))
                r['ambiguous'] += amb
            else:
                r['untagged'] += 1
    return out


FITTING = re.compile(r'(?:\((\d+)\)\s*)?(\d+)"\s*(?:X\s*(\d+)"\s*)?(GATE VALVE|BUTTERFLY VALVE|BF VALVE|B\.?F\.?V\.?|BFV|VALVE|TEE|CROSS|'
                     r'(?:11\.25|22\.5|45|90)\s*(?:DEG\.?\s*)?BEND|REDUCER|PLUG|CAP|SLEEVE|COUPLING)', re.I)


def count_fittings(doc, pages=None):
    """Fittings from station-tagged callouts only. {(size, kind): (count, evidence)}."""
    out, seen = {}, set()
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for b in page.get_text('blocks'):
            t = re.sub(r'\s+', ' ', b[4]).strip()
            sta = re.search(r'STA\.?\s*(\d+\+\d+(?:\.\d+)?)', t, re.I)
            if not sta:
                continue
            # one callout per station (plan and profile may both carry it)
            key = (sta[1], re.sub(r'\s', '', t.upper())[:60])
            if key in seen:
                continue
            seen.add(key)
            for m in FITTING.finditer(t):
                kind = re.sub(r'\s+', ' ', m[4].upper())
                kind = re.sub(r'^(BF VALVE|B\.?F\.?V\.?|BFV)$', 'BUTTERFLY VALVE', kind)
                kind = re.sub(r'(\d+(?:\.\d+)?)\s*(?:DEG\.?\s*)?BEND', r'\1 BEND', kind)
                size = m[2] + (f'x{m[3]}' if m[3] else '')
                k = (size, kind)
                c, ev = out.get(k, (0, []))
                out[k] = (c + int(m[1] or 1), ev + [(pi + 1, sta[1], [round(v, 1) for v in b[:4]])])
    return out


# ---------- matching bid lines to keyed notes / fitting callouts ----------
NOUNS = ['GATE VALVE', 'BUTTERFLY VALVE', 'VALVE BOX', 'AIR RELEASE', 'BLOW ?OFF', 'HYDRANT', 'METER', 'CONNECTION',
         'TEE', 'CROSS', 'BEND', 'REDUCER', 'PLUG', 'SLEEVE', 'MANHOLE', 'CLEANOUT', 'LATERAL', 'SERVICE', 'TAP',
         'CATCH BASIN', 'COMBO BOX', 'INLET', 'THRUST BLOCK', 'CASING', 'FIRELINE', 'COUPLER', 'AIR VALVE',
         'STORM BOX', 'BOLLARD', 'CONCRETE PAD', 'MONUMENT', 'SLIDE GATE', 'WEIR', 'DETECTABLE WARNING']


def signature(text):
    """(action, nouns, sizes) of an item description: what it IS, not how it is worded."""
    t = text.upper().replace('CONNECTIONS', 'CONNECTION').replace('HYDRANTS', 'HYDRANT').replace('METERS', 'METER')
    # the same item, worded differently on plans and bid tabs
    t = re.sub(r'\bFIRE\s*LINE\b', 'FIRELINE', t)
    t = re.sub(r'\bCOUPLERS?\b|\bCOUPLINGS?\b', 'COUPLER', t)
    t = re.sub(r'\b(?:COMBO|COMBINATION)\s+AIR\s+VAC\b|\bAIR\s+(?:COMBINATION|COMBO)\s+VALVE\b|\bAIR\s+(?:RELEASE|VAC)(?:UUM)?\s*(?:VALVE)?\b'
               r'|\bARV\b', 'AIR VALVE', t)
    t = re.sub(r'\b(?:DRAINAGE|STORM)\s+BOX\b', 'STORM BOX', t)
    t = re.sub(r'\bWATER\s+LATERAL\b|\bSERVICE\s+LINE\b', 'WATER SERVICE', t)
    t = re.sub(r'\bBOLLARDS\b', 'BOLLARD', t)
    t = re.sub(r'\b(?:ADA\s+)?(?:TACTILE\s+PAD|TRUNCATED\s+DOMES?|DETECTABLE\s+WARNING(?:\s+SURFACE)?)\b', 'DETECTABLE WARNING', t)
    t = re.sub(r'\b(?:SURVEY|CITY)\s+MONUMENTS?\b', 'MONUMENT', t)
    t = re.sub(r'\bWEIR\s+(?:STRUCTURE|BOX)\b', 'WEIR', t)
    # sewer manhole shorthand, and manhole sizes in feet (5' SSMH = 60")
    t = re.sub(r'\bSSMH\b|\bSMH\b', 'SEWER MANHOLE', t)
    t = re.sub(r'\bMH\b', 'MANHOLE', t)
    t = re.sub(r"(?<![\d.])(\d)(?:'|\s*FT\.?|-FOOT|\s*FOOT)\s*(?=(?:DIA\.?\s*)?(?:SEWER\s+|STORM\s+|PRECAST\s+)?MANHOLE)",
               lambda m: f'{int(m[1]) * 12}" ', t)
    nouns = set()
    for n in NOUNS:
        if re.search(r'\b' + n + r'\b', t):
            nouns.add(n.replace(' ?', ''))
    if 'GATE VALVE' in nouns or 'BUTTERFLY VALVE' in nouns:
        nouns.discard('VALVE BOX') if 'VALVE BOX' not in re.sub(r'GATE VALVE|BUTTERFLY VALVE', '', t) else None
    if 'VALVE BOX' in nouns:
        nouns -= {'GATE VALVE', 'BUTTERFLY VALVE'}
    if 'METER' in nouns:
        nouns -= {'TAP', 'SERVICE'}       # "meter assembly and tap" is one item
    if 'HYDRANT' in nouns:
        nouns -= {'TEE', 'LATERAL', 'SERVICE'}
    # actions as a set: "RELOCATE & INSTALL NEW 1" METER" is both a relocation and a new meter
    acts = set()
    for name, rx in (('test', r'\bTEST|\bCAMERA|\bVIDEO|\bFIBER|\bINSPECT'), ('temporary', r'\bTEMP(?:ORARY)?\b'),
                     ('salvage', r'\bSALVAGE'), ('relocate', r'\bRELOCATE|\bRESET\b'),
                     ('connect', r'^\s*CONNECT\b|\bRECONNECT|\bREINSTATE'),
                     ('adjust', r'\bLOWER|\bRAISE|\bADJUST|\bREBUILD|\bMODIFY'),
                     ('remove', r'\bREMOVE|\bABANDON|\bCUT,? CAP|\bDEMO')):
        if re.search(rx, t):
            acts.add(name)
    if re.search(r'\bINSTALL\s+NEW\b|\bNEW\b', t) or not acts:
        if not (acts & {'test', 'temporary', 'remove'}):
            acts.add('new')
    if 'connect' not in acts and re.search(r'\bEXIST|\bPROTECT', t) and 'CONNECTION' not in nouns:
        acts = {'existing'}
    action = frozenset(acts)
    sizes = set(re.findall(r'(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*(?:"|”|IN\b|INCH)', t))
    system = 'sewer' if re.search(r'SEWER|SANITARY|\bSS\b|\bSSMH', t) and 'STORM' not in t else \
             'water' if re.search(r'WATER|HYDRANT|C-?900|\bDIP\b', t) else \
             'storm' if re.search(r'STORM|CATCH|INLET|COMBO|CULVERT|RCP', t) else None
    return action, frozenset(nouns), frozenset(sizes), system


def match_bid_line(desc, plan_items):
    """plan_items: [(text, count, evidence, source)]. Returns the matching plan items (same
    action and item words; sizes agree where both give them). Station callouts win over
    keyed bubbles for the same item."""
    a, n, z, y = signature(desc)
    if not n:
        return []
    hits = []
    for it in plan_items:
        a2, n2, z2, y2 = signature(it[0])
        # the bid line's action(s) must all be in the note's ("1\" METER ASSEMBLY" = new; a
        # "RELOCATE & INSTALL NEW" note is new too)
        if not a <= a2 or n2 != n:
            continue
        # a sewer manhole is not a storm manhole: when the bid names the system, the plan item
        # must not name a different one (and a bare 'MANHOLE' note only counts for storm/unnamed)
        if y and y2 and y != y2:
            continue
        if y in ('sewer', 'water') and y2 is None and n & {'MANHOLE', 'CLEANOUT', 'LATERAL', 'SERVICE'}:
            continue
        if z and z2 and not (z & z2):
            continue
        hits.append(it)
    if any(h[3] == 'fitting' for h in hits):
        fit = [h for h in hits if h[3] == 'fitting']
        keyed = [h for h in hits if h[3] != 'fitting']
        # station callouts are exact; but keyed bubbles counting MORE means some valves have a
        # bubble and no callout - the caller turns that into a CHECK
        if keyed and sum(h[1] for h in keyed) > sum(h[1] for h in fit):
            fit = [(h[0], h[1], h[2], h[3], dict(more_bubbles=sum(k[1] for k in keyed))) for h in fit]
        hits = fit
    return hits


MATFAM = [('DIP', r'DUCTILE|\bDIP?\b|\bD\.I\.'), ('C900', r'C-?900|C-?909|DR-?1[48]'), ('SDR', r'SDR|SEWER PVC|D-?3034'),
          ('POLY', r'C-?901|\bCTS\b|\bPOLY\b|COPPER'), ('HDPE', r'HDPE|POLYETHYLENE'), ('RCP', r'RCP|REINFORCED CONCRETE'), ('PVC', r'\bPVC\b'), ('STEEL', r'STEEL')]


def pipe_sig(text):
    t = text.upper()
    fam = next((f for f, rx in MATFAM if re.search(rx, t)), None)
    size = re.findall(r'(?<![\d.\-x])(\d{1,2})\s*(?:"|”|IN\b|INCH)', t)
    act = 'remove' if re.search(r'\bREMOVE|\bABANDON|\bDEMO|\bCUT', t) else \
          'temporary' if re.search(r'\bTEMP', t) else 'new'
    return act, fam, size[0] if size else None


def match_pipe_line(desc, plan_items):
    """A water / sewer pipe bid line (LF) to keyed notes of the same size + material family."""
    a, f, z = pipe_sig(desc)
    if not z:
        return []
    out = []
    for it in plan_items:
        if it[3] != 'keyed':
            continue
        a2, f2, z2 = pipe_sig(it[0])
        if z2 == z and a2 == a and f2 and (f == f2 or (f, f2) in {('PVC', 'SDR'), ('SDR', 'PVC'), ('PVC', 'C900'), ('C900', 'PVC')}) \
                and (it[4] or {}).get('qty', {}).get('LF'):
            out.append(it)
    return out


# ---------- paving / concrete / surface items ----------
SURF = [('ASPHALT', r'\bHMA\b|ASPHALT|BITUMINOUS|(?<!CONCRETE )PAVEMENT(?!\s+MARK)'), ('CONCRETE PAVEMENT', r'CONCRETE\s+PAVEMENT|\bPCC\b'), ('BASE', r'UTBC|ROAD\s?BASE|BASE COURSE|UNTREATED BASE'),
        ('CURB', r'C\s?&\s?G|CURB|GUTTER'), ('SIDEWALK', r'SIDEWALK|\bWALK\b'), ('FLATWORK', r'FLATWORK'),
        ('APRON', r'APRON|DRIVE\s?APPROACH|DRIVEWAY'), ('PAVER', r'PAVERS?\b'), ('TOPSOIL', r'TOPSOIL'), ('SOD', r'\bSOD\b|TURF'),
        ('WATERWAY', r'WATERWAY'), ('TRACK', r'\bRR\b|RAIL(?:ROAD)?\s+TRACK'), ('LANDSCAPE', r'LANDSCAP'),
        ('WALL', r'\bWALL\b'), ('STRIPING', r'STRIP(?:E|ING)')]


def surface_sig(text):
    """(actions, materials, thicknesses) of a surface item: what it IS, not how it is worded."""
    t = text.upper().replace('REMOVE/REPLACE', 'REMOVE AND REPLACE')
    mats = frozenset(n for n, rx in SURF if re.search(rx, t))
    acts = set()
    if re.search(r'\bR\s?[&/]\s?R\b|REMOVE\s*(?:&|AND)\s*REPLACE|\bREPLACE\b', t):
        acts = {'remove', 'new'}
    elif re.search(r'\bREMOVE|\bDEMO\b|\bDEMOLISH|\bSAWCUT', t):
        acts = {'remove'}
    elif re.search(r'\bSALVAGE', t):
        acts = {'salvage'}
    else:
        acts = {'new'}                 # "6\" CONCRETE SIDEWALK", "PAVER RESTORATION", "TOPSOIL TO GRADE"
    if re.search(r'\bTEMP', t):
        acts = {'temporary'}
    thick = frozenset(re.findall(r'(?<!\d/)(?<![\d.])(\d{1,2})\s*(?:"|”|IN\b|INCH)', t))   # 12" in HMA/12" UTBC, not 2" in 1/2"
    return frozenset(acts), mats, thick


UNIT_SF = {'SF': 1.0, 'SY': 9.0, 'LF': None, 'CY': None, 'EA': None}


def match_surface_line(desc, unit, plan_items):
    """A paving / concrete bid line to keyed notes with quantity tags in a compatible unit.
    Same actions, same materials; thicknesses must agree where both state them."""
    a, m, z = surface_sig(desc)
    if not m:
        return [], None
    u = unit.upper().rstrip('.').replace('L.F', 'LF')
    u = {'FT': 'LF', 'FOOT': 'LF', 'FEET': 'LF', 'SQ FT': 'SF', 'SQ YD': 'SY'}.get(u, u)
    hits = []
    for it in plan_items:
        if it[3] != 'keyed' or not it[4]:
            continue
        a2, m2, z2 = surface_sig(it[0])
        if a2 != a or m2 != m or (z and z2 and z != z2):
            continue
        hits.append(it)
    return hits, u


def surface_qty(hits, unit):
    """Sum of the tags on the hits, converted to the bid unit. Returns (qty, off_unit_tags)."""
    tot, off = 0.0, []
    for h in hits:
        for q, u, pg in h[4]['tags']:
            if u == unit:
                tot += q
            elif unit in ('SF', 'SY') and u in ('SF', 'SY'):
                tot += q * UNIT_SF[u] / UNIT_SF[unit]
            else:
                off.append(f'{q:g} {u}')
    return tot, off
