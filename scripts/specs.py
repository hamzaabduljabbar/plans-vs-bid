"""Measurement-and-payment sections of the contract / spec book, read against the bid tab.

Public bid packages carry a 'MEASUREMENT AND PAYMENT' part with one entry per bid item:
    3.8  REMOVE ASPHALT, Bid Item No. 7
         A. Measurement shall be on a per square yard basis (SY) ...
         B. Payment covers saw cutting ... C. The typical existing asphalt thickness is approximately 6".
From it the bid check learns, for lines the drawings cannot prove (mobilization, traffic control,
testing, hours): that the pay item is defined and its unit agrees; and, for every line, what the
price includes (so a plan note paid inside another item is not 'missing') and thicknesses the
plans leave out.
"""
import re

import pymupdf

HEAD = re.compile(r'(?m)^\s*(?:\d+\.\d+\s*\n?\s*)?([A-Z0-9][^\n]{2,120}?),?\s*(?:Bid\s+Items?\s+(?:Nos?\.?\s*)?|Items?\s+Nos?\.?\s*)([0-9]+[A-Za-z]?(?:(?:\s*(?:,|&|AND)\s*)+[0-9]+[A-Za-z]?|\s*(?:-|\u2013|THROUGH|THRU)\s*[0-9]+[A-Za-z]?)*)\s*$', re.I)
UNITS = [('LS', r'\bLUMP\s+SUM\b|\(LS\)'), ('SY', r'SQUARE\s+YARD|\(SY\)'), ('SF', r'SQUARE\s+F(?:OO|EE)T|\(SF\)'),
         ('LF', r'LINEAR\s+F(?:OO|EE)T|LINEAL\s+F|\(LF\)'), ('EA', r'\(EA\)|\bEACH\b|PER\s+EACH'),
         ('TON', r'\bTONS?\b|\(TON\)'), ('CY', r'CUBIC\s+YARD|\(CY\)'), ('HRS', r'\bHOURS?\b|\(HRS?\)')]
NORM = {'TONS': 'TON', 'SQ YD': 'SY', 'SQ FT': 'SF', 'L SUM': 'LS', 'EACH': 'EA', 'FOOT': 'LF', 'HR': 'HRS', 'CU YD': 'CY'}


def read_sections(path):
    """{bid item no: dict(name, text, unit, page)} from a contract / spec PDF."""
    doc = pymupdf.open(path)
    full, starts = [], []
    for i, pg in enumerate(doc):
        starts.append((sum(len(t) for t in full), i + 1))
        full.append(pg.get_text() + '\n')
    text = ''.join(full)
    heads = list(HEAD.finditer(text))
    out = {}
    for k, m in enumerate(heads):
        body = text[m.end(): heads[k + 1].start() if k + 1 < len(heads) else m.end() + 4000]
        body = re.split(r'(?m)^\s*(?:END OF SECTION|PART \d)', body)[0][:4000]
        meas = ' '.join(re.findall(r'(?is)(?:measure\w*|basis)[^.]{0,200}', body))[:600]
        unit = next((u for u, rx in UNITS if re.search(rx, meas, re.I)), None)
        page = max(p for off, p in starts if off <= m.start())
        for item in _items(m[2]):
            if item not in out:            # first definition wins (later 'Item No.' mentions are references)
                out[item] = dict(name=re.sub(r'^\s*\d+\.\d+\s*', '', m[1]).strip(), text=re.sub(r'\s+', ' ', body), unit=unit, page=page)
    return out


def _items(spec):
    """'105, 201, & 301' / '118-121' / '218 & 311' -> item numbers."""
    out = []
    for part in re.split(r'\s*(?:,|&|\bAND\b)\s*', spec.upper()):
        r = re.fullmatch(r'(\d+)\s*(?:-|\u2013|THROUGH|THRU)\s*(\d+)', part.strip())
        if r and int(r[2]) - int(r[1]) <= 50:
            out += [str(i) for i in range(int(r[1]), int(r[2]) + 1)]
        elif part.strip():
            out.append(part.strip())
    return out


def bid_unit(u):
    u = re.sub(r'[.\s]+$', '', u.upper().strip())
    return NORM.get(u, u.rstrip('S') if u not in ('HRS', 'LS') else u)


IN = r'(\d{1,2}(?:\.\d)?)\s*(?:"|\u201d|INCH(?:ES)?)'


def thickness(sec, sections=None):
    """(inches, how) the section states for the work: '8" thick', or 'match the existing asphalt
    thickness plus 1", no greater than 7"' with the existing thickness taken from another section."""
    t = sec['text']
    m = re.search(r'EXISTING[^.]{0,40}THICKNESS\s+PLUS\s+' + IN + r'(?:[^.]{0,60}?NO\s+(?:GREATER|MORE)\s+THAN\s+' + IN + r')?', t, re.I)
    if m:
        ex = None
        for o in (sections or {}).values():
            e = re.search(r'EXISTING\s+(?:ASPHALT\s+)?THICKNESS\s+IS\s+(?:APPROXIMATELY|ABOUT|TYPICALLY)?\s*' + IN, o['text'], re.I)
            if e:
                ex = float(e[1])
                break
        if ex is None:
            return None, 'matches the existing thickness, which no section states'
        v = ex + float(m[1])
        if m[2]:
            v = min(v, float(m[2]))
        return v, f'existing {ex:g}" + {float(m[1]):g}"' + (f', capped at {m[2]}"' if m[2] else '')
    m = re.search(IN + r'\s*(?:THICK|COMPACTED)|THICKNESS[^.]{0,40}?' + IN, t, re.I)
    if m:
        return float(m[1] or m[2]), 'stated thickness'
    return None, None


def check(bid, sections):
    """rows for the bid check: each bid line against its payment section."""
    rows = []
    for it in bid:
        sec = sections.get(str(it['item']).upper())
        if sec is None:
            rows.append(dict(item=it, status='CHECK', severity='MEDIUM',
                             why=f'no measurement & payment section found for bid item {it["item"]}: the price has no written scope'))
            continue
        bu, su = bid_unit(it['unit']), sec['unit']
        def words(t):
            t = re.sub(r'\bRCP\b', 'REINFORCED CONCRETE PIPE', t.upper())
            t = re.sub(r'\bHMA\b', 'ASPHALT', t)
            t = re.sub(r'\bC\s?&\s?G\b', 'CURB GUTTER', t)
            return set(re.findall(r'[A-Z]{4,}', t))
        same = words(it['desc']) & words(sec['name'])
        if not same and words(it['desc']) and words(sec['name']):
            rows.append(dict(item=it, status='CHECK', severity='MEDIUM',
                             why=f'spec item {it["item"]} is "{sec["name"]}" (p{sec["page"]}) but the bid line says "{it["desc"]}": '
                                 f'item numbers may be shifted'))
            continue
        if su and bu and su != bu:
            rows.append(dict(item=it, status='DIFFERENT', severity='HIGH',
                             why=f'bid unit {bu} but the spec measures it by {su} (section "{sec["name"]}", p{sec["page"]})'))
            continue
        rows.append(dict(item=it, status='SPEC OK', severity='',
                         why=f'pay item defined in the spec (p{sec["page"]}, "{sec["name"]}")' +
                             (f', measured by {su}' if su else ', unit not stated in the section') +
                             ': the quantity is not checked against the drawings'))
    return rows


def included_in(text, sections):
    """the bid item whose payment section says it includes this plan note's work, if any."""
    w = {x for x in re.findall(r'[A-Z]{4,}', text.upper())} - {'INSTALL', 'REMOVE', 'REPLACE', 'EXISTING', 'STANDARD', 'PROVIDE'}
    if not w:
        return None
    for item, sec in sections.items():
        inc = ' '.join(re.findall(r'(?i)(?:includ\w*|covers?|incidental)[^.]{0,300}', sec['text'])).upper()
        hit = {x for x in w if x in inc or (x.endswith('S') and x[:-1] in inc) or x + 'S' in inc}
        if hit and len(hit) >= min(2, len(w)):
            return item, sec
    return None
