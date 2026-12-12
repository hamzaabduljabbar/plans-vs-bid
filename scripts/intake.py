"""First run on an unfamiliar drawing set: scan it, ask a few questions grounded in the user's own
sheets, save the answers as a style profile, re-run with it.

    python intake.py scan  PLANS BID [--spec CONTRACT] [--profile PROFILE.json] OUTDIR
        -> OUTDIR/scan.json      what was read, coverage, and up to 10 questions
    python intake.py answer OUTDIR/scan.json ANSWERS.json PROFILE.json
        -> merges the answers into PROFILE.json (one file per firm / drafting style)
    then: python bidtab.py PLANS BID OUTDIR --profile PROFILE.json [--spec CONTRACT]

Questions are only asked about things found on the sheets (a repeated label the tool could not
parse, a bid line whose words are close to a plan note but not the same). Nothing is asked in the
abstract. Answers never produce a MATCH on their own: a confirmed mapping or label rule only tells
the tool where to read; the quantity still has to come from the drawing and agree with the bid.
"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bidtab as B  # noqa: E402
import callouts as C  # noqa: E402
import keyed as K  # noqa: E402

MAX_Q = 10
NO_PLAN = {'LS', 'LUMP', 'L SUM', 'HR', 'HRS', 'HOURS', 'LUMP SUM'}


def load_profile(path):
    if not path or not os.path.exists(path):
        return {}
    p = json.load(open(path, encoding='utf-8'))
    C.EXTRA_LABELS[:] = [re.compile(rx, re.I) for rx in p.get('label_patterns', [])]
    return p


def text_layer(doc):
    """share of sheets with a usable text layer (a scanned set has almost none)."""
    ok = sum(1 for pg in doc if len(pg.get_text().strip()) > 200)
    return ok / max(len(doc), 1)


def coverage(rows):
    """how many bid lines were checked against the drawings, by the spec only, or not at all."""
    seen, out = set(), dict(lines=0, drawings=0, spec=0, unchecked=0)
    for r in rows:
        for it in r['items']:
            if id(it) in seen:
                continue
            seen.add(id(it))
            out['lines'] += 1
            if r['status'] == 'SPEC OK':
                out['spec'] += 1
            elif r['status'] == 'NOT CHECKED':
                out['unchecked'] += 1
            else:
                out['drawings'] += 1
    return out


def coverage_line(cov):
    if not cov['lines']:
        return 'no bid lines read'
    s = f"checked {cov['drawings']} of {cov['lines']} bid lines against the drawings"
    if cov['spec']:
        s += f", {cov['spec']} more against the spec only (lump sums, hours)"
    if cov['unchecked']:
        s += f"; {cov['unchecked']} not checked - each is listed with the reason"
    return s


def _words(t):
    t = t.upper()
    for rx, w in B.SYN:
        t = re.sub(rx, w, t)
    return {w for w in re.findall(r'[A-Z]{3,}', t) if w not in B.STOP}


def _generalize(example):
    """a regex for one label format from one example: '8" WM - 245 LF' ->
    (?P<dia>\\d+)"\\s*(?P<mat>[A-Z0-9.-]+)\\s*-\\s*(?P<len>\\d+(?:\\.\\d+)?)\\s*LF"""
    t = example.strip()
    out, i = '', 0
    toks = re.finditer(r'(\d+(?:\.\d+)?)\s*(L\.?F\.?|\'|FT\b)|(\d+)\s*("|IN\b)(\s*)([A-Z][A-Z0-9.\-]*)?|\d+(?:\.\d+)?|\s+', t, re.I)
    used = set()
    for m in toks:
        out += re.escape(t[i:m.start()])
        if m[1] and 'len' not in used:
            out += r'(?P<len>\d+(?:\.\d+)?)\s*' + re.escape(m[2]).replace(r'\.', r'\.?')
            used.add('len')
        elif m[3] and 'dia' not in used:
            out += r'(?P<dia>\d+)\s*(?:"|IN\b)'
            used.add('dia')
            if m[6] and 'mat' not in used:
                out += r'\s*(?P<mat>[A-Z][A-Z0-9.\-]*)'
                used.add('mat')
        elif m.group(0).isspace():
            out += r'\s*'
        else:
            out += r'\d+(?:\.\d+)?'
        i = m.end()
    out += re.escape(t[i:])
    if not {'len', 'dia'} <= used:
        return None
    if 'mat' not in used:
        out += r'(?P<mat>)'
    return out


def label_questions(doc, pages=None):
    """repeated text with a length and a size that no built-in label format reads."""
    seen = {}
    for pi, pg in enumerate(doc):
        if pages and pi + 1 not in pages:
            continue
        for b in pg.get_text('blocks'):
            t = re.sub(r'\s+', ' ', b[4]).strip()
            if len(t) > 60 or not re.search(r'\d+(?:\.\d+)?\s*(?:L\.?F\.?|\'|FT\b)', t, re.I) or not re.search(r'\d+\s*"', t):
                continue
            if C.PIPE.search(t) or C.PIPE_NOSLOPE.search(t) or re.search(r'\bSTA\b|@|EL\.?\s*\d|INV', t, re.I):
                continue
            # scale notes (1" = 20'), feet-inch dimensions (2'-11 1/2"), existing / depth notes are not pipe runs
            if re.search(r'=|\d\'\s*-\s*\d|\bEX(?:IST\w*)?\b|BELOW|ABOVE|DEPTH|COVER|SCALE', t, re.I):
                continue
            if not re.search(r'PVC|RCP|DIP?\b|HDPE|CMP|SDR|C-?900|\bWM\b|\bSS\b|\bSD\b|MAIN|SEWER|STORM|WATER|PIPE|LINE', t, re.I):
                continue
            shape = re.sub(r'\d+(?:\.\d+)?', '#', t.upper())
            seen.setdefault(shape, []).append((pi + 1, t))
    qs = []
    for shape, ex in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        if len(ex) < 2:
            continue
        rx = _generalize(ex[0][1])
        if not rx:
            continue
        qs.append(dict(id=f'label:{len(qs)}', kind='label', pattern=rx,
                       question=f'Sheet {ex[0][0]} has {len(ex)} labels like "{ex[0][1]}". Is that a pipe run: '
                                f'a length and a pipe size?',
                       options=['yes - read it as a pipe run', 'no - it is something else'],
                       examples=[e[1] for e in ex[:3]]))
    return qs


def map_questions(rows, notes, profile):
    """bid lines nothing was matched to, with the plan notes whose words come closest."""
    used = set()
    for r in rows:
        for e in r.get('evidence') or []:
            m = re.match(r'note \S+ - (.*)', e.get('name', ''))
            if m:
                used.add(m[1][:40])
    qs = []
    for r in rows:
        if r['status'] != 'NOT CHECKED' or len(r['items']) != 1:
            continue
        it = r['items'][0]
        if B.SP.bid_unit(it['unit']) in NO_PLAN or str(it['item']) in profile.get('map', {}):
            continue
        a = _words(it['desc'])
        cands = []
        for t, info in notes.items():
            if t[:40] in used:
                continue
            b = _words(t)
            if not a or not b:
                continue
            # it has to share what the item IS, not just the action ('REMOVE ...' vs 'REMOVE ...')
            acts = {'REMOVE', 'REPLACE', 'INSTALL', 'FURNISH', 'CONNECT', 'EXISTING', 'NEW', 'RECONNECT', 'RELOCATE', 'ADJUST'}
            if not (a & b) - acts and not any(x != y and len(x) >= 4 and (y.startswith(x) or x.startswith(y))
                                             for x in a - acts for y in b - acts):
                continue
            score = len(a & b) / len(a | b)
            # abbreviations: a 3+ letter bid word that starts a note word ('CONC' / 'CONCRETE')
            score += 0.15 * sum(1 for x in a for y in b if x != y and (y.startswith(x) or x.startswith(y)))
            if score >= 0.15:
                cands.append((score, t, info['count']))
        if not cands:
            continue
        cands.sort(reverse=True)
        opts = [f'{t}  ({n} bubble(s) on the plans)' for _, t, n in cands[:3]]
        qs.append(dict(id=f'map:{it["item"]}', kind='map', item=str(it['item']),
                       question=f'Bid line {it["item"]} "{it["desc"]}" ({it["qty"]:g} {it["unit"]}): which plan note is it?',
                       options=opts + ['none of these - it is not on the drawings'],
                       notes=[t for _, t, _ in cands[:3]], score=cands[0][0]))
    qs.sort(key=lambda q: -q['score'])
    return qs


def scan(plans, bid, outdir, spec=None, profile_path=None, pages=None):
    import pymupdf
    os.makedirs(outdir, exist_ok=True)
    profile = load_profile(profile_path)
    doc = pymupdf.open(plans)
    tl = text_layer(doc)
    if tl < 0.3:
        res = dict(supported=False, reason=f'only {tl:.0%} of the sheets have a text layer: this looks like a scanned set. '
                                            f'The tool reads drawing text and vectors, so it cannot check a scan. '
                                            f'Export the PDF from CAD (or run OCR first) and try again.',
                   coverage=None, questions=[])
        json.dump(res, open(os.path.join(outdir, 'scan.json'), 'w'), indent=1)
        return res
    rows = B.run(plans, bid, os.path.join(outdir, 'first-run'), pages, spec, profile=profile)
    cov = coverage(rows)
    notes = K.count_keyed(doc, pages)
    qs = (map_questions(rows, notes, profile) + label_questions(doc, pages))[:MAX_Q]
    found = dict(pipe_labels=len(C.read(plans, pages)[2]), keyed_notes=len(notes),
                 bid_lines=cov['lines'], text_layer=f'{tl:.0%}')
    res = dict(supported=True, coverage=cov, coverage_line=coverage_line(cov), found=found, questions=qs,
               plans=plans, bid=bid, spec=spec)
    json.dump(res, open(os.path.join(outdir, 'scan.json'), 'w'), indent=1)
    return res


def answer(scan_path, answers_path, profile_path):
    """answers: {question id: chosen option text}. Unanswered questions are skipped."""
    sc = json.load(open(scan_path, encoding='utf-8'))
    ans = json.load(open(answers_path, encoding='utf-8'))
    prof = load_profile(profile_path) or {}
    prof.setdefault('map', {})
    prof.setdefault('label_patterns', [])
    prof.setdefault('not_on_drawings', [])
    for q in sc['questions']:
        a = ans.get(q['id'])
        if not a:
            continue
        if q['kind'] == 'map':
            if a.startswith('none'):
                prof['not_on_drawings'].append(q['item'])
            else:
                pick = next((n for n in q['notes'] if a.startswith(n)), None)
                if pick:
                    prof['map'][q['item']] = pick
        elif q['kind'] == 'label' and a.startswith('yes') and q['pattern'] not in prof['label_patterns']:
            prof['label_patterns'].append(q['pattern'])
    json.dump(prof, open(profile_path, 'w', encoding='utf-8'), indent=1)
    return prof


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a or a[0] not in ('scan', 'answer'):
        sys.exit(__doc__)
    if a[0] == 'answer':
        print(json.dumps(answer(a[1], a[2], a[3]), indent=1))
        sys.exit(0)
    spec = a[a.index('--spec') + 1] if '--spec' in a else None
    prof = a[a.index('--profile') + 1] if '--profile' in a else None
    rest = [x for x in a[1:] if x not in ('--spec', spec, '--profile', prof)]
    r = scan(rest[0], rest[1], rest[2], spec, prof)
    if not r['supported']:
        print('NOT SUPPORTED:', r['reason'])
        sys.exit(0)
    print(r['coverage_line'])
    print('read:', r['found'])
    for q in r['questions']:
        print(f"\n[{q['id']}] {q['question']}")
        for o in q['options']:
            print('   -', o)
