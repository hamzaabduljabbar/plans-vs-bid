"""Read drainage levels that are printed as LABELS on the drawing (Civil 3D style),
not in a schedule table. Typical US storm plan/profile sheets:

    60IN MH 2                      <- structure label
    STA:2+57.86 OFF:1.80R
    RIM:4292.99
    SUMP:4287.63
    INV IN:4288.63 15" Reinforced Concrete Pipe N
    INV OUT:4288.63 15" Reinforced Concrete Pipe S

    30.86' of 15" Reinforced Concrete Pipe @ 0.44%   <- pipe label

Every structure is usually labelled more than once (plan view + profile). Those copies
are independent witnesses: if they agree the value is HIGH, one copy is MEDIUM, if they
disagree the value is withheld (blank + flagged). Pipes are linked to their two
structures only when exactly one upstream/downstream pair fits the printed length,
slope, size and pipe direction; that link is marked as inferred.

Usage: python scripts/callouts.py PLANS.pdf OUTDIR [--min-cover 2.0] [--pages 3,4]
"""
import json, math, os, re, sys, itertools, html, base64
import pymupdf
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipetrace as T  # noqa: E402

# --- label grammar: one line = one fact. Three styles seen on public US sets:
#   Civil 3D:   INV IN:4288.63 15" Reinforced Concrete Pipe N     RIM:4292.99   STA:2+57.86 OFF:1.80R
#   MnDOT-ish:  S-IE.(OUT) 846.61 (42" RCP)                       TC. 867.64 (HEIGHT = 22.70')
#   Peoria:     12" CMP INV ELEVATION = 636.91                     RIM ELEVATION = 714.97
EL = r'(?P<el>-?\d{1,5}\.\d{1,3})'
DIRS = r'(?:NE|NW|SE|SW|N|S|E|W)'
STA_L = re.compile(r'^STA\.?\s*:?\s*(?P<sta>\d+\+\d+(?:\.\d+)?)\s*,?\s*(?:OFF(?:SET)?\.?\s*:?\s*(?P<off>-?[\d.]+\s*\'?\s*[LR]?T?))?', re.I)
RIM_L = re.compile(r'^(?:RIM|T\.?C|TOP|TOC|GRATE|FRAME)\.?\s*(?:EL(?:EV(?:ATION)?)?\.?)?\s*[:=]?\s*' + EL, re.I)
SUMP_L = re.compile(r'^SUMP\s*(?:EL(?:EV(?:ATION)?)?\.?)?\s*[:=]?\s*' + EL, re.I)
INV_L = [
    re.compile(r'^INV(?:ERT)?\.?\s*(?P<io>IN|OUT)?\s*[:=]?\s*' + EL + r'\s*(?:(?P<ex>EX\.?\s*)?(?P<dia>\d+)\s*(?:"|”|IN\b)\s*(?P<mat>[A-Za-z][A-Za-z .]*?))?\s*(?P<dir>\b' + DIRS + r'\b)?\s*$', re.I),
    re.compile(r'^(?P<dir>' + DIRS + r')?\s*-?\s*I\.?E\.?\s*\(?\s*(?P<io>IN|OUT)?\s*\)?\.?\s*' + EL + r'\s*(?:\(\s*(?P<ex>EX\.?\s*)?(?P<dia>\d+)\s*(?:"|”)\s*(?P<mat>[A-Za-z][A-Za-z .]*?)\s*\))?', re.I),
    re.compile(r'^(?P<ex>EX\.?\s*)?(?P<dia>\d+)\s*(?:"|”)\s*(?P<mat>[A-Za-z][A-Za-z .]*?)\s+INV(?:ERT)?\.?\s*(?P<io>IN|OUT)?\s*(?:EL(?:EV(?:ATION)?)?\.?)?\s*[:=]\s*' + EL, re.I),
    # size first, direction in brackets:  48" INV IN(E) = 18.43   8" VCP INV OUT(S)=25.03
    re.compile(r'^(?P<dia>\d+)\s*(?:"|”)\s*(?:(?P<mat>[A-Za-z]{2,6})\s+)?INV(?:ERT)?\.?\s*(?P<io>IN|OUT)?\s*\(\s*(?P<dir>' + DIRS + r')\s*\)\s*[:=]?\s*' + EL + r'\s*$', re.I),
    # direction (or EXIST.) in brackets, "=" optional:  INV IN (N) 404.65   INV IN(N)= 280.55
    re.compile(r'^INV(?:ERT)?\.?\s*(?P<io>IN|OUT)?\s*\(\s*(?:(?P<dir>' + DIRS + r')|(?P<ex>EXIST\.?|EX\.?))\s*\)\s*[:=]?\s*' + EL + r'\s*$', re.I),
]
PIPE = re.compile(r"(?P<len>\d+(?:\.\d+)?)\s*(?:'|LF)\s*(?:of\s*|-\s*)?(?P<dia>\d+)\s*(?:\"|IN\b|”)\s*(?:(?P<cls>C\s?\d|CL(?:ASS)?\s*[IVX\d]+)\s+)?(?P<mat>[A-Za-z][A-Za-z .]*?)\s*@\s*(?P<slope>-?\d+(?:\.\d+)?)\s*%", re.I)


# "43 L.F. OF 15" DIA. CMP" / "100.2' OF 8" PVC C900 WATER MAIN" (no slope printed): only a drawn-pipe trace can place these
PIPE_NOSLOPE = re.compile(r"(?P<len>\d+(?:\.\d+)?)\s*(?:L\.?\s?F\.?|')\s+OF\s+(?P<dia>\d+)\s*(?:\"|IN\b|”)\s*(?:DIA\.?\s*)?(?P<mat>RCP|CMP|PVC|HDPE|DIP|DUCTILE IRON|VCP|CPP|PP|RCPP|STORM SEWER)", re.I)


PIPE_REPLACE = re.compile(r"REPLACE(?:\s+WITH)?\s+(?P<len>\d+(?:\.\d+)?)\s*L\.?\s?F\.?\s+OF\s+(?P<mat>[^\"”]*?)(?P<dia>\d+)\s*(?:\"|”)", re.I)


COORD_L = re.compile(r'^(?:N|E|NORTHING|EASTING)\s*[:=]\s*-?\d{5,}(?:\.\d+)?\s*$', re.I)
NOT_A_NAME = re.compile(r'\bLF\b|%|^\d+\s*(?:"|”)\s*[A-Z]{2,5}\b|CUTOUT|CURB|GUTTER|SEE |NOTE|MATCH', re.I)


def classify(line):
    if COORD_L.match(line): return 'coord', None
    if (m := STA_L.match(line)): return 'sta', m
    if (m := RIM_L.match(line)): return 'rim', m
    if (m := SUMP_L.match(line)): return 'sump', m
    for rx in INV_L:
        if (m := rx.match(line)): return 'inv', m
    return 'other', None


OPP = {'N': 'S', 'S': 'N', 'E': 'W', 'W': 'E', 'NE': 'SW', 'SW': 'NE', 'NW': 'SE', 'SE': 'NW'}


def dec_places(s):
    return len(s.split('.')[1]) if '.' in s else 0


# pipe-run label patterns from a user's style profile (intake.py); empty unless a profile is loaded
EXTRA_LABELS = []


def read(pdf, pages=None):
    """A structure label = a name line followed by data lines (station, rim, sump, inverts).
    A block can hold several labels. A label counts only if it has a rim or an invert."""
    doc = pymupdf.open(pdf)
    structs, pipes = [], []
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for b in page.get_text('dict')['blocks']:
            if b.get('type') != 0:
                continue
            lb = [(''.join(sp['text'] for sp in ln['spans']).strip(), list(ln['bbox'])) for ln in b['lines']]
            lb = [(t, bb) for t, bb in lb if t]
            text = '\n'.join(t for t, _ in lb)
            box = [round(v, 1) for v in b['bbox']]
            lines = [t for t, _ in lb]
            lboxes = [bb for _, bb in lb]
            kinds = [classify(l) for l in lines]
            cur = None
            def close():
                if cur and (cur['rim'] or any(iv['dia'] for iv in cur['inverts'])):
                    structs.append(cur)
            for k, (line, (kind, m)) in enumerate(zip(lines, kinds)):
                if kind == 'other':
                    nxt = kinds[k + 1][0] if k + 1 < len(kinds) else None
                    close(); cur = None
                    if nxt in ('sta', 'rim', 'sump', 'inv', 'coord') and len(line) <= 45 and not NOT_A_NAME.search(line):
                        cur = dict(name=re.sub(r'\s+', ' ', line), sta=None, off=None, page=pi + 1, bbox=box,
                                   lbox=list(lboxes[k]), rim=None, sump=None, inverts=[], raw=line)
                    continue
                if cur is None:
                    continue
                cur['raw'] += '\n' + line
                cur['lbox'] = union(cur['lbox'], lboxes[k])
                if kind == 'coord':
                    continue
                if kind == 'sta':
                    cur['sta'] = m['sta']; cur['off'] = (m['off'] or '').replace("'", '').replace(' ', '').rstrip('T') or None
                elif kind == 'rim' and cur['rim'] is None:
                    cur['rim'] = m['el']
                elif kind == 'sump':
                    cur['sump'] = m['el']
                elif kind == 'inv':
                    g = m.groupdict()
                    cur['inverts'].append(dict(io=(g.get('io') or '').upper() or None, el=g['el'],
                                               dia=g.get('dia'), mat=(g.get('mat') or '').strip() or None,
                                               dir=(g.get('dir') or '').upper() or None, existing=bool(g.get('ex'))))
            close()
            for m in PIPE.finditer(text):
                # the line(s) this label sits on, not the whole block
                own = [bb for t, bb in lb if m.group(0).split()[0] in t and m['slope'] in t] or \
                      [bb for t, bb in lb if m['len'] in t or m['slope'] in t]
                lbox = list(box)
                if own:
                    lbox = own[0]
                    for bb in own[1:]:
                        lbox = union(lbox, bb)
                # existing / to-be-removed pipe printed with a length: not new work
                own_txt = ' '.join(t for t, _ in lb if m['len'] in t or m['slope'] in t)
                gone = bool(re.search(r'\bEXIST|\bEX\.?\s|\bABANDON|\bREMOVE\b', own_txt, re.I)) and \
                    not re.search(r'REPLACE|PROP', own_txt, re.I)
                pipes.append(dict(len=m['len'], dia=m['dia'], mat=m['mat'].strip(), slope=m['slope'], cls=class_no(m['cls']),
                                  page=pi + 1, bbox=box, lbox=lbox, raw=m.group(0), existing=gone))
            if not PIPE.search(text):
                pid = re.search(r'PIPE\s*#\s*(\w+)', text, re.I)
                flat = re.sub(r'\s+', ' ', text)
                # "REMOVE 40 L.F. OF 12" CMP ... AND REPLACE WITH 40 L.F. OF PIPE CULVERT, ... 12"" and
                # "REMOVE AND REPLACE 24 L.F. OF STORM SEWER, ... 12"": the NEW pipe is the replace part
                reps = list(PIPE_REPLACE.finditer(flat))
                ms = reps or list(PIPE_NOSLOPE.finditer(flat))
                if not ms:
                    # label formats the user confirmed for their firm (style profile)
                    for rx in EXTRA_LABELS:
                        ms = list(rx.finditer(flat))
                        if ms:
                            break
                # "REMOVE 100 LF OF 18" RCP" with no replace clause is removal only, never new pipe
                remove_only = not reps and re.search(r'\bREMOVE\b|\bABANDON|\bEXIST', flat, re.I)
                for m in ms:
                    pipes.append(dict(len=m['len'], dia=m['dia'], mat=(m['mat'] or '').strip(' ,'), slope=None,
                                      pid=pid[1] if pid and len(ms) == 1 else None, replaced=bool(reps),
                                      existing=bool(remove_only),
                                      page=pi + 1, bbox=box, lbox=list(box), raw=m.group(0)))
    return doc, structs, pipes


def class_no(c):
    """'C5' / 'CL V' / 'CLASS III' -> '5' / '5' / '3'."""
    if not c:
        return None
    r = re.sub(r'^C(?:L(?:ASS)?)?\s*', '', c.strip(), flags=re.I).upper()
    return {'I': '1', 'II': '2', 'III': '3', 'IV': '4', 'V': '5'}.get(r, r)


def union(a, b):
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def add_anchors(doc, structs, pipes):
    """Where each label points on the drawing. A leader is a chain of drawn line segments that
    starts at the label's text and leaves it; its far end is the anchor. Only a label with
    exactly one leader gets an anchor from it. A pipe label with no leader sits on its pipe,
    so its own centre is used. Anchors are only used to choose between pairs the printed
    numbers already allow; they never link a pipe on their own."""
    by_page = {}
    for l in structs + pipes:
        by_page.setdefault(l['page'], []).append(l)
    for pg, labels in by_page.items():
        # leaders are drawn dark; grey/coloured background linework (aerials, existing
        # utilities) is left out so it cannot pose as a leader
        segs = [(tuple(it[1]), tuple(it[2])) for d in doc[pg - 1].get_drawings()
                if d['type'] == 's' and d.get('color') is not None and max(d['color'] or (1,)) < 0.3
                for it in d['items'] if it[0] == 'l']
        grid = {}
        cell = lambda p: (int(p[0] // 4), int(p[1] // 4))
        for i, (a, b) in enumerate(segs):
            grid.setdefault(cell(a), []).append(i); grid.setdefault(cell(b), []).append(i)

        def at(pt):
            c = cell(pt)
            return {i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in grid.get((c[0] + dx, c[1] + dy), ())
                    if math.dist(segs[i][0], pt) < 1 or math.dist(segs[i][1], pt) < 1}

        def inbox(pt, bb, t=6):
            return bb[0] - t <= pt[0] <= bb[2] + t and bb[1] - t <= pt[1] <= bb[3] + t

        def leader_ends(bb, tol):
            near = {i for cx in range(int((bb[0] - 6) // 4), int((bb[2] + 6) // 4) + 1)
                    for cy in range(int((bb[1] - 6) // 4), int((bb[3] + 6) // 4) + 1) for i in grid.get((cx, cy), ())}
            ends = []
            for i in near:
                a, b = segs[i]
                if inbox(a, bb, tol) == inbox(b, bb, tol) or math.dist(a, b) < 3:
                    continue
                cur = b if inbox(a, bb, tol) else a
                used = {i}
                for _ in range(8):
                    nx = at(cur) - used
                    if len(nx) != 1:
                        break
                    j = nx.pop(); used.add(j)
                    cur = segs[j][1] if math.dist(segs[j][0], cur) < 1 else segs[j][0]
                if not inbox(cur, bb, tol + 3):
                    ends.append(cur)
            return ends

        for l in labels:
            # tight first (busy sheets); a little looser only if that finds no leader at all
            ends = leader_ends(l['lbox'], 3) or leader_ends(l['lbox'], 6)
            if len(ends) == 1:
                l['anchor'] = ends[0]
            elif 'len' in l and not ends:
                bb = l['lbox']; l['anchor'] = ((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)
            else:
                l['anchor'] = None


def position_ok(p_anchor, a, b):
    """Does the pipe label point lie along the line between the two structures?"""
    ab = math.dist(a, b)
    if ab < 5:
        return None
    t = ((p_anchor[0] - a[0]) * (b[0] - a[0]) + (p_anchor[1] - a[1]) * (b[1] - a[1])) / ab ** 2
    q = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
    if math.dist(q, p_anchor) > 0.3 * ab + 15:
        # far off the line: most likely another view (plan vs profile) on the same sheet,
        # so this says nothing either way
        return None
    # on the line: between the two structures = agrees, beyond one end = differs
    return -0.1 <= t <= 1.1


def merge_structures(labels):
    """Group label copies by name; compare every field across copies."""
    groups = {}
    for s in labels:
        groups.setdefault(s['name'], []).append(s)
    # a generic name ("EX MH") used for several structures: split by station; if a copy has
    # no station it cannot be placed, so each copy then stands alone
    split = {}
    for name, copies in groups.items():
        stas = {c['sta'] for c in copies}
        # a pipe size is not an ID: 'EX 12" SWR' is as generic as 'EX MH'
        if stas == {None} and not re.search(r'\d', re.sub(r'\d+\s*(?:"|”)', '', name)) and len(copies) > 1:
            # generic name, no station, no number ("EX MH"): nothing proves these are one structure
            for k, c in enumerate(copies):
                split[f"{name} #{k + 1}"] = [c]
        elif len(stas) == 1:
            split[name] = copies
        elif None not in stas:
            for c in copies:
                split.setdefault(f"{name} @ {c['sta']}", []).append(c)
        else:
            for k, c in enumerate(copies):
                split[f"{name} #{k + 1}"] = [c]
    groups = split
    out = []
    for name, copies in groups.items():
        for c in copies:
            c['merged'] = name
        rec = dict(name=name, copies=len(copies), where=[(c['page'], c['bbox']) for c in copies], fields={})
        def field(key, vals):
            vals = [v for v in vals if v is not None]
            if not vals:
                return dict(value=None, conf='MISSING', seen=[])
            distinct = sorted(set(vals))
            if len(distinct) > 1:
                return dict(value=None, conf='CONFLICT', seen=vals)
            return dict(value=distinct[0], conf='HIGH' if len(vals) >= 2 else 'MEDIUM', seen=vals)
        rec['fields']['station'] = field('sta', [c['sta'] + (' ' + c['off'] if c['off'] else '') for c in copies if c['sta']])
        rec['fields']['rim'] = field('rim', [c['rim'] for c in copies])
        rec['fields']['sump'] = field('sump', [c['sump'] for c in copies])
        # inverts keyed by (io, dia, dir)
        keys = {}
        def kfun(iv): return (iv['io'], iv['dia'], iv['dir'])
        dup = {k for c in copies for k in [kfun(iv) for iv in c['inverts']] if [kfun(x) for x in c['inverts']].count(k) > 1}
        for ci, c in enumerate(copies):
            for j, iv in enumerate(c['inverts']):
                k = kfun(iv)
                # same size, no in/out, no direction twice in one label = two different pipes we
                # cannot tell apart: keep each as its own single-source value
                keys.setdefault(k + ((ci, j),) if k in dup else k, []).append(iv)
        # a view that omits the pipe size (profiles often do) belongs to the sized key with the
        # same in/out + direction, when exactly one such key exists
        for k in [k for k in keys if len(k) == 3 and k[1] is None and (k[0] or k[2])]:
            sized = [k2 for k2 in keys if len(k2) == 3 and k2[0] == k[0] and k2[2] == k[2] and k2[1]]
            if len(sized) == 1:
                keys[sized[0]] += keys.pop(k)
        inv = []
        for kk, ivs in keys.items():
            io, dia, d = kk[:3]
            f = field('inv', [x['el'] for x in ivs])
            # a copy that lacks this invert entirely is not a contradiction, but counts as fewer witnesses
            f.update(io=io, dia=dia, dir=d, mat=ivs[0]['mat'], existing=ivs[0].get('existing', False))
            inv.append(f)
        # copies that list a different SET of inverts -> flag
        sets = {tuple(sorted((iv['io'] or '', iv['dia'] or '', iv['dir'] or '') for iv in c['inverts'])) for c in copies}
        rec['invert_sets_differ'] = len(sets) > 1
        rec['inverts'] = sorted(inv, key=lambda x: (x['io'] or '', x['dir'] or '', x['dia'] or ''))
        rec['station_parts'] = (copies[0]['sta'], copies[0]['off'])
        rec['anchors'] = {}
        for c in copies:
            if c.get('anchor'):
                rec['anchors'].setdefault(c['page'], []).append(c['anchor'])
        out.append(rec)
    return sorted(out, key=lambda r: r['name'])


def merge_pipes(labels):
    groups = {}
    for k, p in enumerate(labels):
        # with no slope printed, two equal labels are only the same pipe if they carry the same
        # pipe number; otherwise each label stands alone
        extra = (p.get('pid') or f'#{k}',) if p['slope'] is None else ()
        # one view may print the pipe class ("15\"C5") and another not: same pipe
        groups.setdefault((p['len'], p['dia'], p['slope'], bool(p.get('existing'))) + extra, []).append(p)
    out = []
    for (L, dia, slope, ex, *extra), ps in groups.items():
        classes = {p['cls'] for p in ps if p.get('cls')}
        cls = classes.pop() if len(classes) == 1 else None
        out.append(dict(len=L, dia=dia, slope=slope, cls=cls, mat=ps[0]['mat'], copies=len(ps), pid=ps[0].get('pid'),
                        existing=ex, raw=ps[0].get('raw'),
                        mats=sorted({p['mat'].strip().upper() for p in ps if p.get('mat')}),
                        conf='HIGH' if len(ps) >= 2 else 'MEDIUM',
                        where=[(p['page'], p['bbox']) for p in ps],
                        anchors=[(p['page'], p['anchor']) for p in ps if p.get('anchor')]))
    return out


def station_distance(a, b):
    def parse(v):
        m = re.match(r'(\d+)\+([\d.]+)\s+(-?[\d.]+)\s*([LR]?)', v or '')
        if not m: return None
        off = abs(float(m[3])) * (-1 if m[4] == 'L' else 1)
        return int(m[1]) * 100 + float(m[2]), off
    pa, pb = parse(a), parse(b)
    if not pa or not pb: return None
    return math.hypot(pa[0] - pb[0], pa[1] - pb[1])


def link_pipes(structs, pipes):
    """Find the (upstream OUT, downstream IN) pair each pipe label belongs to.
    A pair fits when: same diameter, upstream OUT direction is opposite to downstream IN
    direction (when both printed), and the invert drop agrees with length x slope inside
    the printed rounding. Link only when exactly one pair fits."""
    outs, ins = [], []
    st = {s['name']: s['fields']['station']['value'] for s in structs}
    anc = {s['name']: s.get('anchors', {}) for s in structs}
    for s in structs:
        for iv in s['inverts']:
            if iv['value'] is None:
                continue
            (outs if iv['io'] == 'OUT' else ins if iv['io'] == 'IN' else []).append((s['name'], iv))
    for p in pipes:
        if p['slope'] is None:
            p['candidates'] = []; p['link'] = 'none'
            continue
        L, sl = float(p['len']), float(p['slope'])
        hl = 0.5 * 10 ** -dec_places(p['len'])
        hs = 0.5 * 10 ** -dec_places(p['slope'])
        cands = []
        for (a, o), (b, i) in itertools.product(outs, ins):
            # a label that omits the pipe size may still be this pipe; everything else must fit
            if a == b or (o['dia'] or p['dia']) != p['dia'] or (i['dia'] or p['dia']) != p['dia']:
                continue
            size_assumed = not (o['dia'] and i['dia'])
            if o['dir'] and i['dir'] and OPP.get(o['dir']) != i['dir']:
                continue
            hi = 0.5 * 10 ** -dec_places(o['value']) + 0.5 * 10 ** -dec_places(i['value'])
            drop = float(o['value']) - float(i['value'])
            # implied slope interval from inverts vs printed slope interval
            lo_s = (drop - hi) / (L + hl) * 100 if drop - hi >= 0 else (drop - hi) / (L - hl) * 100
            hi_s = (drop + hi) / (L - hl) * 100
            if lo_s <= sl + hs and hi_s >= sl - hs:
                cands.append(dict(up=a, down=b, up_inv=o['value'], down_inv=i['value'],
                                  implied_slope=round(drop / L * 100, 3), size_assumed=size_assumed))
        # second, independent check: distance between the two structures from their printed
        # station/offset should match the pipe length (straight alignment). Used to break ties.
        for c in cands:
            d = station_distance(st.get(c['up']), st.get(c['down']))
            c['station_dist'] = round(d, 2) if d is not None else None
            c['station_ok'] = d is not None and abs(d - L) <= max(2.0, 0.05 * L)
        # third check: on the drawing, the pipe label sits between the two structures
        for c in cands:
            res = []
            for pg, pa in p.get('anchors', []):
                A, B = anc.get(c['up'], {}).get(pg, []), anc.get(c['down'], {}).get(pg, [])
                if len(A) == 1 and len(B) == 1:
                    r = position_ok(pa, A[0], B[0])
                    if r is not None:
                        res.append(r)
            c['position_ok'] = None if not res else all(res)
        if len(cands) > 1 and sum(c['station_ok'] for c in cands) == 1:
            cands_all = cands
            cands = [c for c in cands if c['station_ok']]
            p['tie_broken_by'] = 'station/offset distance'
            p['rejected'] = [c for c in cands_all if not c['station_ok']]
        elif len(cands) > 1 and sum(c['position_ok'] is True for c in cands) == 1                 and all(c['position_ok'] is False for c in cands if c['position_ok'] is not True):
            cands_all = cands
            cands = [c for c in cands if c['position_ok']]
            p['tie_broken_by'] = 'position on drawing'
            p['rejected'] = [c for c in cands_all if not c['position_ok']]
        p['candidates'] = cands
        if len(cands) == 1 and cands[0]['size_assumed'] and not (cands[0]['position_ok'] or cands[0]['station_ok']):
            # numbers alone are weak when a size is missing; need the drawing to confirm
            p['link'] = 'ambiguous'
            p['note'] = (f"fits {cands[0]['up']} -> {cands[0]['down']} only if the unprinted pipe size is "
                         f"{p['dia']}\", and nothing on the drawing confirms it")
        elif len(cands) == 1:
            p.update(link='inferred', **cands[0])
        else:
            p['link'] = 'none' if not cands else 'ambiguous'
    # one structure pair can carry one pipe: if two labels claim the same pair, link neither
    claims = {}
    for p in pipes:
        if p['link'] == 'inferred':
            claims.setdefault((p['up'], p['down'], p['up_inv'], p['down_inv']), []).append(p)
    for ps in claims.values():
        if len(ps) > 1:
            # the drawing settles it only if exactly one label sits between the two structures
            # and every other one is shown NOT to
            good = [p for p in ps if p.get('position_ok') is True]
            if len(good) == 1 and all(p.get('position_ok') is False for p in ps if p is not good[0]):
                good[0]['tie_broken_by'] = 'position on drawing'
                ps = [p for p in ps if p is not good[0]]
            for p in ps:
                p['link'] = 'ambiguous'
                p['note'] = 'another pipe label fits the same two structures: ' + ', '.join(f"{q['len']}'" for q in ps if q is not p)
                for k in ('up', 'down', 'up_inv', 'down_inv', 'implied_slope', 'station_dist', 'station_ok', 'size_assumed', 'position_ok'):
                    p.pop(k, None)
    return pipes


def issues(structs, pipes, min_cover_ft):
    out = []
    def add(sev, kind, where, msg):
        out.append(dict(severity=sev, kind=kind, where=where, message=msg))
    for s in structs:
        f = s['fields']
        for k in ('rim', 'sump', 'station'):
            if f[k]['conf'] == 'CONFLICT':
                add('HIGH', 'Labels disagree', s['name'], f"{k} printed differently on different views: {', '.join(f[k]['seen'])}. Withheld.")
        for iv in s['inverts']:
            if iv['conf'] == 'CONFLICT':
                add('HIGH', 'Labels disagree', s['name'], f"INV {iv['io']} {iv['dia']}\" {iv['dir'] or ''} printed as {', '.join(iv['seen'])}. Withheld.")
        if s['invert_sets_differ']:
            add('MEDIUM', 'Labels disagree', s['name'], 'Different views list a different set of pipe connections.')
        if s['copies'] == 1:
            add('LOW', 'Single source', s['name'], 'Labelled once only; nothing to cross-check against.')
        rim = f['rim']['value']; sump = f['sump']['value']
        ins = [iv for iv in s['inverts'] if iv['io'] == 'IN' and iv['value']]
        outs = [iv for iv in s['inverts'] if iv['io'] == 'OUT' and iv['value']]
        if rim is None and f['rim']['conf'] == 'MISSING':
            add('MEDIUM', 'Missing data', s['name'], 'No rim elevation printed.')
        if not s['inverts']:
            add('MEDIUM', 'Missing data', s['name'], 'No inverts printed.')
        for o in outs:
            for i in ins:
                if float(o['value']) > float(i['value']) + 1e-9:
                    gap = float(o['value']) - float(i['value'])
                    add('HIGH' if gap > 0.05 else 'MEDIUM', 'Outlet above inlet', s['name'],
                        f"INV OUT {o['value']} is higher than INV IN {i['value']} ({i['dia']}\" {i['dir'] or ''}): by {gap:.2f} ft.")
        if sump and s['inverts']:
            low = min(float(iv['value']) for iv in s['inverts'] if iv['value'])
            if float(sump) > low + 1e-9:
                add('HIGH', 'Sump above invert', s['name'], f"Sump {sump} is above the lowest invert {low:.2f}.")
        if rim:
            for iv in s['inverts']:
                if iv['value'] and iv['dia']:
                    cover = float(rim) - float(iv['value']) - int(iv['dia']) / 12.0
                    if cover < min_cover_ft:
                        inlet = re.search(r'(^|\W)(CB|INLET|GRATE|DI|YD|COMBO)(\W|$)|CATCH', s['name'], re.I)
                        add('LOW' if inlet else 'MEDIUM', 'Shallow cover', s['name'],
                            f"{iv['dia']}\" pipe ({iv['io']} {iv['dir'] or ''}): rim {rim} - invert {iv['value']} - pipe {int(iv['dia'])/12:.2f} ft = {cover:.2f} ft cover at the structure (limit {min_cover_ft} ft)." + (" Inlet rims sit at the gutter, so short leads are often shallow by design." if inlet else ""))
    for p in pipes:
        tag = f"{p['len']}' of {p['dia']}\"" + (f" @ {p['slope']}%" if p['slope'] is not None else '')
        t = p.get('trace') or {}
        if t.get('status') == 'traced' and t.get('length_ok') is False:
            add('MEDIUM', 'Drawn length differs', tag, f"Drawn line {t['ends'][0]} - {t['ends'][1]} measures {t['ft']} ft by the scale bar; label says {p['len']} ft.")
        if p['slope'] is None:
            pass
        elif float(p['slope']) < 0:
            add('HIGH', 'Back-fall', tag, 'Printed slope is negative.')
        elif float(p['slope']) == 0:
            add('MEDIUM', 'Flat pipe', tag, 'Printed slope is 0%. Fine for storage pipe, wrong for a conveyance pipe.')
        if p['link'] == 'none' and p['slope'] is None:
            add('MEDIUM', 'Pipe not matched', tag, 'No slope printed, and the drawn line could not be traced to two structures with a matching length (' + ((p.get('trace') or {}).get('status') or 'no trace') + ').')
        elif p['link'] == 'none':
            add('MEDIUM', 'Pipe not matched', tag, 'No upstream/downstream invert pair fits this length and slope. Either a label is wrong or an end is not labelled.')
        elif p['link'] == 'ambiguous' and p.get('note'):
            add('MEDIUM', 'Pipe not matched', tag, 'Not linked: ' + p['note'] + '. Check which length is right.')
        elif p['link'] == 'ambiguous':
            add('LOW', 'Pipe not matched', tag, f"{len(p['candidates'])} structure pairs fit; not linked: " + '; '.join(f"{c['up']}->{c['down']}" for c in p['candidates']))
    # every OUT invert should feed exactly one pipe
    used = {(p['up'], p['up_inv']) for p in pipes if p['link'] == 'inferred'} | {(p['down'], p['down_inv']) for p in pipes if p['link'] == 'inferred'}
    for s in structs:
        for iv in s['inverts']:
            if iv['value'] and (s['name'], iv['value']) not in used:
                add('LOW', 'Unmatched connection', s['name'],
                    f"INV {iv['io']} {iv['value']} {iv['dia']}\" {iv['dir'] or ''} has no matching pipe label (existing pipe or off this sheet?).")
    order = {'HIGH': 0, 'MEDIUM': 1, 'LOW': 2}
    return sorted(out, key=lambda x: (order[x['severity']], x['kind'], x['where']))


def crop(doc, page, bbox, pad=40, zoom=2.5, fmt='PNG'):
    """Text boxes are in unrotated page space. Render that region unrotated, then turn the
    image the way the sheet is displayed so the labels read upright."""
    import io
    from PIL import Image
    p = doc[page - 1]
    rot = p.rotation
    if rot:
        p.set_rotation(0)
    r = pymupdf.Rect(bbox)
    r = pymupdf.Rect(r.x0 - pad, r.y0 - pad, r.x1 + pad, r.y1 + pad) & p.rect
    if r.is_empty:
        return ''
    pix = p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=r)
    if rot:
        p.set_rotation(rot)
    im = Image.open(io.BytesIO(pix.tobytes('png')))
    if rot:
        im = im.rotate(-rot, expand=True)
    buf = io.BytesIO()
    if fmt == 'JPEG':
        im.convert('RGB').save(buf, 'JPEG', quality=72, optimize=True)
    else:
        im.save(buf, 'PNG')
    return base64.b64encode(buf.getvalue()).decode()


def trace_note(p):
    t = p.get('trace')
    if not t:
        return ''
    if t['status'] != 'traced':
        return 'drawn line: ' + t['status']
    s = f"drawn line traced {t['ends'][0]} - {t['ends'][1]}"
    if t['ft'] is not None:
        s += f", {t['ft']} ft by scale bar ({'agrees' if t['length_ok'] else 'differs from'} printed {p['len']} ft)"
    if t.get('agrees') is False:
        s += '; tracer ran to other structures (inconclusive on busy sheets)'
    return s


def station_check(p):
    if p['link'] != 'inferred':
        return ''
    if p.get('station_dist') is None:
        return 'n/a (no stations)'
    if p.get('station_ok'):
        return f"agrees ({p['station_dist']} ft)"
    return f"differs ({p['station_dist']} ft): other alignment or curve? check"


def write_excel(path, structs, pipes, iss, src):
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill, Font, Alignment
    FILL = {'HIGH': 'C6EFCE', 'MEDIUM': 'FFEB9C', 'CONFLICT': 'FFC7CE', 'MISSING': 'EDEDED', 'inferred': 'BDD7EE',
            'none': 'FFC7CE', 'ambiguous': 'FFEB9C'}
    def fill(c, k):
        if k in FILL: c.fill = PatternFill('solid', fgColor=FILL[k])
    wb = Workbook()
    ws = wb.active; ws.title = 'Issues'
    ws.append(['Severity', 'Issue', 'Where', 'Detail'])
    for i in iss:
        ws.append([i['severity'], i['kind'], i['where'], i['message']])
        fill(ws.cell(ws.max_row, 1), {'HIGH': 'CONFLICT', 'MEDIUM': 'MEDIUM', 'LOW': 'MISSING'}[i['severity']])
    ws2 = wb.create_sheet('Structures')
    ws2.append(['Structure', 'Station / offset', 'Rim (ft)', 'Sump (ft)', 'In/Out', 'Pipe (in)', 'Direction', 'Invert (ft)', 'Labelled', 'Notes'])
    for s in structs:
        f = s['fields']
        first = True
        for iv in (s['inverts'] or [None]):
            row = [s['name'] if first else '', f['station']['value'] if first else '', f['rim']['value'] if first else '',
                   f['sump']['value'] if first else '']
            row += [iv['io'], iv['dia'], iv['dir'], iv['value']] if iv else ['', '', '', '']
            row += [f"{s['copies']}x" if first else '', '']
            ws2.append(row)
            r = ws2.max_row
            if first:
                fill(ws2.cell(r, 3), f['rim']['conf']); fill(ws2.cell(r, 4), f['sump']['conf'])
            if iv:
                fill(ws2.cell(r, 8), iv['conf'])
                if iv['conf'] == 'CONFLICT': ws2.cell(r, 10, 'Views disagree: ' + ', '.join(iv['seen']))
            first = False
    ws3 = wb.create_sheet('Pipes')
    ws3.append(['Length (ft)', 'Dia (in)', 'Material', 'Slope (%)', 'From', 'To', 'Inv up', 'Inv down', 'Slope from inverts (%)', 'Link', 'Station check', 'Labelled', 'Notes'])
    for p in pipes:
        ws3.append([float(p['len']), int(p['dia']), p['mat'], float(p['slope']) if p['slope'] is not None else '', p.get('up', ''), p.get('down', ''),
                    p.get('up_inv', ''), p.get('down_inv', ''), p.get('implied_slope', ''), p['link'], station_check(p), f"{p['copies']}x", '; '.join(x for x in [p.get('note', ''), 'pipe size not printed at one end' if p.get('size_assumed') else '', ('picked by position on drawing' if p.get('tie_broken_by') == 'position on drawing' else 'drawn position agrees' if p.get('position_ok') else 'drawn position differs: check' if p.get('position_ok') is False else '') if p['link'] == 'inferred' else '', trace_note(p)] if x)])
        fill(ws3.cell(ws3.max_row, 10), p['link']); fill(ws3.cell(ws3.max_row, 1), p['conf'])
    ws4 = wb.create_sheet('Legend')
    for row in [['Source', src], [],
                ['Green', 'Printed the same on 2+ views (checked)'], ['Amber', 'Printed once (not cross-checked)'],
                ['Red / blank', 'Views disagree: value withheld, see Issues'], ['Blue', 'Pipe ends inferred: the only structure pair whose inverts fit the printed length, slope, size and direction'], ['Link = traced', 'No slope printed: the drawn pipe line was followed from the label to a structure at each end, and its length by the scale bar agrees with the printed length'],
                [], ['Cover', 'Cover is measured at the structure: rim - invert - pipe size. Limit is a setting, not a code value.']]:
        ws4.append(row)
    for w in (wb.worksheets):
        for c in w[1]: c.font = Font(bold=True)
        for col in w.columns:
            w.column_dimensions[col[0].column_letter].width = min(70, max(10, max(len(str(c.value or '')) for c in col) + 2))
    wb.save(path)


def write_dashboard(path, doc, structs, pipes, iss, src):
    def pin(where):
        pg, bb = where[0]
        b64 = crop(doc, pg, bb)
        if not b64: return ''
        return f'<img src="data:image/png;base64,{b64}"><div class=cap>page {pg}</div>'
    sev_c = {'HIGH': '#c0392b', 'MEDIUM': '#b9770e', 'LOW': '#7f8c8d'}
    conf_c = {'HIGH': '#1e8449', 'MEDIUM': '#b9770e', 'CONFLICT': '#c0392b', 'MISSING': '#999'}
    by = {}
    for i in iss: by.setdefault(i['severity'], 0); by[i['severity']] += 1
    rows_i = ''.join(f'<tr><td><b style="color:{sev_c[i["severity"]]}">{i["severity"]}</b></td><td>{html.escape(i["kind"])}</td><td>{html.escape(i["where"])}</td><td>{html.escape(i["message"])}</td></tr>' for i in iss)
    cards = ''
    for s in structs:
        f = s['fields']
        inv = ''.join(f'<tr><td>{iv["io"] or ""}</td><td>{iv["dia"] or ""}"</td><td>{iv["dir"] or ""}</td><td style="color:{conf_c[iv["conf"]]};font-weight:600">{iv["value"] or "withheld"}</td></tr>' for iv in s['inverts'])
        cards += (f'<div class=card><h3>{html.escape(s["name"])}</h3><div class=kv>Rim <b style="color:{conf_c[f["rim"]["conf"]]}">{f["rim"]["value"] or "-"}</b> &middot; '
                  f'Sump <b style="color:{conf_c[f["sump"]["conf"]]}">{f["sump"]["value"] or "-"}</b> &middot; labelled {s["copies"]}x</div>'
                  f'<table>{inv}</table>{pin(s["where"])}</div>')
    prow = ''.join(f'<tr><td>{p["len"]}\'</td><td>{p["dia"]}"</td><td>{p["slope"]}%</td><td>{p.get("up","")}</td><td>{p.get("down","")}</td><td>{p.get("implied_slope","")}</td><td>{p["link"]}</td><td>{html.escape(station_check(p))}</td><td>{p["copies"]}x</td></tr>' for p in pipes)
    nh = sum(1 for s in structs for k in ('rim',) if s['fields'][k]['conf'] == 'HIGH') + sum(1 for s in structs for iv in s['inverts'] if iv['conf'] == 'HIGH')
    nall = sum(1 for s in structs if s['fields']['rim']['value'] is not None or s['fields']['rim']['conf'] == 'CONFLICT') + sum(len(s['inverts']) for s in structs)
    page = f'''<!doctype html><meta charset=utf-8><title>Drainage check</title><style>
body{{font:14px system-ui,sans-serif;margin:24px;color:#222;background:#fafafa}} h1{{margin:0 0 4px}} .sub{{color:#666;margin-bottom:18px}}
.tiles{{display:flex;gap:12px;margin:12px 0 20px}} .tile{{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px 16px;min-width:120px}} .tile b{{font-size:24px;display:block}}
table{{border-collapse:collapse;background:#fff;width:100%}} td,th{{border-bottom:1px solid #eee;padding:5px 8px;text-align:left;vertical-align:top}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px}} .card{{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px}}
.card h3{{margin:0 0 4px}} .card img{{width:100%;margin-top:8px;border:1px solid #eee}} .cap{{color:#888;font-size:12px}} .kv{{color:#555;margin-bottom:6px}} h2{{margin-top:28px}}
</style><h1>Drainage check</h1><div class=sub>{html.escape(src)} &middot; read from the drawing labels &middot; every value shows how many views printed it</div>
<div class=tiles><div class=tile><b>{len(structs)}</b>structures</div><div class=tile><b>{len(pipes)}</b>pipes</div>
<div class=tile><b>{nh}/{nall}</b>levels checked on 2+ views</div><div class=tile><b style="color:#c0392b">{by.get("HIGH",0)}</b>high issues</div>
<div class=tile><b style="color:#b9770e">{by.get("MEDIUM",0)}</b>medium issues</div><div class=tile><b>{by.get("LOW",0)}</b>low notes</div></div>
<h2>Issues</h2><table><tr><th>Severity</th><th>Issue</th><th>Where</th><th>Detail</th></tr>{rows_i or "<tr><td colspan=4>None</td></tr>"}</table>
<h2>Pipes</h2><table><tr><th>Length</th><th>Size</th><th>Slope</th><th>From</th><th>To</th><th>Slope from inverts</th><th>Link</th><th>Station check</th><th>Labelled</th></tr>{prow}</table>
<h2>Structures</h2><div class=grid>{cards}</div>
<p class=cap>Green = same value on 2+ views. Amber = printed once. Red "withheld" = views disagree. Pipe ends are inferred from inverts, length, slope, size and direction, only when exactly one pair fits. It reports what the drawing says; an engineer signs off.</p>'''
    open(path, 'w', encoding='utf-8').write(page)


def run(pdf, outdir, min_cover=2.0, pages=None):
    os.makedirs(outdir, exist_ok=True)
    doc, sl, pl = read(pdf, pages)
    add_anchors(doc, sl, pl)
    structs = merge_structures(sl)
    pipes = link_pipes(structs, merge_pipes(pl))
    T.apply_traces(doc, sl, structs, pipes)
    iss = issues(structs, pipes, min_cover)
    src = os.path.basename(pdf)
    json.dump(dict(source=pdf, structures=structs, pipes=pipes, issues=iss), open(os.path.join(outdir, 'result.json'), 'w'), indent=1)
    write_excel(os.path.join(outdir, 'drainage-check.xlsx'), structs, pipes, iss, src)
    write_dashboard(os.path.join(outdir, 'dashboard.html'), doc, structs, pipes, iss, src)
    return structs, pipes, iss


if __name__ == '__main__':
    a = sys.argv[1:]
    mc = float(a[a.index('--min-cover') + 1]) if '--min-cover' in a else 2.0
    pg = [int(x) for x in a[a.index('--pages') + 1].split(',')] if '--pages' in a else None
    s, p, i = run(a[0], a[1], mc, pg)
    print(f"{len(s)} structures, {len(p)} pipes, {sum(1 for x in p if x['link']=='inferred')} pipes linked, "
          f"{len(i)} issues ({sum(1 for x in i if x['severity']=='HIGH')} high)")
    for x in i:
        print(f"  [{x['severity']}] {x['kind']} | {x['where']} | {x['message']}".encode('ascii', 'replace').decode())
