"""Read storm structure and pipe SCHEDULE TABLES (as opposed to labels on the drawing) into
the same shape the label reader gives, so the plans-vs-bid check works on table-style sets.

A table counts as a structure table when its header row has a structure/ID column and a
type column; as a pipe table when it has a pipe/ID column, a size column and a length column.
Existing pipes and structures ("EX", "EXISTING") are kept but marked existing.
"""
import re

import pymupdf

HDR_STRUCT_ID = re.compile(r'^(STRUCTURE|STR\.?|STRUCT\.? ?(NO|ID)\.?|MH ?(NO|ID)\.?|ID|NAME|NO\.?)$', re.I)
HDR_TYPE = re.compile(r'TYPE|DESCRIPTION', re.I)
HDR_PIPE_ID = re.compile(r'^(PIPE|PIPE ?(NO|ID)\.?|ID|LINE|RUN|SEGMENT|NAME)$', re.I)
HDR_DIA = re.compile(r'^(DIA\.?|DIAMETER|SIZE|PIPE SIZE|DIA\.? ?\(IN\.?\))$', re.I)
HDR_LEN = re.compile(r'^(LENGTH|LEN\.?|L\.?F\.?|LENGTH ?\(FT\.?\))$', re.I)
HDR_SLOPE = re.compile(r'^(SLOPE|GRADE|S)$', re.I)
HDR_DESC = re.compile(r'^(DESCRIPTION|MATERIAL|MAT\.?|TYPE)$', re.I)
EXIST = re.compile(r'^(EX\b|EX[-.\s])|EXIST', re.I)


def _clean(c):
    return re.sub(r'\s+', ' ', (c or '').replace('\n', ' ')).strip()


def _num(s):
    m = re.search(r'-?\d+(?:\.\d+)?', (s or '').replace(',', ''))
    return m[0] if m else None


def read_tables(pdf, pages=None):
    doc = pymupdf.open(pdf) if isinstance(pdf, str) else pdf
    structs, pipes = [], []
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        t = page.get_text().upper()
        if not re.search(r'STRUCTURE|PIPE|SCHEDULE|TABULATION', t):
            continue
        try:
            tabs = page.find_tables().tables
        except Exception:
            continue
        for tb in tabs:
            rows = []
            for r in tb.extract():
                # the extractor sometimes merges two table rows into one: every cell then holds
                # one line per row. Split them back when the ID cell and the others agree.
                parts = [[x.strip() for x in (c or '').split('\n') if x.strip()] for c in r]
                n = len(parts[0]) if parts and parts[0] else 1
                # (connection cells may hold more lines than the ID cell; they are kept joined)
                if n > 1 and all(re.search(r'\d', x) for x in parts[0]) and \
                        sum(len(p) == n for p in parts[1:]) >= 2:
                    for k in range(n):
                        rows.append([(p[k] if len(p) == n else ' '.join(p)) for p in parts])
                else:
                    rows.append([_clean(c) for c in r])
            for h, hdr in enumerate(rows[:4]):
                col = lambda rx: next((k for k, c in enumerate(hdr) if rx.search(c)), None)
                sid, styp = col(HDR_STRUCT_ID), col(HDR_TYPE)
                pid, pdia, plen = col(HDR_PIPE_ID), col(HDR_DIA), col(HDR_LEN)
                if pid is not None and pdia is not None and plen is not None:
                    psl, pdesc = col(HDR_SLOPE), col(HDR_DESC)
                    for k, r in enumerate(rows[h + 1:]):
                        if len(r) <= max(pid, pdia, plen) or not r[pid]:
                            continue
                        L, D = _num(r[plen]), _num(r[pdia])
                        if not L or not D:
                            continue
                        desc = r[pdesc] if pdesc is not None and pdesc < len(r) else ''
                        odd = []
                        if re.search(r'\d\s*[X×]\s*\d', r[pdia], re.I):
                            odd.append(f'size "{r[pdia]}" is not one diameter')
                        if re.search(r'\bM\b|METER|METRE', r[plen] + ' ' + hdr[plen], re.I):
                            odd.append(f'length "{r[plen]}" may not be in feet')
                        if float(L) <= 0:
                            odd.append(f'length {L}')
                        pipes.append(dict(len=L, dia=str(int(float(D))), slope=_num(r[psl]) if psl is not None and psl < len(r) else None,
                                          mat=desc, cls=None, name=r[pid], page=pi + 1, bbox=list(tb.bbox),
                                          existing=bool(EXIST.search(r[pid]) or EXIST.search(desc)),
                                          subdrain=bool(re.search(r'SUBDRAIN|UNDERDRAIN|PERF', desc, re.I)),
                                          source='table', raw=' | '.join(r),
                                          conflict='; '.join(f'{r[pid]}: {o}' for o in odd) or None))
                    break
                if sid is not None and styp is not None and sid != styp:
                    for r in rows[h + 1:]:
                        if len(r) <= max(sid, styp) or not r[sid] or not re.search(r'\d', r[sid]):
                            continue
                        structs.append(dict(name=f'{r[sid]} ({r[styp]})', id=r[sid], type=r[styp], page=pi + 1,
                                            bbox=list(tb.bbox), existing=bool(EXIST.search(r[sid]) or EXIST.search(r[styp])),
                                            source='table', raw=' | '.join(r)))
                    break
    # the same table often repeats on several sheets: one record per ID
    def dedupe(items, key, ident, fields):
        # copies of one ID that disagree (other type / size / length / material) are kept and
        # marked: the check cannot tell a revised row from a second structure with the same ID
        first = {}
        for it in items:
            f = first.setdefault(ident(it), it)
            diff = [n for n in fields if (f.get(n) or '') != (it.get(n) or '')]
            if diff:
                msg = f'{ident(it)} appears with different {"/".join(diff)}: ' + \
                      ' vs '.join(f'{x.get(diff[0])} (sheet {x["page"]})' for x in (f, it))
                f['conflict'] = it['conflict'] = '; '.join(x for x in (f.get('conflict'), msg) if x)
        seen, out = {}, []
        for it in items:
            k = key(it)
            if k in seen:
                seen[k]['copies'] += 1
                seen[k]['where'].append((it['page'], it['bbox']))
                continue
            it['copies'] = 1
            it['where'] = [(it['page'], it['bbox'])]
            seen[k] = it
            out.append(it)
        return out
    return (dedupe(structs, lambda s: s['id'], lambda s: s['id'], ('type',)),
            dedupe(pipes, lambda p: (p['name'], p['dia'], p['len'], p['mat']), lambda p: p['name'], ('dia', 'len', 'mat')))
