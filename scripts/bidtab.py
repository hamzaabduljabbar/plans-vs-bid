"""Plans vs bid tab: storm pipe and structure quantities.

Reads the plan set with the label reader (callouts.py), totals what the plans show, reads the
bid tab, and puts every storm line side by side:

  MATCH              plans and bid agree (counts exactly; pipe length within 5% or 10 LF)
  CHECK              pipe length off by 5-15%: often payable-length rules or rounding, look at it
  DIFFERENT          count differs, or pipe length off by more than 15%
  MISSING FROM BID   the plans show it, no bid line covers it
  NOT IN PLANS       a bid line the plan labels do not show (may be in details or notes)
  SPEC OK            not provable from drawings; the spec (--spec) defines the pay item and its unit agrees
  NOT CHECKED        removals, paving, traffic control... listed so nothing silently vanishes

Plan pipe length = sum of the printed pipe labels (centre to centre as labelled). Bid length is
usually the payable length and may be rounded up, so small differences are expected and the
tolerance says how small. Existing structures ("EX", "EXISTING") are not counted as new work.

Usage: python scripts/bidtab.py PLANS.pdf BIDTAB.(pdf|xlsx|csv) OUTDIR [--pages 3,4]
"""
import csv, html, json, os, re, sys
import pymupdf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import callouts as C  # noqa: E402
import pipetrace as PT  # noqa: E402
import keyed as K
import hatch as HT  # noqa: E402
import specs as SP  # noqa: E402
import symbols as SY  # noqa: E402
import tables as T  # noqa: E402

UNITS = {'LS', 'EA', 'LF', 'SY', 'SF', 'TON', 'TONS', 'HRS', 'HR', 'CY', 'GAL', 'DAY', 'DAYS', 'MO', 'AC', 'LB', 'VF', 'L.F.', 'EACH',
         'FOOT', 'FEET', 'FT', 'CU YD', 'SQ YD', 'SQ FT', 'L SUM', 'LSUM', 'LUMP SUM', 'CAL DA', 'POUND', 'ACRE', 'UNIT', 'HOUR'}
LINEAR = ('LF', 'L.F', 'FT', 'FOOT', 'FEET')
MATS = {'RCP': 'RCP', 'REINFORCED CONCRETE': 'RCP', 'PVC': 'PVC', 'HDPE': 'HDPE', 'CMP': 'CMP', 'DIP': 'DIP',
        'DUCTILE': 'DIP', 'PP': 'PP', 'POLYPROPYLENE': 'PP', 'VCP': 'VCP', 'CPP': 'CPP', 'SLCPP': 'CPP'}


# ---------- bid tab ----------
def num(s):
    s = s.replace(',', '').replace('$', '').strip()
    if not re.fullmatch(r'-?\d{1,12}(?:\.\d+)?', s):
        return None
    return float(s)


def read_bid(path):
    items = _read_bid(path)
    for i in items:
        # curly quotes / prime marks and lost glyphs (U+FFFD) are inch and foot marks: '8” PVC' is 8" PVC
        d = i.get('desc', '')
        for a, b in (('\u201c', '"'), ('\u201d', '"'), ('\u2033', '"'), ('\u2018', "'"), ('\u2019', "'"), ('\u2032', "'")):
            d = d.replace(a, b)
        i['desc'] = d.replace('\ufffd', '"')
    return items


def _read_bid(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.xlsx', '.xlsm'):
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True)
        found = []
        for ws in wb.worksheets:
            rows = [[('' if c is None else str(c)) for c in r] for r in ws.iter_rows(values_only=True)]
            try:
                its = rows_to_items(rows)
            except ValueError:
                continue
            if its:
                found.append((ws.title, its, ws == wb.active))
        if not found:
            raise ValueError('bid tab: no sheet with a description / quantity / unit header')
        title, items, _ = next((f for f in found if f[2]), found[0])
        if len(found) > 1:
            # several bid sheets (revisions, alternates, bidders): the tool reads one and says so
            others = ', '.join(f[0] for f in found if f[0] != title)
            for it in items:
                it['sheet_note'] = f'workbook has other bid sheets ({others}); read "{title}" only'
        return items
    if ext == '.csv':
        return rows_to_items(list(csv.reader(open(path, encoding='utf-8-sig'))))
    return pdf_to_items(path)


def rows_to_items(rows):
    """Find the header row (item / description / quantity / unit) and read below it."""
    for h, r in enumerate(rows):
        low = [c.strip().lower() for c in r]
        def col(*keys):
            return next((k for k, c in enumerate(low) if any(c.startswith(x) for x in keys)), None)
        d, q, u = col('desc'), col('quan', 'qty', 'est. q', 'est q', 'estimated q'), col('unit')
        if d is not None and q is not None and u is not None:
            i = col('item', 'no', '#')
            out = []
            for r2 in rows[h + 1:]:
                if len(r2) <= max(d, q, u) or not r2[d].strip():
                    continue
                qty = num(r2[q])
                if qty is None:
                    # a storm-looking line whose quantity cell is empty / a formula with no saved
                    # value / text: kept as quantity 0 so the check shows it instead of dropping it
                    if re.search(r'\d+\s*(?:"|”|IN\b)|MANHOLE|INLET|CATCH|\bMH\b|\bCB\b|STORM', r2[d], re.I) and \
                            r2[u].strip().upper().rstrip('.') in UNITS | {'EA', 'EACH', 'LF', 'L.F'}:
                        out.append(dict(item=r2[i].strip() if i is not None else str(len(out) + 1), desc=r2[d].strip(),
                                        qty=0.0, unit=r2[u].strip().upper(), unread=True))
                    continue
                out.append(dict(item=r2[i].strip() if i is not None else str(len(out) + 1), desc=r2[d].strip(),
                                qty=qty, unit=r2[u].strip().upper()))
            return out
    raise ValueError('bid tab: no header row with description / quantity / unit')


def pdf_to_items(path):
    """Bid tab PDFs usually come out one cell per line: item no, description (1+ lines),
    quantity, unit, then prices. An item is: integer, text, number, unit word."""
    import pymupdf
    lines = []
    for page in pymupdf.open(path):
        lines += [l.strip() for l in page.get_text().split('\n') if l.strip()]
    unit_words = {u.rstrip('.') for u in UNITS}
    is_unit = lambda s: s.upper().rstrip('.') in unit_words
    out, k = [], 0
    while k < len(lines) - 3:
        lines[k] = lines[k].rstrip('* ').strip()
        # item numbers: 1, 0016, 110a, IDOT pay codes 55100500 / 550A0050 / X5510010
        if re.fullmatch(r'[A-Z]{0,2}\d[0-9A-Z]{0,9}[a-z]?', lines[k]):
            j = k + 1
            desc = []
            while j < len(lines) and num(lines[j]) is None and not is_unit(lines[j]) and len(desc) < 4:
                desc.append(lines[j]); j += 1
            if desc and j < len(lines) and num(lines[j]) is not None:
                last = desc[-1].rsplit(' ', 1)
                if len(last) == 2 and is_unit(last[1]):
                    # "... ELLIPTICAL RCP CLASS LF" then the quantity
                    desc[-1] = last[0]
                    out.append(dict(item=lines[k], desc=' '.join(desc), qty=num(lines[j]), unit=last[1].upper()))
                    k = j + 1
                    continue
            if desc and j + 1 < len(lines):
                a, b = lines[j], lines[j + 1]
                # either "quantity, unit" or "unit, quantity"
                if num(a) is not None and is_unit(b):
                    out.append(dict(item=lines[k], desc=' '.join(desc), qty=num(a), unit=b.upper()))
                    k = j + 2
                    continue
                if is_unit(a) and num(b) is not None:
                    out.append(dict(item=lines[k], desc=' '.join(desc), qty=num(b), unit=a.upper()))
                    k = j + 2
                    continue
        k += 1
    seen = {}               # a bid tab lists the same items once per bidder page: keep the first
    uniq = []
    for it in out:
        key = (it['item'], it['desc'])
        if key not in seen:
            seen[key] = it; uniq.append(it)
        elif seen[key]['qty'] != it['qty'] or seen[key]['unit'] != it['unit']:
            seen[key]['conflict'] = f"listed again as {it['qty']:g} {it['unit']}"
    return uniq


# ---------- what a line or a label is ----------
def mat_of(text):
    t = text.upper()
    for k, v in MATS.items():
        if re.search(r'\b' + k + r'\b', t):
            return v
    return None


def structure_key(text):
    """'60IN MH 2' / '60" MANHOLE' -> ('MH', '60'); '2X3 CB 3' / '2X3 CATCH BASIN' -> ('CB', '2X3');
    'DBL 2X6 CB' / '2X6 DBL CATCH BASIN' -> ('CB DBL', '2X6')."""
    t = text.upper().replace('”', '"')
    # a standard-drawing type code (Iowa SUDAS SW-401, etc.) is the most exact key there is
    code = re.search(r'\b([A-Z]{1,3}-\d{3}[A-Z]?)\b', t)
    if code and not re.match(r'(ST|P|EX)-', code[1]):
        m = re.search(r'(\d+)\s*(?:"|IN\b|INCH)', t)
        return code[1], m[1] if m else None
    if re.search(r'\bMANHOLE\b|\bMH\d*\b', t):
        kind = 'MH'
    elif re.search(r'COMBO|COMBINATION', t):
        kind = 'COMBO BOX'
    elif re.search(r'CATCH\s*BASIN|\bCB\d*\b', t):
        kind = 'CB'
    elif re.search(r'\bINLET\b|\bDI\b', t):
        kind = 'INLET'
    elif re.search(r'END\s*SEC|FLARED\s*END|FLAR\s*END|\bFES\b', t):
        kind = 'FES'
    elif re.search(r'CLEAN\s*OUT|\bCO\b', t):
        kind = 'CLEANOUT'
    elif re.search(r'JUNCTION|\bJB\b', t):
        kind = 'JUNCTION BOX'
    else:
        return None
    dims = re.search(r"(\d+(?:\.\d+)?)\s*'?\s*X\s*(\d+(?:\.\d+)?)", t)
    # a size says it all (a 2X6 CB is the double one); 'DBL' only matters with no size
    if not dims and re.search(r'\bDBL\b|DOUBLE', t):
        kind += ' DBL'
    if dims:
        size = f'{dims[1]}X{dims[2]}'
    else:
        m = re.search(r'(\d+)\s*(?:"|IN\b|INCH)', t)
        size = m[1] if m else None
        if size is None and kind == 'FES':
            # DOT style "PRC FLAR END SEC 12": the size is the last number
            mt = re.search(r'\b(\d{1,3})\s*$', t)
            size = mt[1] if mt else None
    return kind, size


def classify_bid(it):
    d, u = it['desc'].upper(), it['unit'].upper().rstrip('.')
    if re.search(r'\bREMOVE|\bABANDON|\bDEMO(?!B)|\bREM\b|\bRMVL\b', d):
        return 'removal'
    # water, sewer, gas and adjustments of existing structures are not new storm work
    if re.search(r'\bWATER\b|C-?900|\bS?DR-?\s?\d|SEWER|SANITARY|\bGAS\b|\bLOWER\b|\bRAISE\b|\bADJUST|\bCOLLAR|DUCTILE|\bDIP?\b|'
                 r'\bSSMH|\bSS\b|HYDRANT|FIRELINE|VALVE|\bMETER|SERVICE|LATERAL|AIR\s*VAC|AIR RELEASE', d) and 'STORM' not in d:
        return 'other'
    # pipe bedding / backfill / aggregate is not pipe, whatever sizes it mentions ("3/8\" MINUS ... PIPE BEDDING")
    if re.search(r'BEDDING|BACKFILL|\bSAND\b|BORROW|GRAVEL|\bROCK\b|AGGREGATE|PIT RUN|ROADBASE|\bMINUS\b', d):
        return 'other'
    m = re.search(r'(?<![/\d.])(\d+)\s*(?:"|”|IN\b|INCH)\s*(?:X\s*(\d+)\s*(?:"|”)\s*)?(?:DIA\.?\s*)?(?:[\w()".\-/]+\s+){0,4}?(RCP|PVC|HDPE|CMP|DIP|PIPE|PP|VCP|CPP|SLCPP|CULVERT|REINFORCED)', d)
    # DOT abbreviations with the size as the last number and no inch mark:
    # "STORM SEW CL A 2  15", "P CUL CL A 1  12" (Illinois DOT pay items)
    if not m and u in LINEAR and '"' not in d:
        mi = re.search(r'(STORM\s*SEW\w*|\bP(?:IPE)?\s*CUL\w*|CULVERT).*?\b(\d{1,3})\s*$', d)
        if mi and 4 <= int(mi[2]) <= 144:
            return ('pipe', [mi[2]], mat_of(d), None)
    if not m and u in LINEAR and re.search(r'STORM\s*SEWER|STORM\s*DRAIN|SUBDRAIN|UNDERDRAIN|CULVERT', d):
        # "Storm Sewer, Trenched, 12"" puts the size last; subdrain is its own item
        m2 = re.search(r'(\d+)\s*(?:"|”|IN\b|INCH)', d)
        if m2:
            sub = bool(re.search(r'SUBDRAIN|UNDERDRAIN', d))
            return ('pipe', [m2[1] + (' subdrain' if sub else '')], mat_of(d), None)
    if m and u in LINEAR:
        # elliptical: 29"x 45" (36" EQUIVALENT) -> sizes 29, 45, 36
        sizes = list(dict.fromkeys([x for x in (m[1], m[2]) if x] + re.findall(r'(\d+)\s*"\s*EQUIV', d)))
        if re.search(r'SUBDRAIN|UNDERDRAIN|PERFORATED', d):
            sizes = [z + ' subdrain' for z in sizes]
        cls = re.search(r'\bCLASS\s*[IVX\d]+|\bCL\s*[IVX\d]+', d)
        return ('pipe', sizes, mat_of(d), C.class_no(cls[0]) if cls else None)
    if u in ('EA', 'EACH'):
        k = structure_key(d)
        if k:
            return ('structure',) + k
    return 'other'


# ---------- plans ----------
def plan_quantities(structs, pipes, measured=()):
    s_count, s_evid = {}, {}
    for s in structs:
        if s.get('existing') or re.search(r'^(EX\b|EX\.)|EXIST|\bMODIFY\b|\bABANDON', s['name'], re.I):
            continue
        k = structure_key(s['name'])
        if not k:
            continue
        s_count[k] = s_count.get(k, 0) + 1
        s_evid.setdefault(k, []).append(s)
    p_len, p_evid = {}, {}
    for p in pipes:
        if p.get('existing'):
            continue
        k = p['dia'] + (' subdrain' if p.get('subdrain') else '')
        p_len[k] = p_len.get(k, 0.0) + float(p['len'])
        p_evid.setdefault(k, []).append(p)
    for e in measured:
        # only adds a size the labels already have nothing for, or extra runs of it
        p_len[e['dia']] = p_len.get(e['dia'], 0.0) + float(e['len'])
        p_evid.setdefault(e['dia'], []).append(e)
    return s_count, s_evid, p_len, p_evid


DEFAULT_CLASS = [
    re.compile(r'(?:RCP|CONCRETE\s+PIPE)\s*,?\s*CLASS\s*([IVX]+|\d)\s*(?:MIN(?:IMUM)?|OR\s+(?:BETTER|HIGHER|STRONGER))', re.I),
    re.compile(r'CLASS\s*([IVX]+|\d)\s+(?:RCP\s+)?(?:MIN(?:IMUM)?\b|UNLESS\s+(?:OTHERWISE\s+)?(?:NOTED|SHOWN|SPECIFIED))', re.I),
    re.compile(r'ALL\s+(?:STORM\s+)?(?:SEWER\s+|DRAIN\s+)?(?:PIPE|RCP)[^.]{0,40}?\bCLASS\s*([IVX]+|\d)\b', re.I),
]


def plan_default_class(doc, pages=None):
    """The class the general notes give to every RCP not labelled otherwise ('RCP CLASS 3
    MINIMUM', 'CLASS III UNLESS NOTED'). None when no note says, or notes disagree."""
    found = set()
    for pi, pg in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        t = re.sub(r'\s+', ' ', pg.get_text())
        for rx in DEFAULT_CLASS:
            for m in rx.finditer(t):
                floor = bool(re.search(r'MIN|BETTER|HIGHER|STRONGER', m[0], re.I))
                found.add(C.class_no('CLASS ' + m[1]) + ('+' if floor else ''))
    return found.pop() if len(found) == 1 else None


def pipe_label(key):
    d, _, kind = key.partition(' ')
    return f'{d}" {kind or "pipe"}'


# ---------- compare ----------
REMOVE_NOTE = re.compile(r"REMOVE(?:\s+AND\s+REPLACE)?\s+(\d+(?:\.\d+)?)\s*L\.?\s?F\.?\s+OF\s+[^\"”]*?(\d+)\s*(?:\"|”)", re.I)


def plan_removals(doc, pages=None):
    """Pipe removal notes on the plan sheets: {size: (total LF, [evidence])}."""
    out, seen = {}, {}
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for b in page.get_text('blocks'):
            flat = re.sub(r'\s+', ' ', b[4])
            if flat in seen:
                # identical note on another sheet (match-line overlap, plan + detail): once, flagged
                if seen[flat] is not None and seen[flat]['where'][0][0] != pi + 1:
                    seen[flat].setdefault('also_on', []).append(pi + 1)
                continue
            seen[flat] = None
            for m in REMOVE_NOTE.finditer(flat):
                L, dia = float(m[1]), m[2]
                tot, ev = out.get(dia, (0.0, []))
                e = dict(len=m[1], dia=dia, where=[(pi + 1, [round(v, 1) for v in b[:4]])], note=m[0],
                         text=flat[m.start():m.end() + 25])   # + what follows the size ("18\" CMP")
                ev.append(e)
                seen[flat] = e
                out[dia] = (tot + L, ev)
    return out


# asphalt / base bid in TONS or CY: convert to the area it covers, at the thickness the bid or the
# plans print, and compare with the asphalt the bid removes. Densities are stated assumptions.
TON_MAT = [('asphalt', r'\bHMA\b|ASPHALT|T.?\s?PATCH', 110.0 / 9),     # lb per SF per inch (110 lb/SY/in)
           ('base', r'ROAD\s?BASE|UTBC|BASE COURSE', 135.0 / 12)]     # 135 pcf compacted
THICK = re.compile(r'(?<![\d.])(\d{1,2}(?:\.\d)?)\s*(?:"|IN\b|INCH(?:ES)?)\s*(?:THICK|THK)', re.I)


def _thick(text, mat):
    """inches of this material printed in text: '8" THICK', or '3" HMA/8" UTBC' style."""
    t = text.upper()
    m = THICK.search(t)
    if m:
        return float(m[1])
    for z, name in re.findall(r'(\d{1,2}(?:\.\d)?)\s*"\s*(HMA|ASPHALT|UTBC|ROAD\s?BASE)', t):
        if (mat == 'asphalt') == (name in ('HMA', 'ASPHALT')):
            return float(z)
    return None


def _section(item):
    # multi-schedule bid tabs number 101.. / 201.. / 301..: each schedule is its own area of work
    m = re.match(r'^(\d)\d\d[a-z]?$', str(item).strip(), re.I)
    return m[1] if m else ''


def tonnage_checks(bid, utility=(), sections=None):
    removed = {}
    for it in bid:
        if re.search(r'\bREMOVE|\bDEMO', it['desc'], re.I) and re.search(r'ASPHALT|HMA|PAVEMENT', it['desc'], re.I) \
                and not re.search(r'CONCRETE', it['desc'], re.I):
            u = it['unit'].upper()
            removed[_section(it['item'])] = removed.get(_section(it['item']), 0.0) + it['qty'] * (9 if u.startswith(('SY', 'SQ Y', 'SQYD')) else 1 if u.startswith(('SF', 'SQ F', 'SQFT')) else 0)
    notes = [u[0] for u in utility if u[3] == 'keyed']
    rows = []
    for it in bid:
        if it['class'] not in ('other', 'removal'):
            continue
        u = it['unit'].upper().rstrip('S. ')
        if u not in ('TON', 'CY', 'CU YD', 'CU. YD'):
            continue
        mat = next(((n, d) for n, rx, d in TON_MAT if re.search(rx, it['desc'], re.I)), None)
        if not mat or re.search(r'\bREMOVE|\bDEMO', it['desc'], re.I):
            continue
        name, dens = mat
        # base bid by volume next to surface lines that print their own base depth ('3" HMA/8" UTBC', SF):
        # those lines already say how much base the job needs
        layered = [(j, _thick(j['desc'], 'base')) for j in bid if j is not it and _section(j['item']) == _section(it['item'])
                   and j['unit'].upper().startswith(('SF', 'SQ F')) and re.search(r'"\s*(?:UTBC|ROAD\s?BASE)', j['desc'], re.I)]
        layered = [(j, t) for j, t in layered if t]
        if name == 'base' and layered:
            cy = sum(j['qty'] * t / 12 / 27 for j, t in layered)
            need = cy if u != 'TON' else cy * 27 * dens * 12 / 2000
            r = it['qty'] / need
            src_txt = ' + '.join(f"item {j['item']} {j['qty']:g} SF at {t:g}\"" for j, t in layered)
            it['class'] = 'tonnage-checked'
            rows.append(dict(kind='tonnage', what=it['desc'], items=[it], bid=it['qty'], plan=round(need), unit=it['unit'],
                             status='CHECK', severity='LOW' if 0.8 <= r <= 1.5 else 'MEDIUM',
                             why=f'the surface lines need about {need:,.0f} {u.lower()} of base ({src_txt}) vs bid {it["qty"]:g} '
                                 f'(ratio {r:.2f})' + ('' if 0.8 <= r <= 1.5 else ': ask what the extra base is for' if r > 1.5
                                                      else ': less base than the surface lines need'), evidence=[]))
            continue
        t, src = _thick(it['desc'], name), 'bid line'
        if t is None:
            for n in notes:
                if re.search(dict((a, b) for a, b, _ in TON_MAT)[name], n, re.I) and _thick(n, name):
                    t, src = _thick(n, name), f'plan note "{n[:50]}"'
                    break
        if t is None and sections and str(it['item']).upper() in sections:
            t, how = SP.thickness(sections[str(it['item']).upper()], sections)
            if t:
                src = f'spec section for item {it["item"]}: {how}'
        it['class'] = 'tonnage-checked'
        if t is None:
            rows.append(dict(kind='tonnage', what=it['desc'], items=[it], bid=it['qty'], plan=None, unit=it['unit'],
                             status='CHECK', severity='MEDIUM',
                             why=f'{name} bid by {u.lower()} but neither the bid line, a plan note nor the spec gives a thickness: '
                                 f'cannot convert to an area', evidence=[]))
            continue
        sf = it['qty'] * 2000 / (dens * t) if u == 'TON' else it['qty'] * 27 * 12 / t
        why = f'{it["qty"]:g} {u.lower()} at {t:g}" thick ({src}) covers about {sf:,.0f} SF ({sf / 9:,.0f} SY)'
        why += ' [assumes HMA 110 lb/SY per inch]' if name == 'asphalt' and u == 'TON' else \
               ' [assumes base 135 pcf compacted]' if u == 'TON' else ''
        sev = 'LOW'
        rem = removed.get(_section(it['item']), 0.0)
        if re.search(r'\bTEMP', it['desc'], re.I):
            why += '; temporary patch: only part of the trench, not compared with the area removed'
        elif rem:
            removed_sf = rem
            r = sf / removed_sf
            why += f'; the bid removes {removed_sf:,.0f} SF of asphalt in this schedule (ratio {r:.2f})'
            if r > 1.8 or r < 0.5:
                sev = 'MEDIUM'
                why += ': far apart, ask what the extra area is for' if r > 1.8 else ': much less than the area removed'
            else:
                why += ': consistent with the area removed'
        rows.append(dict(kind='tonnage', what=it['desc'], items=[it], bid=it['qty'], plan=round(sf), unit='SF (implied)',
                         status='CHECK', severity=sev, why=why, evidence=[]))
    return rows


STOP = set('THE AND OF TO PER WITH FOR IN AT ON A AN OR BY STD DWG DETAIL OGDEN CITY STANDARD STANDARDS INSTALL '
           'NEW FURNISH TYPE EA LF SF SY THICK'.split())


SYN = [(r'TACTILE|TRUNCATED DOMES?|DETECTABLE WARNING', 'DETECTABLE'), (r'\bGRAY\b', 'GREY'), (r'\bHMA\b', 'ASPHALT'),
       (r'T-?\s?PATCH|"T"\s*PATCH', 'TPATCH'), (r'\bSERVICE LINE\b|\bLATERAL\b', 'SERVICE'), (r'\bC&G\b', 'CURB'),
       (r'\bR\s?[&/]\s?R\b', 'REMOVE REPLACE'), (r'\bSSMH\b', 'SEWER MANHOLE'), (r'\bBOLLARDS\b', 'BOLLARD')]


def _words(t):
    t = t.upper()
    for rx, w in SYN:
        t = re.sub(rx, w, t)
    return {w for w in re.findall(r'[A-Z]{3,}', t) if w not in STOP}


def plan_only_notes(bid, rows, utility=(), sections=None):
    """keyed notes on the plans that no bid line was matched to, and that no bid line even shares
    most of its words with: the 'did we capture every item' side. Always CHECK: a note can be paid
    under another line, a lump sum, or be incidental."""
    used = set()
    for r in rows:
        for e in r.get('evidence') or []:
            m = re.match(r'note \S+ - (.*)', e.get('name', ''))
            if m:
                used.add(m[1][:40])
    bid_words = [_words(i['desc']) for i in bid]
    out = []
    for text, count, ev, src, _ in utility:
        if src != 'keyed' or text[:40] in used:
            continue
        if re.search(r'\bEXIST(?:ING)?\b(?!.*\b(?:REMOVE|ADJUST|RAISE|LOWER|CONNECT|RELOCATE|REPLACE)\b)|\bPROTECT|\bCONTRACTOR\b|\bSEE\b|'
                     r'\bBY OTHERS\b|\bTRACER|\bTHRUST|\bNOT USED\b|\bMATCH\b|\bLIMITS?\b|\bNOTE\b', text, re.I):
            continue
        w = _words(text)
        if not w:
            continue
        # covered when a bid line shares most of the shorter description's words (2+ words, or its only one)
        if any(len(w & b) >= min(2, len(b), len(w)) and len(w & b) / min(len(w), len(b)) >= 0.6 for b in bid_words if b):
            continue
        inc = SP.included_in(text, sections) if sections else None
        if inc:
            continue                      # the spec says another pay item's price includes this work
        out.append(dict(kind='plan-only', what=f'plan note: {text[:70]}', items=[], bid=None, plan=count, unit='bubbles',
                        status='CHECK', severity='MEDIUM',
                        why=f'the plans mark this {count} time(s) and no bid line matches it: confirm it is paid under another '
                            f'item, a lump sum, or is incidental - otherwise it is missing from the bid',
                        evidence=[dict(name=f'note {e[1]} - {text[:40]}', where=[(e[0], e[2])]) for e in ev]))
    return out


def _sta(t):
    m = re.match(r'(\d+)\+(\d{2}(?:\.\d+)?)$', t)
    return int(m[1]) * 100 + float(m[2]) if m else None


def station_spans(doc, pages=None):
    """Length of a main from its stationing: the fitting callouts ('STA 0+03.38 8\" GATE VALVE ...') on
    the alignment run from the first to the last station. Only used when the sheets form ONE alignment
    (the 'STA: a-b' ranges in the sheet titles do not overlap); off-alignment callouts (OFFSET) are
    skipped. Returns {dia: dict(span, lo, hi, pages, n)}."""
    ranges, calls = [], {}
    for pi, pg in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for b in pg.get_text('blocks'):
            t = re.sub(r'\s+', ' ', b[4]).strip().upper()
            m = re.search(r'\bSTA(?:TION)?:?\s*(\d+\+\d{2}(?:\.\d+)?)\s*-\s*(\d+\+\d{2}(?:\.\d+)?)', t)
            if m:
                ranges.append((_sta(m[1]), _sta(m[2]), pi + 1))
                continue
            m = re.match(r'STA\.?:?\s*(\d+\+\d{2}(?:\.\d+)?)\s+(.*)', t)
            if not m or re.search(r'OFFSET|\bOFF\b|\bLT\b|\bRT\b', m[2]):
                continue
            z = re.search(r'(?<![\d.])(\d{1,2})\s*["\u201d]', m[2])
            if z and re.search(r'VALVE|TEE|BEND|CROSS|REDUCER|PLUG|CAP|COUPL|SLEEVE|CONNECT', m[2]):
                calls.setdefault(z[1], []).append((_sta(m[1]), pi + 1))
    if len(ranges) < 1:
        return {}
    rs = sorted(set((a, b) for a, b, _ in ranges))
    if any(rs[i + 1][0] < rs[i][1] - 0.5 for i in range(len(rs) - 1)):
        return {}                    # stations restart: several alignments, a span means nothing
    out = {}
    for d, cs in calls.items():
        if len(cs) < 2:
            continue
        lo, hi = min(c[0] for c in cs), max(c[0] for c in cs)
        out[d] = dict(span=hi - lo, lo=lo, hi=hi, pages=sorted({c[1] for c in cs}), n=len(cs))
    return out


def fmt_sta(v):
    return f'{int(v // 100)}+{v % 100:05.2f}'


def _keynote_for(it, utility, profile=None, used=()):
    """the keyed note this bid line IS: the same words (a keynote list that repeats the bid item
    names), or the note the user mapped it to in their style profile. ((note), from_profile)"""
    want = (profile or {}).get('map', {}).get(str(it['item'])) or (profile or {}).get('map', {}).get(it['desc'])
    keyed = [u for u in utility if u[3] == 'keyed']
    if want:
        hit = next((u for u in keyed if u[0] == want), None)
        if hit:
            return hit, True
    norm = lambda t: set(re.findall(r'[A-Z0-9#]{2,}', re.sub(r'\bSQ\s*YD\b', 'SY', t.upper()))) - {'INSTALL', 'FURNISH', 'AND', 'NEW'}
    a = norm(it['desc'])
    best = None
    for u in keyed:
        if u[0][:40] in used and sum(1 for v in keyed if v[0][:40] == u[0][:40]) == 1:
            continue                  # a note another bid line already matched is not reused automatically
        b = norm(u[0])
        if a and b and len(a & b) / len(a | b) >= 0.8 and (best is None or len(a & b) > len(norm(best[0]) & a)):
            best = u
    return (best, False) if best else None


def compare(bid, structs, pipes, removals=None, measured=(), partial_pages=None, suspect=None, shape_notes=(), default_class=None, suspect_s=None, utility=(), unlabeled=None, spans=None, areas=None, sections=None, profile=None):
    s_count, s_evid, p_len, p_evid = plan_quantities(structs, pipes, measured)
    rows, used_s, used_p = [], set(), set()
    by_pipe, by_struct = {}, {}
    for it in bid:
        c = classify_bid(it)
        it['class'] = c if isinstance(c, str) else c[0]
        if isinstance(c, tuple) and c[0] == 'pipe':
            # elliptical / equivalent pipes carry several sizes: use the one the plans label
            key = next((z for z in c[1] if z in p_len), c[1][0])
            it['pipe_class'] = c[3]
            if len(c[1]) > 1:
                it['sizes'] = c[1]
            by_pipe.setdefault(key, []).append((it, c[2]))
        elif isinstance(c, tuple) and c[0] == 'structure':
            by_struct.setdefault((c[1], c[2]), []).append(it)
    # pipes by size: all bid lines of one size together (class 3 + class 5 = one plan total)
    for dia, items in by_pipe.items():
        bq = sum(i['qty'] for i, _ in items)
        pq = p_len.get(dia)
        ev = p_evid.get(dia, [])
        bmats = {m for _, m in items if m}
        pmats = {mat_of(p['mat'] or '') for p in ev} - {None}
        note = ' + '.join(f"item {i['item']} {i['qty']:g} LF" for i, _ in items) if len(items) > 1 else ''
        if pq is None:
            st, sev = 'NOT IN PLANS', 'MEDIUM'
            why = f'no {dia}" pipe label on the plan sheets read (may be on details, or labelled another way)'
        else:
            used_p.add(dia)
            diff = pq - bq
            rel = abs(diff) / max(bq, 1)
            meas = sum(float(p['len']) for p in ev if p.get('measured'))
            has_meas = any(p.get('measured') for p in ev)
            if abs(diff) <= max(0.05 * bq, 10):
                st, sev = 'MATCH', ''
            elif rel <= (0.20 if meas else 0.15):
                # lengths scaled off the drawing are less exact than printed ones: a gap up to
                # 20% is a CHECK, not a DIFFERENT, when part of the plan total was measured
                st, sev = 'CHECK', 'MEDIUM'
            else:
                st, sev = 'DIFFERENT', 'HIGH'
            why = f'plans {pq:.2f} LF from {len(ev)} pipe labels vs bid {bq:g} LF ({diff:+.2f} LF, {rel * 100:.1f}%)'
            if has_meas and st == 'MATCH':
                # blind test on real sets (Peoria): measured runs came out a median 20% long,
                # some far worse. A measured length can raise a question, never settle one.
                st, sev = 'CHECK', 'MEDIUM'
            if has_meas:
                why += (f'; {meas:.1f} LF of this was MEASURED from drawn lines with the scale bar '
                        f'({sum(1 for p in ev if p.get("measured"))} run(s) labelled with size only) - check those runs')
            # pipe ends of this size at new structures vs ends the labelled pipes account for
            ends = sum(1 for x in structs if not re.search(r'^(EX\b|EX\.)|EXIST', x['name'], re.I)
                       for iv in x.get('inverts', []) if iv['dia'] == dia)
            # (tried Dec 11: using this count to block a MATCH flagged Peoria's exact 453 = 453 and
            # 1100 N's 30" line - inverts repeat across views, so the count is only a hint on lines
            # that are already off)
            if st != 'MATCH':
                if ends > 2 * len(ev) or (ends > len(ev) and diff < 0):
                    why += (f'; new structures show {ends} connections of {dia}" pipe but only {len(ev)} pipe labels: '
                            f'an unlabelled run (no length printed) may explain the difference')
            # class split, when both sides give it. A label with no class gets the class a
            # general note in the plans states ("RCP CLASS 3 MINIMUM"). With no such note the
            # split cannot be confirmed from the plans: the bid is never used to fill it in.
            bcls = {i['pipe_class'] for i, _ in items if i.get('pipe_class')}
            if len(bcls) > 1 and any(p.get('cls') for p in ev):
                unclassed = sum(float(p['len']) for p in ev if not p.get('cls'))
                main = default_class
                if main and main.endswith('+'):
                    # a floor, not a class: the bid's main class fits it when at or above the floor
                    bmain = max(bcls, key=lambda x: sum(i['qty'] for i, _ in items if i.get('pipe_class') == x))
                    main = bmain if bmain.isdigit() and int(bmain) >= int(main[:-1]) else None
                if main is None and unclassed:
                    main = max(bcls, key=lambda x: sum(i['qty'] for i, _ in items if i.get('pipe_class') == x))
                    if st == 'MATCH':
                        st, sev = 'CHECK', 'MEDIUM'
                    why += (f'; {unclassed:.2f} LF has no class on its label and no general note states the default '
                            f'class: split below assumes class {main} (the bid\'s main class) - confirm in the specs')
                parts = []
                for cl in sorted(bcls):
                    bq_c = sum(i['qty'] for i, _ in items if i.get('pipe_class') == cl)
                    pq_c = sum(float(p['len']) for p in ev if (p.get('cls') or main) == cl)
                    ok = abs(pq_c - bq_c) <= max(0.05 * bq_c, 10)
                    parts.append(f'class {cl}: plans {pq_c:.2f} vs bid {bq_c:g}' + ('' if ok else ' (OFF)'))
                    if not ok and st == 'MATCH':
                        st, sev = 'CHECK', 'MEDIUM'
                why += '; ' + ', '.join(parts)
            if any(i.get('sizes') for i, _ in items):
                why += '; bid sizes ' + '/'.join(next(i['sizes'] for i, _ in items if i.get('sizes'))) + f'", plans label it {dia}"'
            if bmats and pmats and not (bmats & pmats):
                why += f'; material differs: plans {"/".join(sorted(pmats))}, bid {"/".join(sorted(bmats))}'
                sev = sev or 'MEDIUM'; st = 'CHECK' if st == 'MATCH' else st
        if pq is not None:
            flags = []
            # 5: classes - any explicit plan class the bid does not carry
            bcls_all = {i.get('pipe_class') for i, _ in items} - {None}
            pcls_all = {p.get('cls') for p in ev} - {None}
            if default_class and any(not p.get('cls') for p in ev):
                if default_class.endswith('+'):
                    # "RCP CLASS 3 MINIMUM": any bid class at or above the floor is fine
                    low = [c for c in bcls_all if c.isdigit() and int(c) < int(default_class[:-1])]
                    if low:
                        flags.append(f'plan notes require class {default_class[:-1]} minimum, bid class {"/".join(sorted(low))}')
                else:
                    pcls_all.add(default_class)
            if bcls_all and pcls_all and pcls_all - bcls_all:
                flags.append(f'plans give class {"/".join(sorted(pcls_all))}, bid class {"/".join(sorted(bcls_all))}')
            # 7/8: materials - every plan material must be in the bid, unknown ones checked,
            # and with more than one material the split must agree too
            raw = {(p.get('mat') or '').strip().upper() for p in ev} - {''}
            unknown = {r for r in raw if mat_of(r) is None and not re.search(r'PIPE|STORM|SEWER|CULVERT', r)}
            if unknown and bmats:
                flags.append(f'plan material {"/".join(sorted(unknown))} not recognised: compare with bid {"/".join(sorted(bmats))}')
            if bmats and pmats and pmats - bmats:
                flags.append(f'plans also show {"/".join(sorted(pmats - bmats))}, not in the bid lines')
            if len(pmats | bmats) > 1 and bmats and pmats:
                for mt in sorted(pmats | bmats):
                    pq_m = sum(float(p['len']) for p in ev if mat_of(p.get('mat') or '') == mt)
                    bq_m = sum(i['qty'] for i, m in items if m == mt)
                    if abs(pq_m - bq_m) > max(0.05 * max(bq_m, pq_m), 10):
                        flags.append(f'{mt}: plans {pq_m:.0f} LF vs bid {bq_m:g} LF')
            # 9: elliptical / multi-size bid line: the plans must show the other axis too
            for i, _ in items:
                if i.get('sizes'):
                    others = [z for z in i['sizes'] if z != dia]
                    txt = ' '.join((p.get('raw') or '') + ' ' + (p.get('mat') or '') for p in ev).upper()
                    # a plan note naming every size of the bid line ("36\" EQUIV (29\"X45\") ELLIPTICAL")
                    noted = any(all(re.search(r'(?<!\d)' + z + r'\s*(?:"|”|IN)', n) for z in i['sizes']) for n in shape_notes)
                    if not noted and not any(re.search(r'(?<!\d)' + z + r'\s*(?:"|”|IN)', txt) for z in others):
                        flags.append(f'bid line {i["item"]} is {"/".join(i["sizes"])}"; plans only show {dia}" - check the shape')
            # 17/18: bid quantity conflicts or invalid quantities
            for i, _ in items:
                if i.get('conflict'):
                    flags.append(f'bid item {i["item"]} {i["conflict"]}')
                if i['qty'] <= 0:
                    flags.append(f'bid item {i["item"]} has quantity {i["qty"]:g}' + (' (cell could not be read)' if i.get('unread') else ''))
                if i.get('sheet_note'):
                    flags.append(i['sheet_note'])
            # 2: the same no-slope length printed twice without a pipe number: one pipe or two?
            ns = [p['len'] for p in ev if p.get('slope') is None and not p.get('pid') and not p.get('measured')]
            dup = sorted({L for L in ns if ns.count(L) > 1})
            if dup:
                flags.append(f'{"/".join(dup)} LF printed more than once with no pipe number: counted as separate pipes - '
                             f'check they are not the same pipe shown twice')
            # 1: one merged label printed 3+ times on ONE sheet (plan + profile = 2) and not tied
            # to a single structure pair: these may be several pipes with the same numbers
            for p in ev:
                pages = [w[0] for w in p.get('where', [])]
                most = max((pages.count(x) for x in set(pages)), default=0)
                if most > 2 and p.get('link') != 'inferred':
                    flags.append(f'{p["len"]}\' of {dia}" is printed {most} times on one sheet and is not tied to one '
                                 f'structure pair: counted once - it may be {most // 2} or more separate pipes')
            # 14: table rows that disagree with another copy, or a non-round size / unit
            for p in ev:
                if p.get('conflict'):
                    flags.append(f'pipe table: {p["conflict"]}')
            # 20: size-only labels of this size the tool could not measure, beyond the printed labels
            if suspect and dia in suspect:
                flags.append(suspect[dia])
            if flags:
                if st == 'MATCH':
                    st, sev = 'CHECK', 'MEDIUM'
                why += '; ' + '; '.join(flags)
        rows.append(dict(kind='pipe', what=pipe_label(dia), items=[i for i, _ in items], bid=bq, plan=pq, unit='LF',
                         status=st, severity=sev, why=why + (f' [{note}]' if note else ''), evidence=ev))
    for k, items in by_struct.items():
        bq = sum(i['qty'] for i in items)
        pq = s_count.get(k)
        if pq is None:
            # bid size may be written differently ("60 IN" vs none): try kind-only when unique
            alt = [k2 for k2 in s_count if k2[0] == k[0] and k2 not in used_s]
            if k[1] is None and len(alt) == 1:
                k = alt[0]; pq = s_count[k]
        ev = s_evid.get(k, [])
        if pq is None:
            st, sev, why = 'NOT IN PLANS', 'MEDIUM', 'no structure label of this type and size on the plan sheets read'
        else:
            reused = k in used_s
            used_s.add(k)
            st, sev = ('MATCH', '') if pq == bq else ('DIFFERENT', 'HIGH')
            why = f'plans {pq} ({", ".join(s["name"] for s in ev)}) vs bid {bq:g}'
            flags = []
            if reused:
                flags.append('these plan structures were already matched to another bid line (two bid lines, one plan group)')
            # 12: copies of one name that disagree on rim or station may be two structures
            for s in ev:
                f = s.get('fields', {})
                bad = [n for n in ('rim', 'station') if f.get(n, {}).get('conf') == 'CONFLICT']
                if bad:
                    flags.append(f'{s["name"]}: its copies disagree on {" and ".join(bad)} - may be two structures with one name')
                if s.get('conflict'):
                    flags.append(f'structure table: {s["conflict"]}')
            if suspect_s and k in suspect_s:
                flags.append(suspect_s[k])
            for i in items:
                if i.get('conflict'):
                    flags.append(f'bid item {i["item"]} {i["conflict"]}')
                if i['qty'] <= 0:
                    flags.append(f'bid item {i["item"]} quantity {i["qty"]:g}' + (' (cell could not be read)' if i.get('unread') else ''))
            if flags:
                st, sev = ('CHECK', 'MEDIUM') if st == 'MATCH' else (st, sev)
                why += '; ' + '; '.join(flags)
        rows.append(dict(kind='structure', what=' '.join(x for x in (k[1], k[0]) if x), items=items, bid=bq, plan=pq,
                         unit='EA', status=st, severity=sev, why=why, evidence=ev))
    # in the plans, no bid line
    for k, n in s_count.items():
        if k not in used_s:
            ev = s_evid[k]
            rows.append(dict(kind='structure', what=' '.join(x for x in (k[1], k[0]) if x), items=[], bid=None, plan=n,
                             unit='EA', status='MISSING FROM BID', severity='HIGH',
                             why=f'plans show {n} ({", ".join(s["name"] for s in ev)}); no bid line for this type/size', evidence=ev))
    for dia, L in p_len.items():
        if dia not in used_p:
            rows.append(dict(kind='pipe', what=pipe_label(dia), items=[], bid=None, plan=L, unit='LF',
                             status='MISSING FROM BID', severity='HIGH',
                             why=f'plans show {L:.2f} LF of {dia}" pipe in {len(p_evid[dia])} labels; no bid line for this size',
                             evidence=p_evid[dia]))
    # pipe removals: checkable when the plan labels state them ("REMOVE 40 L.F. OF 12" CMP")
    rem_bid = {}
    if removals:
        for it in bid:
            if it['class'] == 'removal' and it['unit'].upper().rstrip('.') in LINEAR:
                d = it['desc'].upper()
                if re.search(r'STORM|PIPE|SEWER|CULVERT|RCP|CMP|PVC|HDPE', d):
                    m = re.search(r'(\d+)\s*(?:"|”|IN\b|INCH)', d) or re.search(r'\b(\d{1,3})\s*$', d)
                    if m:
                        rem_bid.setdefault(m[1], []).append(it)
                        it['class'] = 'removal-checked'
        for dia in sorted(set(rem_bid) | set(removals), key=lambda x: int(x)):
            items = rem_bid.get(dia, [])
            bq = sum(i['qty'] for i in items) if items else None
            pq, ev = removals.get(dia, (None, []))
            if bq is None:
                st, sev, why = 'MISSING FROM BID', 'HIGH', f'plans say remove {pq:g} LF of {dia}" pipe; no removal bid line for this size'
            elif pq is None:
                st, sev, why = 'NOT IN PLANS', 'MEDIUM', f'no "REMOVE ... {dia}"" note on the plan sheets read'
            else:
                diff = pq - bq
                st, sev = ('MATCH', '') if abs(diff) <= max(0.05 * bq, 10) else \
                          ('CHECK', 'MEDIUM') if abs(diff) / bq <= 0.15 else ('DIFFERENT', 'HIGH')
                why = f'plans say remove {pq:g} LF in {len(ev)} notes vs bid {bq:g} LF ({diff:+g} LF)'
                flags = []
                pm = {mat_of(e.get('text') or e['note']) for e in ev} - {None}
                bm = {mat_of(i['desc']) for i in items} - {None}
                if pm and bm and pm != bm:
                    flags.append(f'material: plan notes say {"/".join(sorted(pm))}, bid says {"/".join(sorted(bm))}')
                for e in ev:
                    if e.get('also_on'):
                        flags.append(f'the same note is printed on sheets {e["where"][0][0]} and {",".join(map(str, e["also_on"]))}: '
                                     f'counted once - check it is one pipe')
                for i in items:
                    if re.search(r'REPLAC|RELAY|AND\s+INSTALL', i['desc'], re.I):
                        flags.append(f'bid item {i["item"]} also includes new pipe: only the removal part is checked here')
                if flags:
                    st, sev = ('CHECK', 'MEDIUM') if st == 'MATCH' else (st, sev)
                    why += '; ' + '; '.join(flags)
            rows.append(dict(kind='removal', what=f'remove {dia}" pipe', items=items, bid=bq, plan=pq, unit='LF',
                             status=st, severity=sev, why=why, evidence=ev))
    # water / sewer / other EA items: keyed-note bubbles and station-tagged fitting callouts
    for it in bid:
        if it['class'] not in ('other', 'removal'):
            continue
        u = it['unit'].upper().rstrip('.')
        # paving / concrete / surface lines with quantity tags on keyed bubbles
        shits, su = K.match_surface_line(it['desc'], it['unit'], utility) if utility else ([], None)
        if shits and su in ('SF', 'SY', 'LF', 'CY'):
            pq, off = K.surface_qty(shits, su)
            bq = it['qty']
            untagged = sum(h[4]['untagged'] for h in shits)
            tags = [f'{q:g} {uu}' for h in shits for q, uu, _ in h[4]['tags']]
            meas = sum((areas or {}).get(h[0], {}).get('sf', 0) for h in shits)
            npieces = sum(len((areas or {}).get(h[0], {}).get('pieces', [])) for h in shits)
            meas_u = meas / 9 if su == 'SY' else meas
            if not pq and untagged and not off and meas and su in ('SF', 'SY'):
                # no quantity printed, but the shaded areas the bubbles point at are drawn objects: measured
                d = meas_u - bq
                rel = abs(d) / max(bq, 1)
                sc = next(iter((areas or {}).get(shits[0][0], {}).get('scale', 0) for _ in [0]), 0)
                rows.append(dict(kind='surface', what=it['desc'], items=[it], bid=bq, plan=round(meas_u), unit=su,
                                 status='CHECK', severity='LOW' if rel <= 0.10 else 'MEDIUM' if rel <= 0.25 else 'HIGH',
                                 why=f'measured {meas_u:,.0f} {su} from {npieces} shaded area(s) the note "{shits[0][0]}" points at '
                                     f'(scale from {" + ".join(sorted(set().union(*[(areas or {}).get(h[0], {}).get("src", set()) for h in shits])))}) '
                                     f'vs bid {bq:g} {su} ({d:+,.0f}, {rel:.0%}); '
                                     f'a measurement, not a printed quantity'
                                     + ('' if npieces >= sum(h[1] for h in shits) else
                                        f'; only {npieces} of {sum(h[1] for h in shits)} bubbles lead to a measurable area'),
                                 evidence=[dict(name=f'note {e[1]} - {shits[0][0][:40]}', where=[(e[0], e[2])]) for h in shits for e in h[2]]))
                it['class'] = 'surface-checked'
                continue
            if not pq and untagged and not off:
                # located on the plans, no quantity printed: say so (a hatched area to measure)
                n = sum(h[1] for h in shits)
                rows.append(dict(kind='surface', what=it['desc'], items=[it], bid=it['qty'], plan=None, unit=su,
                                 status='CHECK', severity='MEDIUM',
                                 why=f'the plans mark it ({n} bubble(s) of keyed note "{shits[0][0]}") but print no quantity: '
                                     f'measure the hatched area / length on the plan',
                                 evidence=[dict(name=f'note {e[1]} - {shits[0][0][:40]}', where=[(e[0], e[2])]) for h in shits for e in h[2]]))
                it['class'] = 'surface-checked'
                continue
            if pq or untagged:
                diff = pq - bq
                rel = abs(diff) / max(bq, 1)
                st, sev = ('MATCH', '') if abs(diff) <= max(0.05 * bq, 1) else \
                          ('CHECK', 'MEDIUM') if rel <= 0.15 else ('DIFFERENT', 'HIGH')
                why = (f'plans {pq:g} {su} from quantity tags on keyed note "{shits[0][0]}"'
                       + (f' ({" + ".join(tags[:8])}{" ..." if len(tags) > 8 else ""})' if tags else '') + f' vs bid {bq:g} {su}')
                flags = []
                if untagged:
                    flags.append(f'{untagged} bubble(s) of this note carry no quantity: the tagged total is incomplete')
                if off:
                    flags.append(f'tags in another unit not added: {", ".join(off[:4])}')
                qs = [q for h in shits for q, uu, _ in h[4]['tags'] if uu == su]
                dups = sorted({q for q in qs if qs.count(q) > 1 and q >= 100})
                if dups:
                    flags.append(f'{"/".join(f"{q:g}" for q in dups)} {su} is tagged more than once (the same area in two views?): '
                                 f'counted once the total is {pq - sum(q * (qs.count(q) - 1) for q in dups):g}')
                big = [t for h in shits for t in h[4].get('dup_tags', [])]
                if big:
                    flags.append(f'{"/".join(f"{q:g}" for q, _, _ in big)} {big[0][1]} is printed twice on sheet {big[0][2]} '
                                 f'(the work crosses two views): counted once')
                if sum(h[4]['ambiguous'] for h in shits):
                    flags.append('some tags sit almost as close to another note\'s bubble')
                if flags:
                    # incomplete / ambiguous evidence never proves a MATCH, and never proves a DIFFERENT either
                    st, sev = 'CHECK', 'MEDIUM'
                    why += '; ' + '; '.join(flags)
                if meas and su in ('SF', 'SY'):
                    why += f'; measured from {npieces} shaded area(s): {meas_u:,.0f} {su}'
                ev = [dict(name=f'note {e[1]} - {shits[0][0][:40]}', where=[(e[0], e[2])]) for h in shits for e in h[2]]
                rows.append(dict(kind='surface', what=it['desc'], items=[it], bid=bq, plan=pq, unit=su, status=st,
                                 severity=sev, why=why, evidence=ev))
                it['class'] = 'surface-checked'
                continue
        # keynote lists that repeat the bid item names (or a mapping the user gave): only where the
        # existing matchers find nothing, so sets they already read are unchanged
        used_notes = {re.match(r'note \S+ - (.*)', e.get('name', ''))[1][:40] for r in rows for e in (r.get('evidence') or [])
                      if re.match(r'note \S+ - (.*)', e.get('name', ''))}
        kn = _keynote_for(it, utility, profile, used_notes) if utility and not (
            (u in ('EA', 'EACH') and K.match_bid_line(it['desc'], utility)) or K.match_pipe_line(it['desc'], utility)) else None
        if kn and u in ('EA', 'EACH'):
            text, cnt, ev, _, info = kn[0]
            sym = (info or {}).get('symbols')
            bq = it['qty']
            how = f' (you mapped this bid line to it)' if kn[1] else ''
            why = f'{cnt} tag(s) of keynote "{text[:50]}"{how}'
            if sym:
                why += f'; {sym[0]} legend symbol(s) on sheet {", ".join(map(str, sym[1]))}'
            if cnt == bq or (sym and sym[0] == bq):
                st, sev = 'MATCH', ''
                why += f' vs bid {bq:g}'
                if sym and cnt != bq:
                    why += ': the symbols agree; the tags point at groups'
                if sym and sym[0] != bq:
                    st, sev = 'CHECK', 'MEDIUM'
                    why += ': tags agree but the symbol count does not (existing items drawn with the same symbol?)'
            else:
                st, sev = ('DIFFERENT', 'HIGH') if sym and sym[0] == cnt and not kn[1] else ('CHECK', 'MEDIUM')
                why += f' vs bid {bq:g}'
                if st == 'CHECK':
                    why += (': one tag may point at several items - count them on the sheet' if cnt < bq else
                            f': the plans tag it {cnt:g} times, the bid has {bq:g}' +
                            (' - check the mapping you gave is the same item' if kn[1] else ''))
            rows.append(dict(kind='utility', what=it['desc'], items=[it], bid=bq, plan=sym[0] if sym else cnt, unit='EA',
                             status=st, severity=sev, why=why,
                             evidence=[dict(name=f'note {e[1]} - {text[:40]}', where=[(e[0], e[2])]) for e in ev]))
            it['class'] = 'utility-checked'
            continue
        if kn and u not in ('LS', 'LUMP', 'L SUM') and (kn[1] or not (u in ('LF', 'FOOT') and re.search(r'\d+"', it['desc']))):
            text, cnt, ev, _, info = kn[0]
            rows.append(dict(kind='utility', what=it['desc'], items=[it], bid=it['qty'], plan=None, unit=it['unit'],
                             status='CHECK', severity='MEDIUM',
                             why=f'the plans mark it with {cnt} tag(s) of keynote "{text[:50]}" but print no quantity: measure it on the plan',
                             evidence=[dict(name=f'note {e[1]} - {text[:40]}', where=[(e[0], e[2])]) for e in ev]))
            it['class'] = 'utility-checked'
            continue
        if u in ('EA', 'EACH') and utility:
            hits = K.match_bid_line(it['desc'], utility)
            if not hits:
                continue
            def ea(h):
                info = h[4]
                if info and info.get('tagged') == h[1] and info.get('qty', {}).get('EA'):
                    return info['qty']['EA']
                return h[1]
            pq = sum(ea(h) for h in hits)
            bq = it['qty']
            src = '; '.join(f'{h[1]} from ' + ('station callouts' if h[3] == 'fitting' else f'keyed note "{h[0]}"') for h in hits)
            st, sev = ('MATCH', '') if pq == bq and bq > 0 else ('DIFFERENT', 'HIGH')
            why = f'plans {pq} ({src}) vs bid {bq:g}'
            if st == 'DIFFERENT' and pq < bq and any((h[4] or {}).get('plain') for h in hits):
                # keynote tags are a minimum: one tag can point at several items
                st, sev = 'CHECK', 'MEDIUM'
                why += ': keynote tags can each point at several items - count them on the sheet'
            near = sum((h[4] or {}).get('near_dups', 0) for h in hits if h[3] == 'keyed')
            if near and not any((h[4] or {}).get('tagged') for h in hits):
                once = pq - near
                if st == 'DIFFERENT' and once == bq:
                    st, sev = 'CHECK', 'MEDIUM'
                    why += f'; {near} bubble(s) sit right next to another of the same note - if each pair is one item bubbled twice, plans show {once:g}, as the bid does'
                elif st == 'DIFFERENT':
                    why += f'; {near} bubble(s) sit right next to another of the same note (counted as {once:g} if each pair is one item)'
            more = sum((h[4] or {}).get('more_bubbles', 0) for h in hits)
            if more:
                st, sev = ('CHECK', 'MEDIUM') if st == 'MATCH' else (st, sev)
                why += f'; keyed-note bubbles show {more} of these: some may have a bubble but no station callout'
            if st == 'DIFFERENT' and re.search(r'\b6"\s*GATE VALVE|\b6" VALVE', it['desc'], re.I) and pq > bq:
                hyd = sum(b['qty'] for b in bid if re.search(r'HYDRANT', b['desc'], re.I) and K.signature(b['desc'])[0] == {'new'})
                if hyd and pq - bq == hyd:
                    st, sev = 'CHECK', 'MEDIUM'
                    why += (f'; the difference ({pq - bq:g}) equals the new hydrants in the bid: the 6" valve on each hydrant '
                            f'tee is usually paid inside the hydrant assembly - confirm with the spec')
            if st != 'MATCH':
                why += '; open the crops: a bubble drawn as linework or hidden under other text is not counted'
            if it.get('conflict') or it.get('unread'):
                st, sev = ('CHECK', 'MEDIUM') if st == 'MATCH' else (st, sev)
                why += '; bid quantity conflicting or unreadable'
            ev = [dict(name=f'{"STA " + e[1] if h[3] == "fitting" else "note " + e[1]} - {h[0][:40]}', where=[(e[0], e[2])])
                  for h in hits for e in h[2]]
            rows.append(dict(kind='utility', what=it['desc'], items=[it], bid=bq, plan=pq, unit='EA', status=st,
                             severity=sev, why=why, evidence=ev))
            it['class'] = 'utility-checked'
        elif u in LINEAR and re.search(r'WATER|C-?900|DIP|DUCTILE|SEWER|SANITARY|SDR|PVC|HDPE|LATERAL|SERVICE|PIPE', it['desc'], re.I):
            bq = it['qty']
            hits = K.match_pipe_line(it['desc'], utility)
            if hits:
                pq = sum(h[4]['qty']['LF'] for h in hits)
                tags = [t for h in hits for t in h[4]['tags'] if t[1] == 'LF']
                untagged = sum(h[4]['untagged'] for h in hits)
                amb = sum(h[4]['ambiguous'] for h in hits)
                diff = pq - bq
                st, sev = ('MATCH', '') if abs(diff) <= max(0.05 * bq, 10) else \
                          ('CHECK', 'MEDIUM') if abs(diff) / max(bq, 1) <= 0.15 else ('DIFFERENT', 'HIGH')
                why = (f'plans {pq:g} LF from quantity tags on keyed note "{hits[0][0]}" '
                       f'({" + ".join(f"{t[0]:g}" for t in tags)}) vs bid {bq:g} LF ({diff:+g} LF)')
                flags = []
                qs = [t[0] for t in tags]
                # two short laterals of 30 lf are normal; the same LONG run tagged twice is the
                # one run shown in two views (Lincoln Ave: 640 lf in the plan and in the inset)
                dups = sorted({q for q in qs if qs.count(q) > 1 and q >= 100})
                if dups:
                    once = pq - sum(q * (qs.count(q) - 1) for q in dups)
                    flags.append(f'{"/".join(f"{q:g}" for q in dups)} LF is tagged more than once (the same run shown in two views?): '
                                 f'counted once the total is {once:g} LF')
                if untagged:
                    flags.append(f'{untagged} bubble(s) of this note have no length tag')
                if amb:
                    flags.append(f'{amb} length tag(s) sit almost as close to another note\'s bubble')
                if flags:
                    st, sev = ('CHECK', 'MEDIUM') if st in ('MATCH', 'DIFFERENT') else (st, sev)
                    why += '; ' + '; '.join(flags)
                ev = [dict(name=f'note {e[1]} - {hits[0][0][:40]}', where=[(e[0], e[2])]) for h in hits for e in h[2]]
                rows.append(dict(kind='utility', what=it['desc'], items=[it], bid=bq, plan=pq, unit='LF', status=st,
                                 severity=sev, why=why, evidence=ev))
                it['class'] = 'utility-checked'
                continue
            # printed pipe labels of this size that no storm bid line used ("8\" SDR-35" vs "45.85' of 8\" PVC")
            z = re.findall(r'(\d{1,2})\s*(?:"|”|IN\b)', it['desc'])
            if z and z[0] in p_len and (z[0] not in used_p or any(r['kind'] == 'pipe' and r['status'] == 'MISSING FROM BID'
                                                                 and r['what'] == pipe_label(z[0]) for r in rows)):
                dia = z[0]
                # this bid line claims the plan size the storm pass reported as missing from the bid
                rows[:] = [r for r in rows if not (r['kind'] == 'pipe' and r['status'] == 'MISSING FROM BID' and r['what'] == pipe_label(dia))]
                pq, ev = p_len[dia], p_evid[dia]
                bm, pm = mat_of(it['desc']), {mat_of(p.get('mat') or '') for p in ev} - {None}
                diff = pq - bq
                st, sev = ('MATCH', '') if abs(diff) <= max(0.05 * bq, 10) else \
                          ('CHECK', 'MEDIUM') if abs(diff) / max(bq, 1) <= 0.15 else ('DIFFERENT', 'HIGH')
                why = f'plans {pq:.2f} LF from {len(ev)} pipe labels vs bid {bq:g} LF ({diff:+.2f} LF)'
                if bm and pm and bm not in pm:
                    st, sev = ('CHECK', 'MEDIUM') if st == 'MATCH' else (st, sev)
                    why += f'; material: plans {"/".join(sorted(pm))}, bid {bm}'
                if (unlabeled or {}).get(dia):
                    # a sheet names this size but prints no length: the plan total cannot be complete
                    st, sev = ('CHECK', 'MEDIUM') if st in ('MATCH', 'DIFFERENT') else (st, sev)
                    why += f'; sheet(s) {", ".join(map(str, unlabeled[dia]))} show {dia}" pipe with no run length printed'
                    sp = (spans or {}).get(dia)
                    if sp and sp['span'] >= pq - max(0.02 * pq, 5):
                        # the stationing covers the whole alignment, labelled sheets or not
                        pq = round(sp['span'], 2)
                        diff = pq - bq
                        ok = abs(diff) <= max(0.02 * bq, 10)
                        st, sev = ('MATCH', '') if ok else \
                                  ('CHECK', 'MEDIUM') if abs(diff) / max(bq, 1) <= 0.15 else ('DIFFERENT', 'HIGH')
                        why += (f'; the alignment stations run {fmt_sta(sp["lo"])} to {fmt_sta(sp["hi"])} on sheets '
                                f'{", ".join(map(str, sp["pages"]))} ({sp["n"]} fitting callouts) = {pq:.2f} LF of {dia}" main vs bid '
                                f'{bq:g} LF ({diff:+.2f}); side branches off the alignment are not in this span')
                    else:
                        why += ': measure those runs before trusting the total'
                used_p.add(dia)
                rows.append(dict(kind='utility', what=it['desc'], items=[it], bid=bq, plan=pq, unit='LF', status=st,
                                 severity=sev, why=why, evidence=ev))
                it['class'] = 'utility-checked'
                continue
            z = set(z)
            fam = K.pipe_sig(it['desc'])[1]
            drawn = [h for h in utility if h[3] == 'keyed' and z & set(re.findall(r'(\d{1,2})\s*"', h[0]))
                     and K.pipe_sig(h[0])[1] == fam and fam
                     and re.search(r'MAIN|PIPE|SEWER|\bLINE\b|LATERAL|SERVICE', h[0], re.I)
                     and not re.search(r'REMOVE|ABANDON|CUT|CONNECT|METER', h[0], re.I)
                     and (not re.search(r'LATERAL|SERVICE', h[0], re.I)) == (not re.search(r'LATERAL|SERVICE', it['desc'], re.I))]
            if drawn:
                n_drawn = sum(h[1] for h in drawn)
                per = (f'; {n_drawn} drawn, so the bid allows {it["qty"] / n_drawn:.0f} LF each: check that against a typical run'
                       if re.search(r'LATERAL|SERVICE', it['desc'], re.I) and n_drawn else '')
                rows.append(dict(kind='utility', what=it['desc'], items=[it], bid=it['qty'], plan=None, unit='LF',
                                 status='CHECK', severity='MEDIUM',
                                 why=f'the plans draw it (keyed note "{drawn[0][0]}") but print no length: measure it on the plan' + per,
                                 evidence=[dict(name=f'note {e[1]} - {drawn[0][0][:40]}', where=[(e[0], e[2])]) for e in drawn[0][2]]))
                it['class'] = 'utility-checked'
    # a storm-classified line the storm reader found nothing for ("CLEANOUT", "12\" PIPE"):
    # try the keyed notes before saying NOT IN PLANS
    for r in rows:
        if r['status'] == 'NOT IN PLANS' and r['kind'] in ('structure', 'pipe') and len(r['items']) == 1 and utility:
            it = r['items'][0]
            hits = K.match_bid_line(it['desc'], utility) if r['kind'] == 'structure' else K.match_pipe_line(it['desc'], utility)
            if not hits:
                continue
            if r['kind'] == 'structure':
                pq = sum((h[4]['qty']['EA'] if h[4] and h[4]['tagged'] == h[1] and h[4]['qty'].get('EA') else h[1]) for h in hits)
                ok = pq == it['qty']
                r.update(plan=pq, status='MATCH' if ok else 'DIFFERENT', severity='' if ok else 'HIGH',
                         why=f'plans {pq} from keyed note "{hits[0][0]}" vs bid {it["qty"]:g}')
                if not ok and pq < it['qty'] and any((h[4] or {}).get('plain') for h in hits):
                    r.update(status='CHECK', severity='MEDIUM',
                             why=r['why'] + ': keynote tags can each point at several items - count them on the sheet')
            else:
                pq = sum(h[4]['qty']['LF'] for h in hits)
                d = pq - it['qty']
                st = 'MATCH' if abs(d) <= max(0.05 * it['qty'], 10) else 'CHECK' if abs(d) / max(it['qty'], 1) <= 0.15 else 'DIFFERENT'
                r.update(plan=pq, status=st, severity={'MATCH': '', 'CHECK': 'MEDIUM'}.get(st, 'HIGH'),
                         why=f'plans {pq:g} LF from quantity tags on keyed note "{hits[0][0]}" vs bid {it["qty"]:g} LF ({d:+g} LF)')
            r['evidence'] = [dict(name=f'note {e[1]} - {h[0][:40]}', where=[(e[0], e[2])]) for h in hits for e in h[2]]
    rows.extend(tonnage_checks(bid, utility, sections))
    rows.extend(plan_only_notes(bid, rows, utility, sections))
    spec = {id(r['item']): r for r in SP.check(bid, sections)} if sections else {}
    for it in bid:
        if it['class'] in ('removal', 'other'):
            sr = spec.get(id(it))
            if sr:
                # the drawings cannot prove it; the spec can say the pay item exists and its unit agrees
                rows.append(dict(kind='spec', what=it['desc'], items=[it], bid=it['qty'], plan=None, unit=it['unit'],
                                 status=sr['status'], severity=sr['severity'], why=sr['why'], evidence=[]))
                continue
            rows.append(dict(kind=it['class'], what=it['desc'], items=[it], bid=it['qty'], plan=None, unit=it['unit'],
                             status='NOT CHECKED', severity='',
                             why='removal: plans give notes, not quantities' if it['class'] == 'removal' else 'not a storm pipe or structure line',
                             evidence=[]))
    # every checked line: a spec that measures it in another unit, or has no section for it, is a finding too
    for r in rows:
        if r['kind'] == 'spec':
            continue
        for it in r['items']:
            sr = spec.get(id(it))
            if sr and sr['status'] != 'SPEC OK':
                r['why'] += f'; spec: {sr["why"]}'
                if r['status'] == 'MATCH':
                    r['status'], r['severity'] = 'CHECK', 'MEDIUM'
    order = {'DIFFERENT': 0, 'MISSING FROM BID': 1, 'CHECK': 2, 'NOT IN PLANS': 3, 'MATCH': 4, 'SPEC OK': 5, 'NOT CHECKED': 6}
    return sorted(rows, key=lambda r: (order[r['status']], r['kind'], r['what']))


# ---------- output ----------
COL = {'MATCH': 'C6EFCE', 'CHECK': 'FFEB9C', 'DIFFERENT': 'FFC7CE', 'MISSING FROM BID': 'FFC7CE', 'NOT IN PLANS': 'FFEB9C', 'SPEC OK': 'DDEBF7', 'NOT CHECKED': 'EDEDED'}


def write_excel(path, rows, src_plans, src_bid):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = 'Bid check'
    ws.append([f'Plans vs bid tab - plans: {src_plans} - bid: {src_bid}'])
    ws['A1'].font = Font(bold=True, size=13)
    ws.append(['Status', 'Bid item(s)', 'What', 'Bid qty', 'Plan qty', 'Unit', 'Why', 'Plan evidence (sheet)'])
    for c in ws[2]:
        c.font = Font(bold=True)
    for r in rows:
        ev = '; '.join((f"{e['name']} p{e['where'][0][0]}" if 'name' in e else f"{e['len']}' p{e['where'][0][0]}") for e in r['evidence'])
        ws.append([r['status'], ', '.join(i['item'] for i in r['items']), r['what'], r['bid'],
                   round(r['plan'], 2) if isinstance(r['plan'], float) else r['plan'], r['unit'], r['why'], ev])
        ws.cell(ws.max_row, 1).fill = PatternFill('solid', fgColor=COL[r['status']])
    for col, w in zip('ABCDEFGH', (18, 11, 40, 9, 9, 6, 70, 60)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=3):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical='top')
    lg = wb.create_sheet('Legend')
    for r in [['Status', 'Meaning'],
              ['MATCH', 'Plans and bid agree. Counts exactly; pipe length within 5% or 10 LF (bid length is usually payable length, rounded)'],
              ['CHECK', 'Pipe length 5-15% apart, or material differs. Often payable-length or rounding; look at it'],
              ['DIFFERENT', 'Count differs, or pipe length more than 15% apart'],
              ['MISSING FROM BID', 'The plans show it and no bid line covers it'],
              ['NOT IN PLANS', 'A bid line the plan labels do not show. May be in details, notes or another sheet'],
              ['SPEC OK', 'Not provable from drawings (lump sums, hours, testing): the spec defines the pay item and its unit agrees'],
              ['NOT CHECKED', 'Removals, paving, traffic control etc. Listed so nothing silently drops out'],
              ['', 'Plan pipe length = sum of printed pipe labels. Existing (EX) structures are not counted as new work.']]:
        lg.append(r)
    lg.column_dimensions['A'].width = 18; lg.column_dimensions['B'].width = 110
    wb.save(path)


DASH_STATUS = [  # (status, label, tone, icon)
    ('DIFFERENT', 'Different', 'bad', 'x'), ('MISSING FROM BID', 'Missing from bid', 'bad', 'x'),
    ('CHECK', 'Check', 'warn', 'alert'), ('NOT IN PLANS', 'Not in plans', 'warn', 'alert'),
    ('MATCH', 'Match', 'ok', 'check'), ('SPEC OK', 'Spec OK', 'spec', 'doc'), ('NOT CHECKED', 'Not checked', 'none', 'dash')]

# Lucide-style 24px stroke icons (SVG, never emoji or text symbols)
ICON = {
    'x': '<circle cx="12" cy="12" r="9"/><path d="m15 9-6 6M9 9l6 6"/>',
    'alert': '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4M12 17h.01"/>',
    'check': '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.5 2.5 4.5-5"/>',
    'doc': '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    'dash': '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
    'search': '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    'sheet': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M8 4v16"/>',
    'plan': '<path d="M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3Z"/><path d="M9 3v15M15 6v15"/>'}


def _svg(name, size=16):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICON[name]}</svg>')


def _bid_row(bdoc, item):
    """crop of this bid line in the bid tab PDF (its description, full width of the row), or None."""
    if bdoc is None:
        return None
    desc = re.sub(r'\s+', ' ', item.get('desc', '')).strip()
    for n in (40, 24, 14):
        key = desc[:n].strip()
        if len(key) < 6:
            continue
        for pg in bdoc:
            hits = pg.search_for(key)
            if not hits:
                continue
            # several rows can share a description: prefer the one with this item number on its line
            pick = hits[0]
            for h in hits:
                band = pymupdf.Rect(pg.rect.x0, h.y0 - 2, pg.rect.x1, h.y1 + 2)
                if any(re.fullmatch(re.escape(str(item.get('item'))), w[4]) for w in pg.get_text('words', clip=band)):
                    pick = h
                    break
            # the row's own words: item number through the unit (not every bidder's price column)
            band = pymupdf.Rect(pg.rect.x0, pick.y0 - 2, pg.rect.x1, pick.y1 + 2)
            ws = sorted(pg.get_text('words', clip=band), key=lambda w: w[0])
            unit = str(item.get('unit', '')).upper().split()[0] if item.get('unit') else ''
            x0 = min([w[0] for w in ws] + [pick.x0]) - 8
            ux = [w[2] for w in ws if unit and w[4].upper().startswith(unit[:2])]
            q = item.get('qty')
            qx = [w[2] for w in ws if q is not None and re.fullmatch(r'\d[\d,]*(?:\.\d+)?', w[4])
                  and abs(float(w[4].replace(',', '')) - float(q)) < 1e-6]
            x1 = max((ux[:1] or [max(w[2] for w in ws)]) + qx[:1]) + 10      # through the unit AND the quantity
            h = pick.height
            r = pymupdf.Rect(x0, pick.y0 - 1.6 * h, x1, pick.y1 + 1.6 * h) & pg.rect
            hl = pymupdf.Rect(x0, pick.y0 - 2, x1, pick.y1 + 2)
            pix = None
            tmp = pymupdf.open()
            tmp.insert_pdf(bdoc, from_page=pg.number, to_page=pg.number)
            tp = tmp[0]
            tp.draw_rect(hl, color=None, fill=(0.98, 0.75, 0.14), fill_opacity=0.28, overlay=True)
            pix = tp.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=r)
            import base64
            return pg.number + 1, base64.b64encode(pix.tobytes('jpeg', jpg_quality=80)).decode()
    return None


def write_dashboard(path, doc, rows, src_plans, src_bid, cov=None, bidfile=None):
    """List-and-detail bid check (ui-ux-pro-max: data-dense dashboard, blue structure, amber highlight,
    red only for errors, Fira Sans + Fira Code numbers). Each line shows BOTH sides: the bid tab row as
    printed and the drawing crops behind the plan quantity."""
    esc = html.escape
    meta = {k: (l, t, ic) for k, l, t, ic in DASH_STATUS}
    bdoc = None
    if bidfile and bidfile.lower().endswith('.pdf'):
        try:
            bdoc = pymupdf.open(bidfile)
        except Exception:
            bdoc = None

    def num(v):
        if v is None:
            return '&mdash;'
        if isinstance(v, (int, float)):
            v = float(v)
            return f'{v:,.0f}' if v == int(v) else f'{v:,.2f}'.rstrip('0').rstrip('.')
        return esc(str(v))

    def crops(r, n=6):
        out = []
        for e in (r.get('evidence') or [])[:n]:
            try:
                pg, bb = e['where'][0]
                b64 = C.crop(doc, pg, bb, fmt='JPEG')
            except Exception:
                continue
            if b64:
                cap = e.get('name') or f"{e.get('len', '')}' of {e.get('dia', '')}\""
                out.append(f'<figure><button class=zoom aria-label="Enlarge sheet {pg}"><img loading=lazy src="data:image/jpeg;base64,{b64}" alt="Drawing, sheet {pg}"></button>'
                           f'<figcaption><span class=tag>Sheet {pg}</span>{esc(str(cap))}</figcaption></figure>')
        return ''.join(out)

    cnt = {}
    for r in rows:
        cnt[r['status']] = cnt.get(r['status'], 0) + 1
    cov = cov or {}
    tot = max(cov.get('lines', 0), 1)
    title = os.path.splitext(src_plans)[0].replace('-', ' ').replace('_', ' ')
    bidname = src_bid.split('|')[0].strip()
    pct = round(100 * cov.get('drawings', 0) / tot)

    kpis = ''.join(
        f'<button class="kpi {t if cnt.get(k) else "zero"}" data-f="{esc(k)}" aria-pressed=false>'
        f'<span class=ki>{_svg(ic, 18)}</span><span class=kl>{l}</span><span class=kv>{cnt.get(k, 0)}</span></button>'
        for k, l, t, ic in DASH_STATUS if k in ('DIFFERENT', 'MISSING FROM BID', 'CHECK', 'MATCH', 'SPEC OK') or cnt.get(k))

    lis, dets = '', ''
    for i, r in enumerate(rows):
        l, t, ic = meta[r['status']]
        its = ', '.join(f"#{esc(str(x['item']))}" for x in r['items'])
        dv = None
        if isinstance(r.get('bid'), (int, float)) and isinstance(r.get('plan'), (int, float)) and r['plan'] != r['bid']:
            dv = float(r['plan']) - float(r['bid'])
        chip = f'<span class="chip {t}">{"+" if dv > 0 else "&minus;"}{num(abs(dv))}</span>' if dv is not None else '<span></span>'
        lis += (f'<li><button class="row {t}" data-i={i} data-s="{esc(r["status"])}" data-t="{esc((r["what"] + " " + its).lower())}">'
                f'<span class="ri {t}">{_svg(ic)}</span><span class=rn><b>{esc(r["what"])}</b><small>{its or "plan only"}</small></span>'
                f'<span class=rq><i>{num(r.get("bid"))}</i>{_svg("dash", 0)}<i class=arrow>&rarr;</i><i>{num(r.get("plan"))}</i><u>{esc(r["unit"])}</u></span>{chip}</button></li>')
        # the two sides
        bid_side = ''
        for x in r['items'][:2]:
            row = _bid_row(bdoc, x)
            if row:
                bid_side += (f'<figure class=bidrow><button class=zoom aria-label="Enlarge bid tab line"><img src="data:image/jpeg;base64,{row[1]}" alt="Bid tab line {esc(str(x["item"]))}"></button>'
                             f'<figcaption><span class=tag>Bid tab p{row[0]}</span>item {esc(str(x["item"]))}</figcaption></figure>')
            else:
                bid_side += (f'<div class=bidtext><span class=tag>Bid tab</span><b>#{esc(str(x["item"]))}</b> {esc(x["desc"])}'
                             f'<span class=bq>{num(x.get("qty"))} {esc(x.get("unit", ""))}</span></div>')
        if not r['items']:
            bid_side = '<div class=empty-side>No bid line covers this. It appears only on the drawings.</div>'
        dwg = crops(r) if r['status'] != 'NOT CHECKED' else ''
        if not dwg:
            dwg = ('<div class=empty-side>Nothing on the drawings to compare. ' +
                   ('The contract defines this pay item.' if r['status'] == 'SPEC OK' else 'Listed so it is not missed.') + '</div>')
        pctd = f' ({dv / r["bid"]:+.0%})' if dv is not None and r.get('bid') else ''
        dets += (f'<section class=det data-i={i} hidden aria-live=polite>'
                 f'<div class=dhead><span class="badge {t}">{_svg(ic, 14)}{l}</span><span class=its>{its}</span></div>'
                 f'<h2>{esc(r["what"])}</h2>'
                 f'<div class=cmp><div><span>Bid tab</span><b>{num(r.get("bid"))}</b></div>'
                 f'<div class=vs>vs</div><div><span>Drawings</span><b>{num(r.get("plan"))}</b></div>'
                 f'<div class=unit><span>Unit</span><b>{esc(r["unit"])}</b></div>'
                 + (f'<div class="diff {t}"><span>Difference</span><b>{"+" if dv > 0 else "&minus;"}{num(abs(dv))}{pctd}</b></div>' if dv is not None else '')
                 + f'</div><p class=why>{esc(r["why"])}</p>'
                 f'<h3>{_svg("sheet", 15)}What the bid tab says</h3><div class=bidside>{bid_side}</div>'
                 f'<h3>{_svg("plan", 15)}What the drawings show</h3><div class=gal>{dwg}</div></section>')

    page = f"""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Bid check &middot; {esc(title)}</title>
<link rel=preconnect href="https://fonts.googleapis.com"><link rel=preconnect href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500;600&family=Fira+Sans:wght@400;500;600;700&display=swap" rel=stylesheet>
<style>
:root{{color-scheme:light dark;
--primary:light-dark(#1E40AF,#93B4FF);--secondary:light-dark(#3B82F6,#60A5FA);--accent:light-dark(#B45309,#FBBF24);
--bg:light-dark(#F8FAFC,#0B1220);--card:light-dark(#FFFFFF,#111A2E);--fg:light-dark(#0F1E4A,#E6ECFA);--fg2:light-dark(#334155,#B8C3DA);
--muted:light-dark(#E9EEF6,#1A2540);--mfg:light-dark(#475569,#94A3B8);--border:light-dark(#DBE4F0,#24314F);
--bad:light-dark(#DC2626,#F87171);--bad-bg:light-dark(#FEF2F2,#2A1418);--warn:light-dark(#B45309,#FBBF24);--warn-bg:light-dark(#FFFBEB,#2A2210);
--ok:light-dark(#475569,#94A3B8);--spec:light-dark(#1E40AF,#93B4FF);--spec-bg:light-dark(#EFF4FF,#16224A);
--num:"Fira Code",ui-monospace,Consolas,monospace}}
*{{box-sizing:border-box}}[hidden]{{display:none!important}}html,body{{height:100%}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 "Fira Sans",system-ui,"Segoe UI",sans-serif;display:flex;flex-direction:column}}
button{{font:inherit;color:inherit;cursor:pointer}}:focus-visible{{outline:2px solid var(--secondary);outline-offset:2px;border-radius:8px}}
.bar{{background:var(--primary);color:#fff;padding:14px 28px;display:flex;align-items:center;gap:18px}}
@media (prefers-color-scheme:dark){{.bar{{background:#0F1B3D}}}}
.bar h1{{margin:0;font-size:18px;font-weight:600;text-transform:capitalize}}.bar .src{{opacity:.75;font-size:13px}}
.covw{{margin-left:auto;display:flex;align-items:center;gap:14px;font-size:13.5px}}
.covw b{{font-family:var(--num);font-weight:600}}
.ring{{--p:{pct};width:44px;height:44px;border-radius:50%;background:conic-gradient(#fff calc(var(--p)*1%),rgb(255 255 255/.22) 0);display:grid;place-items:center}}
.ring span{{width:34px;height:34px;border-radius:50%;background:var(--primary);display:grid;place-items:center;font:600 11px var(--num)}}
@media (prefers-color-scheme:dark){{.ring span{{background:#0F1B3D}}}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;padding:18px 28px 0}}
.kpi{{display:grid;grid-template-columns:auto 1fr;grid-template-rows:auto auto;column-gap:10px;align-items:center;text-align:left;
background:var(--card);border:1px solid var(--border);border-radius:12px;padding:12px 16px;min-height:72px;transition:border-color .15s,box-shadow .15s}}
.kpi:hover{{border-color:var(--secondary)}}.kpi[aria-pressed=true]{{border-color:var(--primary);box-shadow:0 0 0 3px color-mix(in srgb,var(--secondary) 18%,transparent)}}
.ki{{grid-row:span 2;width:36px;height:36px;border-radius:10px;display:grid;place-items:center;background:var(--muted);color:var(--mfg)}}
.kpi.bad .ki{{background:var(--bad-bg);color:var(--bad)}}.kpi.warn .ki{{background:var(--warn-bg);color:var(--warn)}}.kpi.spec .ki{{background:var(--spec-bg);color:var(--spec)}}
.kl{{font-size:13px;color:var(--mfg)}}.kv{{font:600 24px var(--num);line-height:1.1}}.kpi.bad .kv{{color:var(--bad)}}.kpi.zero .kv{{color:var(--mfg)}}
.main{{flex:1;min-height:0;display:grid;grid-template-columns:minmax(400px,42%) 1fr;gap:16px;padding:16px 28px 24px}}
.panel{{background:var(--card);border:1px solid var(--border);border-radius:12px;min-height:0;display:flex;flex-direction:column}}
.search{{position:relative;padding:12px;border-bottom:1px solid var(--border)}}.search svg{{position:absolute;left:24px;top:24px;color:var(--mfg)}}
.search input{{width:100%;font:inherit;color:inherit;background:var(--muted);border:1px solid transparent;border-radius:10px;padding:9px 12px 9px 38px;min-height:44px}}
.search input:focus{{outline:none;border-color:var(--secondary);background:var(--card)}}
ul{{list-style:none;margin:0;padding:6px;overflow:auto;flex:1}}
.row{{width:100%;display:grid;grid-template-columns:28px 1fr auto 70px;align-items:center;gap:10px;padding:10px 12px;border:0;background:none;border-radius:10px;text-align:left;min-height:52px;transition:background .15s}}
.row:hover{{background:var(--muted)}}.row.sel{{background:color-mix(in srgb,var(--secondary) 12%,transparent);box-shadow:inset 3px 0 0 var(--primary)}}
.ri{{display:grid;place-items:center;color:var(--ok)}}.ri.bad{{color:var(--bad)}}.ri.warn{{color:var(--warn)}}.ri.spec{{color:var(--spec)}}.ri.none{{color:var(--border)}}
.rn{{min-width:0}}.rn b{{display:block;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}.rn small{{color:var(--mfg);font:12px var(--num)}}
.rq{{font:13px var(--num);color:var(--fg2);white-space:nowrap;display:flex;align-items:baseline;gap:6px}}.rq i{{font-style:normal}}.rq .arrow{{color:var(--mfg)}}
.rq u{{text-decoration:none;color:var(--mfg);font-size:11px}}.rq svg{{display:none}}
.chip{{justify-self:end;font:600 12px var(--num);border-radius:99px;padding:2px 9px;background:var(--muted);color:var(--mfg)}}
.chip.bad{{background:var(--bad-bg);color:var(--bad)}}.chip.warn{{background:var(--warn-bg);color:var(--warn)}}
.detail{{overflow:auto;padding:24px 28px}}
.dhead{{display:flex;align-items:center;gap:10px}}.its{{font:13px var(--num);color:var(--mfg)}}
.badge{{display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;border-radius:99px;padding:4px 12px 4px 9px;background:var(--muted);color:var(--fg2)}}
.badge.bad{{background:var(--bad-bg);color:var(--bad)}}.badge.warn{{background:var(--warn-bg);color:var(--warn)}}.badge.spec{{background:var(--spec-bg);color:var(--spec)}}
h2{{font-size:22px;font-weight:600;margin:12px 0 16px;letter-spacing:-.01em}}
.cmp{{display:flex;align-items:stretch;gap:10px;flex-wrap:wrap}}.cmp>div{{border:1px solid var(--border);border-radius:12px;padding:10px 16px;min-width:110px}}
.cmp span{{display:block;font-size:12px;color:var(--mfg);text-transform:uppercase;letter-spacing:.06em}}.cmp b{{font:600 26px var(--num)}}
.cmp .vs{{border:0;min-width:0;padding:0 2px;display:grid;place-items:center;color:var(--mfg);font-size:13px}}.cmp .unit b{{font-size:18px}}
.cmp .diff.bad{{background:var(--bad-bg);border-color:transparent}}.cmp .diff.bad b{{color:var(--bad)}}
.cmp .diff.warn{{background:var(--warn-bg);border-color:transparent}}.cmp .diff.warn b{{color:var(--warn)}}.cmp .diff b{{font-size:20px}}
.why{{color:var(--fg2);font-size:14px;margin:16px 0 4px;max-width:820px;border-left:3px solid var(--accent);padding:2px 0 2px 12px}}
h3{{display:flex;align-items:center;gap:8px;font-size:13px;text-transform:uppercase;letter-spacing:.07em;color:var(--mfg);margin:24px 0 10px;font-weight:600}}
.bidside{{display:flex;flex-direction:column;gap:10px}}.bidrow img{{max-width:100%;border-radius:8px;border:1px solid var(--border);background:#fff;display:block}}
.bidtext{{border:1px solid var(--border);border-radius:10px;padding:10px 14px;display:flex;gap:10px;align-items:baseline}}.bq{{margin-left:auto;font:600 14px var(--num)}}
.gal{{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px}}
figure{{margin:0}}.zoom{{padding:0;border:0;background:none;display:block;width:100%;cursor:zoom-in}}
.gal img{{width:100%;aspect-ratio:4/3;object-fit:cover;border-radius:10px;border:1px solid var(--border);background:#fff;display:block}}
figcaption{{font-size:12.5px;color:var(--mfg);margin-top:6px;display:flex;gap:8px;align-items:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.tag{{font:600 11px var(--num);background:var(--muted);color:var(--fg2);border-radius:6px;padding:1px 7px;flex:none}}
.empty-side{{color:var(--mfg);font-size:14px;border:1px dashed var(--border);border-radius:10px;padding:14px 16px}}
#lb{{position:fixed;inset:0;background:rgb(8 12 24/.86);display:none;align-items:center;justify-content:center;padding:28px;border:0}}
#lb img{{max-width:100%;max-height:100%;border-radius:10px;background:#fff}}
@media (max-width:900px){{.main{{grid-template-columns:1fr}}.bar .src,.covw>span{{display:none}}.detail{{min-height:70vh}}}}
@media (prefers-reduced-motion:reduce){{*{{transition:none!important}}}}
</style>
<header class=bar><div><h1>{esc(title)}</h1><div class=src>{esc(src_plans)} &middot; {esc(bidname)}</div></div>
<div class=covw><span><b>{cov.get('drawings', 0)}</b> of <b>{cov.get('lines', 0)}</b> bid lines checked on the drawings{f" &middot; <b>{cov.get('spec', 0)}</b> on the contract" if cov.get('spec') else ''}</span>
<div class=ring role=img aria-label="{pct}% checked on the drawings"><span>{pct}%</span></div></div></header>
<nav class=kpis aria-label="Filter by status">{kpis}</nav>
<div class=main><div class=panel><div class=search>{_svg('search')}<input type=search aria-label="Search bid lines" placeholder="Search bid lines"></div>
<ul>{lis}</ul></div><div class="panel detail">{dets}</div></div>
<button id=lb aria-label="Close"><img alt=""></button>
<script>
const rows=[...document.querySelectorAll('.row')],dets=[...document.querySelectorAll('.det')],kpis=[...document.querySelectorAll('.kpi')],q=document.querySelector('.search input');
let f=null;
function pick(r,focus){{rows.forEach(x=>x.classList.toggle('sel',x===r));dets.forEach(d=>d.hidden=!r||d.dataset.i!==r.dataset.i);if(r){{r.scrollIntoView({{block:'nearest'}});if(focus)r.focus()}}}}
const vis=()=>rows.filter(r=>!r.parentElement.hidden);
function apply(){{const t=q.value.toLowerCase().trim();rows.forEach(r=>r.parentElement.hidden=!((!f||r.dataset.s===f)&&(!t||r.dataset.t.includes(t))));const s=document.querySelector('.row.sel');if(!s||s.parentElement.hidden)pick(vis()[0]||null)}}
rows.forEach(r=>r.onclick=()=>pick(r));
kpis.forEach(k=>k.onclick=()=>{{const on=k.getAttribute('aria-pressed')!=='true';kpis.forEach(x=>x.setAttribute('aria-pressed','false'));if(on)k.setAttribute('aria-pressed','true');f=on?k.dataset.f:null;apply()}});
q.oninput=apply;
document.addEventListener('keydown',e=>{{if(e.key==='Escape'){{lb.style.display='none';return}}if(e.target===q||!['ArrowDown','ArrowUp'].includes(e.key))return;const v=vis(),i=v.indexOf(document.querySelector('.row.sel'));const n=v[Math.max(0,Math.min(v.length-1,i+(e.key==='ArrowDown'?1:-1)))];if(n){{e.preventDefault();pick(n,true)}}}});
const lb=document.getElementById('lb');document.addEventListener('click',e=>{{const z=e.target.closest('.zoom');if(z){{lb.firstElementChild.src=z.querySelector('img').src;lb.style.display='flex'}}else if(e.target.closest('#lb'))lb.style.display='none'}});
pick(rows[0]||null);
</script></html>"""
    open(path, 'w', encoding='utf-8').write(page)


def run(plans, bidfile, outdir, pages=None, spec=None, profile=None):
    os.makedirs(outdir, exist_ok=True)
    if isinstance(profile, str):
        profile = json.load(open(profile, encoding='utf-8')) if os.path.exists(profile) else {}
    profile = profile or {}
    # label formats the user confirmed for this drafting style
    C.EXTRA_LABELS[:] = [re.compile(rx, re.I) for rx in profile.get('label_patterns', [])]
    doc, sl, pl = C.read(plans, pages)
    C.add_anchors(doc, sl, pl)
    structs = C.merge_structures(sl)
    pipes = C.link_pipes(structs, C.merge_pipes(pl))
    # schedule tables, when the set has them, are the engineer's own list: they replace the
    # labels for whichever side (structures / pipes) they cover
    # size-only labels ('18" RCP'): length from the traced drawn line, scale bar only
    sized = PT.read_size_only(doc, pages)
    C.add_anchors(doc, [], sized)
    tags = PT.plan_tags(doc, sl, pages)
    C.add_anchors(doc, tags, [])
    measured, skipped = PT.measure_size_only(doc, sl + tags, sized, pipes)
    # 20: size-only labels that could not be measured, beyond what the printed labels account for
    suspect = {}
    printed = {}
    for p in pipes:
        if not p.get('existing'):
            printed[p['dia']] = printed.get(p['dia'], 0) + 1
    lost = {}
    for l, why in skipped:
        if not why.startswith('a printed'):
            lost[l['dia']] = lost.get(l['dia'], 0) + 1
    for d, n in lost.items():
        if n > printed.get(d, 0):
            suspect[d] = (f'{n} more {d}" labels give a size but no length and could not be measured: '
                          f'some {d}" pipe may be missing from the plan total')
    ts, tp = T.read_tables(doc, pages)
    suspect_s = {}
    if ts:
        # 13: labels on the drawings showing more of a structure type than the table lists
        lab_s, tab_s = {}, {}
        for s in structs:
            k = structure_key(s['name'])
            if k and not s.get('existing'):
                lab_s[k] = lab_s.get(k, 0) + 1
        for s in ts:
            k = structure_key(s['name'])
            if k and not s.get('existing'):
                tab_s[k] = tab_s.get(k, 0) + 1
        for k, n in lab_s.items():
            if n > tab_s.get(k, 0):
                suspect_s[k] = (f'the structure table lists {tab_s.get(k, 0)} but labels on the drawings show {n}: '
                                f'the table may not cover every sheet')
    if tp:
        lab = {}
        for p in pipes:
            if not p.get('existing'):
                lab[p['dia']] = lab.get(p['dia'], 0.0) + float(p['len'])
        tab = {}
        for p in tp:
            if not p.get('existing'):
                tab[p['dia']] = tab.get(p['dia'], 0.0) + float(p['len'])
        for d, L in lab.items():
            if L > tab.get(d, 0.0) + max(0.05 * L, 10):
                suspect[d] = (f'the pipe table lists {tab.get(d, 0.0):.0f} LF of {d}" but labels on the drawings show '
                              f'{L:.0f} LF: the table may not cover every sheet')
        pipes = tp
        measured = []          # a pipe schedule already gives every length
    if ts:
        structs = ts
    # sheets that name a utility pipe size ("PROPOSED 8\" PVC C900", "INSTALL 8\" ... WATER MAIN") but print no
    # run length for that size: the printed total is short by whatever those sheets draw
    unlabeled = {}
    lab_pages = {}
    for p in pipes:
        lab_pages.setdefault(p['dia'], set()).update(w[0] for w in p.get('where', [])) if 'where' in p else lab_pages.setdefault(p['dia'], set()).add(p.get('page'))
    for pi, pg in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for blk in pg.get_text('blocks'):
            t = re.sub(r'\s+', ' ', blk[4]).upper()
            # only a label for pipe being laid: not revision-block entries (dated), fittings or connections
            if re.search(r'\d{1,2}/\d{1,2}/\d{2,4}|CALLOUT|REVISION|CONNECT|FITTING|FERNCO|EXIST|REMOVE|ABANDON|TRACER', t):
                continue
            if not re.search(r'PROPOSED|INSTALL|\bNEW\b|\bMAIN\b|\bLINE\b|SEWER', t):
                continue
            for d in set(re.findall(r'(?<![\d.])(\d{1,2})\s*["\u201d]\s*(?:PVC|C900|C-900|DIP|DUCTILE|HDPE|DI\b)', t)):
                if pi + 1 not in lab_pages.get(d, set()) and lab_pages.get(d) and pi + 1 not in unlabeled.get(d, []):
                    unlabeled.setdefault(d, []).append(pi + 1)
    sections = SP.read_sections(spec) if spec else None
    notes_k = K.count_keyed(doc, pages)
    for t, r in notes_k.items():
        tot, got = 0, []
        for pno in sorted({e[0] for e in r['ev']}):
            try:
                c = SY.count_symbol(doc[pno - 1], t)
            except Exception:
                c = None
            if c is not None:
                tot += c[0]
                got.append(pno)
        if got:
            r['symbols'] = (tot, got)
    try:
        areas = HT.measure_notes(doc, notes_k, pages)
    except Exception:
        areas = {}                         # measuring is extra evidence; never let it stop the check
    bid = read_bid(bidfile)
    rows = compare(bid, structs, pipes, plan_removals(doc, pages), measured, partial_pages=pages, suspect=suspect,
                   shape_notes=[re.sub(r'\s+', ' ', b[4]).upper() for pi, pg in enumerate(doc) if not pages or pi + 1 in pages
                                for b in pg.get_text('blocks') if re.search(r'ELLIP|EQUIV|ARCH', b[4], re.I)],
                   default_class=plan_default_class(doc, pages), suspect_s=suspect_s, unlabeled=unlabeled, spans=station_spans(doc, pages), areas=areas, sections=sections, profile=profile,
                   utility=[(t, r['count'], r['ev'], 'keyed', r) for t, r in notes_k.items()] +
                           [(f'{k[0]}" {k[1]}', c, ev, 'fitting', None) for k, (c, ev) in K.count_fittings(doc, pages).items()])
    for r in rows:
        if pages and r['status'] == 'MATCH':
            r['status'], r['severity'] = 'CHECK', 'MEDIUM'
            r['why'] += f'; only sheets {",".join(map(str, pages))} were read - the bid covers the whole job'
        if r['status'] == 'MATCH' and any(i.get('conflict') or i['qty'] <= 0 for i in r['items']):
            r['status'], r['severity'] = 'CHECK', 'MEDIUM'
            r['why'] += '; a bid line behind this has a conflicting or invalid quantity'
    for r in rows:
        if r['status'] == 'NOT CHECKED' and any(str(i['item']) in profile.get('not_on_drawings', []) for i in r['items']):
            r['why'] = 'you said this item is not shown on the drawings (style profile)'
        if any(str(i['item']) in profile.get('map', {}) for i in r['items']) and r['status'] != 'NOT CHECKED':
            r['why'] += ' [uses your answer: which plan note this bid line is]'
    import intake as IN
    cov = IN.coverage(rows)
    covline = IN.coverage_line(cov)
    sp, sb = os.path.basename(plans), os.path.basename(bidfile)
    sb = f'{sb}  |  {covline}'
    write_excel(os.path.join(outdir, 'bid-check.xlsx'), rows, sp, sb)
    write_dashboard(os.path.join(outdir, 'bid-check.html'), doc, rows, sp, sb, cov, bidfile)
    slim = [{k: v for k, v in r.items() if k != 'evidence'} | {'evidence': [e.get('name') or e['len'] for e in r['evidence']]} for r in rows]
    json.dump(dict(plans=plans, bid=bidfile, coverage=cov, coverage_line=covline, bid_items=bid, rows=slim), open(os.path.join(outdir, 'bid-check.json'), 'w'), indent=1)
    return rows


if __name__ == '__main__':
    a = sys.argv[1:]
    pg = [int(x) for x in a[a.index('--pages') + 1].split(',')] if '--pages' in a else None
    a = [x for x in a if x != '--pages' and not (pg and x == ','.join(map(str, pg)))]
    spec = a[a.index('--spec') + 1] if '--spec' in a else None
    prof = a[a.index('--profile') + 1] if '--profile' in a else None
    a = [x for x in a if x not in ('--spec', spec, '--profile', prof)]
    if len(a) < 3:
        sys.exit(__doc__)
    import pymupdf as _pm
    import intake as _in
    if _in.text_layer(_pm.open(a[0])) < 0.3:
        sys.exit('NOT SUPPORTED: this looks like a scanned set (almost no text layer). The tool reads drawing text and '
                 'vectors; export the PDF from CAD or run OCR first.')
    rows = run(a[0], a[1], a[2], pg, spec, prof)
    print(_in.coverage_line(_in.coverage(rows)))
    for r in rows:
        print(f"{r['status']:17} {r['what'][:45]:45} bid {'' if r['bid'] is None else r['bid']:>8} plan {'' if r['plan'] is None else round(r['plan'], 2) if isinstance(r['plan'], float) else r['plan']:>8}  {r['why'][:90]}")
