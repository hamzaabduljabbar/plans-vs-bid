# Plans vs bid tab

**Did the bid capture every item, with the right quantity?** Give it the plan set and the bid tab (and, if you have it, the contract). Every bid line is put next to what the drawings show, and every disagreement is flagged with the drawing behind it.

Estimators spend hours cross-checking plans against the bid tab and still miss things. This does the first pass in minutes, and it is built to **never give a false green**: a line is MATCH only when the drawing's own numbers prove it.

```
python scripts/bidtab.py PLANS.pdf BIDTAB.pdf out/myjob [--spec CONTRACT.pdf] [--profile profiles/firm.json]
```

Output: `bid-check.html` (every bid line on the left, problems first; the numbers, the reason and the drawing crops on the right), `bid-check.xlsx` and `bid-check.json`. A real example is in [`examples/lincoln-ave/`](examples/lincoln-ave/).

Works as a Claude skill too: see [SKILL.md](SKILL.md).

## Status of each bid line
| Status | Meaning |
|---|---|
| MATCH | counts equal; pipe length within 5% or 10 LF (bid length is payable length, rounded) |
| CHECK | pipe length 5-15% apart, class split off, or material differs |
| DIFFERENT | count differs, or pipe length more than 15% apart |
| MISSING FROM BID | the plans show it, no bid line covers it |
| NOT IN PLANS | a bid line the plan labels don't show |
| SPEC OK | not provable from drawings (lump sums, hours, testing): the contract defines the pay item and its unit agrees |
| NOT CHECKED | nothing on the drawings or in the contract to check it against: listed with the reason so nothing drops out silently |


Pipes are totalled by size from the printed labels, across all sheets, and split by class where the labels say so (`15"C5`). Elliptical pipes match by any of their sizes (`29"x45" (36" EQUIV)`). Existing structures are not counted as new work. Output: `bid-check.xlsx` and `bid-check.html` (drawing crops behind every line).

**Built to never give a false green.** A line is MATCH only when the plans prove it. When the evidence is ambiguous, it is CHECK with the reason: a class or material the plans don't confirm, a label printed several times that may be several pipes, a removal note on two sheets, a quantity cell that can't be read, a pipe table that lists less than the drawings show, or only some sheets read. 21 false-MATCH cases from an independent review are in `tests/test_false_match.py`.

Tested on six public projects, each with its real bid tab, in three drawing styles:

| Project | Plan style | Storm lines checked | Result |
|---|---|---|---|
| Ogden UT, Childs Ave | Civil 3D labels | 5 | all MATCH |
| Ogden UT, 28th St | Civil 3D labels | 7 | 6 MATCH (incl. 45" elliptical, checked against the plan's "29"X45" ELLIPTICAL" note); 15" is CHECK by design: its LF agrees, but 436 LF has no class printed and no general note states the default class, so the class 3/5 split can't be confirmed from the plans |
| Ogden UT, Detention to 1100 N | Civil 3D labels | 11 | all MATCH |
| Ogden UT, Mt Ogden Park | Civil 3D labels | 5 | 4 MATCH, 1 real flag: 12" PVC bid 70 LF, plans label 43.34 LF and show an unlabelled third tie-in |
| Peoria IL, 2025 Storm Sewer Repairs | "REMOVE ... AND REPLACE WITH 40 L.F. OF ... 12"" notes, IDOT pay items | 14 | all MATCH, pipe removals included (12" 453 = 453, 15" 227 = 227) |
| Des Moines IA, McHenry Park | structure + pipe schedule tables, SUDAS codes | 6 | 3 MATCH, 3 flags: the bid has 2 SW-512 intakes and 160 LF of 6" storm, the tables list 1 and 104 LF (the second, spray-ground intake is only drawn as a detail); 1 cleanout with no bid line |

**Water and sewer lines.** Utility sheets rarely label each valve, hydrant or meter. They use one of two conventions, and the check reads both:
- **Keyed-note bubbles.** A numbered list ("19 INSTALL NEW WATER METER ASSEMBLY AND TAP"), with a bubble carrying that number at every item. The count is the number of bubbles; the list's own bubble isn't counted. When each bubble carries a quantity tag ("(43) 169 lf", "(41) 1 ea"), the tags are summed.
- **Station-tagged fitting callouts**, such as "STA 9+08.18 8"X8" CROSS FL (4) 8" GATE VALVE". Legend lines without a station are never counted.

Bid lines are matched by what the item **is**:
- the action (new / remove / relocate / salvage / adjust / connect)
- the item (gate valve, hydrant, meter, manhole…)
- the system (water / sewer / storm)
- the size: 5' SSMH = 60"

A sewer manhole is never matched to a storm manhole.

Anything uncertain is CHECK with the reason:
- the same long run tagged in two views ("640 lf" in the plan and an inset)
- two bubbles of one note right next to each other (probably one item bubbled twice)
- a tag almost as close to another note's bubble
- valve-count gaps that equal the hydrant count (the 6" valve is usually paid inside the hydrant assembly)
- water main drawn with no length printed

| Project (Ogden UT, public) | Water / sewer lines checked | Result |
|---|---|---|
| 28th St | 7 | 5 MATCH (meters, 8" valves, hydrants in/out, main connections). Remove valve box: bid 9, plans bubble 7. The 8" main has no printed length. |
| Lincoln Ave 25th–26th | 15 | 10" SDR 381 = 381, 8" SDR 100 = 100, 5' SSMH, cleanouts, butterfly/gate valves, raise & collar, relocate meters all MATCH. 4' SSMH: plans bubble 2 (STA 14+78, 11+37), bid 1. 12" DI: 640 lf tagged in two views → CHECK. |
| Jefferson / 32nd / Orchard | 13 | 8" gate 7 = 7, 12" butterfly 3 = 3, 16" butterfly 4 = 4 (callouts say "BF VALVE"), hydrants, valve boxes, casings MATCH. Meters: bid 42, plans 25 new + 18 relocate-and-install-new = 43. |
| 4275 S | 7 | Meters and gate valves MATCH. 6" valves 5 vs 2 = the 3 hydrant tees → CHECK. Hydrants: one bubbled twice → CHECK. |

Test: `python -I tests/test_utility.py`.

**Labels with a size but no length (`18" RCP`).** The length is measured from the drawn pipe line between two named structures, using the sheet's graphic scale bar (never the written `1"=20'`). **A measured length is never trusted for a MATCH**: it can only give CHECK or DIFFERENT, and the reason says "MEASURED" so a person confirms those runs. Why: in a blind test on real sets (printed lengths hidden, `tests/blind_measure.py`), Peoria's 13 measured runs came out a median 20% long (two wildly off), the four Ogden sets measured nothing (traces did not close or no scale bar), and York's 4 runs were within -6% to +12% of the nearest printed length. Measured runs are also left out when the label is grey (existing work), copies on different sheets disagree, or a printed label of the same size and similar length exists (no double count).

---


## Requirements

Python 3.10+, `pip install pymupdf openpyxl pillow`. Tests: `python -I tests/test_intake.py` (and the others in `tests/`). The public test sets are listed with their download links in `test-drawings/*.md`.

## License

MIT
