"""Planted-error tests for the label reader (scripts/callouts.py), on the public Ogden
Childs Ave storm plans. Each test plants ONE error in what the drawing says and checks
the error is caught and never shown green (HIGH).

Errors are planted in the parsed labels, not in the PDF itself (rewriting rotated PDF
text changes how it groups). The parser is checked separately against the real sheet.

Run: python tests/test_callouts.py [PLANS.pdf]
"""
import copy, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import callouts as C

PDF = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser(
    '~/Documents/Codex/2026-08-25/i-x20/dataset/public-projects/01-ogden-childs-storm/02-plans.pdf')

doc, LABELS, PIPES = C.read(PDF)
C.add_anchors(doc, LABELS, PIPES)
fails = []


def check(name, cond):
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond:
        fails.append(name)


def build(labels, pipes):
    s = C.merge_structures(labels)
    p = C.link_pipes(s, C.merge_pipes(pipes))
    return s, p, C.issues(s, p, 2.0)


def one(structs, name):
    return next(s for s in structs if s['name'] == name)


# 0. the real sheet: what the parser read
s, p, iss = build(LABELS, PIPES)
check('real: 8 structures, 7 pipes', len(s) == 8 and len(p) == 7)
check('real: all 7 pipes linked', all(x['link'] == 'inferred' for x in p))
check('real: no HIGH issues', not [i for i in iss if i['severity'] == 'HIGH'])
check('real: MH 2 rim 4292.99 on 3 views', one(s, '60IN MH 2')['fields']['rim'] == dict(value='4292.99', conf='HIGH', seen=['4292.99'] * 3))
check('real: pipe lengths = station distances',
      all(abs(c['station_dist'] - float(x['len'])) < 0.02 for x in p for c in x['candidates']))

# 1. one view prints a different rim -> withheld, flagged HIGH
L = copy.deepcopy(LABELS)
next(l for l in L if l['name'] == '60IN MH 2')['rim'] = '4293.99'
s, p, iss = build(L, PIPES)
f = one(s, '60IN MH 2')['fields']['rim']
check('rim typo on one view: withheld', f['value'] is None and f['conf'] == 'CONFLICT')
check('rim typo on one view: HIGH issue', any(i['kind'] == 'Labels disagree' and i['where'] == '60IN MH 2' for i in iss))

# 2. one view prints a different invert -> withheld, and the pipe using it is not linked on it
L = copy.deepcopy(LABELS)
lab = next(l for l in L if l['name'] == '60IN MH 1')
next(iv for iv in lab['inverts'] if iv['io'] == 'OUT')['el'] = '4289.35'
s, p, iss = build(L, PIPES)
iv = next(iv for iv in one(s, '60IN MH 1')['inverts'] if iv['io'] == 'OUT')
check('invert typo on one view: withheld', iv['value'] is None and iv['conf'] == 'CONFLICT')
pp = next(x for x in p if x['len'] == '250.08')
check('invert typo: pipe MH1->MH2 not linked', pp['link'] != 'inferred')

# 3. invert typo on EVERY view (no contradiction to see) -> the pipe physics catches it
L = copy.deepcopy(LABELS)
for lab in L:
    if lab['name'] == '60IN MH 2':
        for iv in lab['inverts']:
            if iv['io'] == 'OUT': iv['el'] = '4288.36'
s, p, iss = build(L, PIPES)
pp = next(x for x in p if x['len'] == '279.92')
check('consistent invert typo: pipe MH2->MH3 no longer fits', pp['link'] == 'none')
check('consistent invert typo: flagged', any(i['kind'] == 'Pipe not matched' and i['where'].startswith('279.92') for i in iss))

# 4. pipe slope label wrong -> not linked, flagged
P = copy.deepcopy(PIPES)
for x in P:
    if x['len'] == '20.40': x['slope'] = '0.45'
s, p, iss = build(LABELS, P)
check('wrong slope label: flagged', any(i['kind'] == 'Pipe not matched' and i['where'].startswith('20.40') for i in iss))

# 5. outlet set above an inlet at a manhole
L = copy.deepcopy(LABELS)
for lab in L:
    if lab['name'] == '60IN MH 3':
        for iv in lab['inverts']:
            if iv['io'] == 'OUT': iv['el'] = '4287.50'
s, p, iss = build(L, PIPES)
check('outlet above inlet: HIGH issue', any(i['kind'] == 'Outlet above inlet' and i['where'] == '60IN MH 3' for i in iss))

# 6. negative slope label
P = copy.deepcopy(PIPES)
for x in P:
    if x['len'] == '17.97': x['slope'] = '-3.23'
s, p, iss = build(LABELS, P)
check('negative slope: back-fall issue', any(i['kind'] == 'Back-fall' for i in iss))

# 7. sump above the lowest invert
L = copy.deepcopy(LABELS)
for lab in L:
    if lab['name'] == '2X3 CB 3': lab['sump'] = '4289.10'
s, p, iss = build(L, PIPES)
check('sump above invert: HIGH issue', any(i['kind'] == 'Sump above invert' for i in iss))

# 8. station typo breaks the tie-break -> the two short pipes stay unlinked rather than guessed
L = copy.deepcopy(LABELS)
for lab in L:
    if lab['name'] == '2.5X4 CB 4': lab['sta'] = '5+80.17'
s, p, iss = build(L, PIPES)
short = [x for x in p if x['len'] in ('21.54', '18.01')]
check('ambiguous pair without station: not guessed', all(x['link'] != 'inferred' or x.get('tie_broken_by') for x in short)
      and not any(x['link'] == 'inferred' and x['up'] == '60IN MH 3' and x['len'] == '21.54' for x in short))

# 9. drawing position (synthetic): two labels fit the same pair on the numbers. Only the one
#    drawn between the two structures may be linked; if the drawing cannot tell, neither.
def S(name, io, el, d, xy):
    return dict(name=name, fields={'station': dict(value=None)}, anchors={1: [xy]},
                inverts=[dict(io=io, value=el, dia='42', dir=d)])
def P(L, xy):
    return dict(len=L, dia='42', slope='0.40', anchors=[(1, xy)] if xy else [])
st = [S('A', 'OUT', '860.04', 'S', (0, 0)), S('B', 'IN', '859.59', 'N', (0, 400))]
p = C.link_pipes(st, [P('113', (5, 200)), P('116', (5, 600))])
check('position: label between the structures is linked', p[0]['link'] == 'inferred' and p[0]['tie_broken_by'] == 'position on drawing')
check('position: label beyond the end is not linked', p[1]['link'] != 'inferred')
p = C.link_pipes(st, [P('113', (5, 200)), P('116', (300, 200))])
check('position: label off in another view -> neither linked', all(x['link'] != 'inferred' for x in p))
p = C.link_pipes(st, [P('113', None), P('116', None)])
check('position: no anchors -> neither linked', all(x['link'] != 'inferred' for x in p))
# size not printed at one end and nothing on the drawing confirms it -> not linked
st2 = [S('A', 'OUT', '860.04', 'S', (0, 0)), S('B', 'IN', '859.59', 'N', (0, 400))]
st2[0]['inverts'][0]['dia'] = None
check('size not printed + no drawing check: not linked', C.link_pipes(st2, [P('113', None)])[0]['link'] != 'inferred')
check('size not printed + drawing agrees: linked', C.link_pipes(st2, [P('113', (5, 200))])[0]['link'] == 'inferred')

# 10. drawn-pipe trace on a real sheet with no slope labels (Peoria IL, public)
PEORIA = os.path.join(os.path.dirname(__file__), '..', 'test-drawings', 'validation', 'peoria-7422.pdf')
if os.path.exists(PEORIA):
    d2, sl2, pl2 = C.read(PEORIA, [7])
    C.add_anchors(d2, sl2, pl2)
    st3 = C.merge_structures(sl2)
    pp = C.link_pipes(st3, C.merge_pipes(pl2))
    C.T.apply_traces(d2, sl2, st3, pp)
    by = {x['pid']: x for x in pp}
    check('trace: pipe #3616 runs #5155 - #5156', by['3616']['link'] == 'traced' and {by['3616']['up'], by['3616']['down']} == {'#5155', '#5156'})
    check('trace: pipe #3617 runs #4909 - #5155', by['3617']['link'] == 'traced' and {by['3617']['up'], by['3617']['down']} == {'#4909', '#5155'})
    # planted: label length far from the drawn length -> not linked
    for x in pl2:
        if x.get('pid') == '3616': x['len'] = '90'
    st3 = C.merge_structures(sl2)
    pp = C.link_pipes(st3, C.merge_pipes(pl2))
    C.T.apply_traces(d2, sl2, st3, pp)
    bad = next(x for x in pp if x['pid'] == '3616')
    check('trace: wrong printed length -> not linked, flagged', bad['link'] != 'traced' and any(i['kind'] == 'Drawn length differs' for i in C.issues(st3, pp, 2.0)))
else:
    print('SKIP trace tests (peoria-7422.pdf not downloaded)')

# false green = any planted wrong value shown HIGH
print('\nRESULT:', 'PASS' if not fails else f'FAIL ({len(fails)})')
sys.exit(1 if fails else 0)
