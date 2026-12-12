# Worked example: Lincoln Ave 25th–26th St (Ogden, Utah, 2025)

A real public sewer + waterline + roadway job: the city's plan set, the bid tab it went out with, and the contract. Nothing was planted.

```
python scripts/bidtab.py lincoln-plans.pdf lincoln-bidtab.pdf examples/lincoln-ave --spec lincoln-contract.pdf
```

- `bid-check.xlsx`: one row per bid line, colour-coded, with the reason for each status.
- `bid-check.html`: the same rows, with the drawing crop behind every line.

## What it found

| Bid line | Plans | Bid | Status |
|---|---|---|---|
| 8" fireline reinstatement | 4 (bubble 34 at four stations, each "1 ea") | 1 | DIFFERENT |
| 4' sewer manhole | 2 (STA 14+78 and 11+37) | 1 | DIFFERENT |
| Paver restoration | 74 SF (30 + 20 + 14 + 10) | 100 SF | DIFFERENT |
| Roadbase | about 358 CY needed under the bid's own 3"/8" and 4"/12" surface lines | 1,000 CY | CHECK: ask what the extra base is for |
| 3" HMA / 8" UTBC | 13,490 SF tagged (13,000 printed in two views, counted once); 13,761 SF measured from the shaded areas | 14,000 SF | CHECK |
| 3" "warped" HMA | 1,070 SF tagged; 1,072 SF measured | 1,070 SF | MATCH |

It also has dozens of MATCH lines (pipes, manholes, valves, fittings, concrete) and every lump sum checked against the contract's payment section.

The sources are public on ogdencity.gov (plans: DocumentCenter/View/34074, bid tab: 34389, contract: 34072).
