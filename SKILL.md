---
name: plans-vs-bid
description: Check a civil bid tab against its plan set (and optionally the contract) - every bid line gets MATCH / CHECK / DIFFERENT / MISSING FROM BID / NOT IN PLANS / SPEC OK / NOT CHECKED with the reason and the drawing crop behind it. Reads pipe labels, schedule tables, profile stations, keyed-note bubbles, keynote tags, legend symbols, quantity tags and shaded areas; storm, sewer, water, paving/concrete, site furnishings and contract pay items. Asks a few questions about a new firm's drafting style and remembers the answers. Never gives a false green. Use when someone wants to cross-check plans against a bid tab, audit bid quantities, find items missing from a bid, or check a bid schedule before bid day.
---

# Plans vs bid tab

The question: **did the bid capture every item, with the right quantity?** Run it in this order.

1. **Scan.** `py scripts/intake.py scan PLANS.pdf BIDTAB.pdf out/JOB [--spec CONTRACT.pdf] [--profile profiles/FIRM.json]`
   - If it prints `NOT SUPPORTED` (a scanned set), tell the user that one sentence and stop.
   - Otherwise tell the user the coverage line it prints ("checked 18 of 24 bid lines against the drawings ...").
   - Ask whether they have the contract / project manual: its Measurement & Payment section lets lump sums, hours and
     testing lines be checked too (`--spec`). Optional, never required.
2. **Ask the questions in `out/JOB/scan.json`** (0-10 of them) with AskUserQuestion, up to 4 per call, using each
   question's text and options exactly. They are about the user's own sheets ("Sheet 4 has 12 labels like `8" WM - 245 LF`:
   is that a pipe run?"; "Bid line 118 `TYPE F C&G`: which plan note is it?"). If there are none, skip this step.
   Never invent extra questions and never answer them yourself.
3. **Save the answers** as `{question id: chosen option}` in `out/JOB/answers.json`, then
   `py scripts/intake.py answer out/JOB/scan.json out/JOB/answers.json profiles/FIRM.json`.
   One profile per firm / drafting style: the next job from the same firm needs no questions.
4. **Run the check:** `py scripts/bidtab.py PLANS.pdf BIDTAB.pdf out/JOB --profile profiles/FIRM.json [--spec CONTRACT.pdf]`.
5. **Report:** the coverage line, then every DIFFERENT / MISSING FROM BID row, then the CHECK rows (each with its reason),
   then the output paths (`bid-check.html` to open, `bid-check.xlsx`). Say which rows used the user's answers (their
   reason ends with "[uses your answer ...]").
6. If coverage is still low, say so plainly and offer: "send the set and the drafting style can be added". Never pretend
   it read more than it did.

## Rules

- Answers only tell the tool **where** to read. A MATCH still needs the drawing's own numbers (tags, labels, symbols,
  tables) to agree with the bid. Measured lengths and areas are never a MATCH on their own.
- Keynote tags are a minimum (one tag can point at several items): fewer tags than the bid is CHECK, never DIFFERENT.
- Scope: US civil site and utility sets exported from CAD as vector PDFs. Not architecture, MEP or structural; not
  earthwork volumes; not scanned sets.

## Requirements

Python 3.10+, `pip install pymupdf openpyxl pillow`.
