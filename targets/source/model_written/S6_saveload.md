# Save and load for an orchard cooperative

A program simulates an orchard cooperative season by season, saves its state into a chunked binary format, loads it back, and loads an older-version save that is embedded in the program.

## State

- Cooperative: name, current season (integer), treasury (cents, signed 32-bit).
- Farms: id, name, area in ares, soil (0 loam, 1 clay, 2 sand).
- Trees: id, farm id, species (0 apple, 1 pear, 2 cherry, 3 plum), age in years, health 0..100, last yield in kg.
- Workers: id, name, farm id, skill 1..5, wage per season in cents.
- Ledger: entries of season, amount in cents (signed), memo text.

All lists are kept in ascending id order (ledger in insertion order).

## File format, version 3 (current)

All integers little-endian. A string is a 1-byte length followed by that many ASCII bytes.

Header: the 4 ASCII bytes `ORCH`, version `u16`, number of chunks `u16`. Then the chunks. A chunk is a 4-byte ASCII tag, the payload length `u32`, then the payload.

A version 3 save writes exactly these five chunks in this order:

- `META`: season `u16`, cooperative name string, treasury `i32`.
- `FARM`: count `u16`, then per farm: id `u16`, name string, area `u16`, soil `u8`.
- `TREE`: count `u16`, then per tree: id `u32`, farm id `u16`, species `u8`, age `u8` (years), health `u8`, last yield `u16`.
- `WORK`: count `u16`, then per worker: id `u16`, name string, farm id `u16`, skill `u8`, wage `u16`.
- `LEDG`: count `u16`, then per entry: season `u16`, amount `i32`, memo string.

## Version 2 (older) and loading

Version 2 differs as follows: there is no `LEDG` chunk (the ledger loads empty); a `TREE` entry is id `u32`, farm id `u16`, species `u8`, age in **months** `u16`, last yield `u16` (no health); a `WORK` entry has no wage. On loading version 2: age in years = months / 12 (integer division), health = 80, wage = 900 + 150 × skill.

The loader must find chunks by tag, not by position (version 2 files order them differently), and must skip chunks whose tag it does not know, using the length. A file with a version other than 2 or 3, or a missing `META`, `FARM`, `TREE` or `WORK` chunk, is an error.

## One season

Apply in this order.

1. For each tree in id order compute its yield in kg:
   - base by species: apple 40, pear 30, cherry 18, plum 25;
   - maturity by age (before this season's ageing): age < 3 → 0; 3..5 → base / 2; 6..25 → base; > 25 → base × 2 / 3 (multiply first);
   - soil of its farm: yield = yield × (100 + m) / 100 with m = +10 for loam, 0 for clay, −20 for sand;
   - health: yield = yield × health / 100;
   - workers: with s = the sum of skills of the workers on the tree's farm, yield = yield × (100 + 2 × min(s, 10)) / 100.
   Each step uses integer division. Store the result as the tree's last yield.
2. Then for each tree: age += 1; health −= 3 for cherry, −= 1 otherwise; if any worker on its farm has skill ≥ 4, health += 2; clamp health to 0..100.
3. Revenue = sum over trees of yield × price, with price per kg in cents: apple 120, pear 150, cherry 400, plum 180. Wages = sum of all workers' wages. Treasury += revenue − wages. Append ledger entries (season, revenue, `harvest`) and (season, −wages, `wages`), using the season number before step 4.
4. Season += 1.
5. If treasury > 500000: plant one tree on the farm with the fewest trees (ties: lowest farm id) with id = highest tree id + 1, species = season % 4 (the new season number), age 0, health 100, last yield 0; treasury −= 25000; append ledger entry (season, −25000, `planting`) with the new season number.

## Initial world

Cooperative `Lindenhof`, season 1, treasury 200000.

Farms: (1, `Upper Field`, 120, loam), (2, `River Bend`, 80, clay), (3, `Sandhill`, 150, sand).

Trees (id, farm, species, age, health, last yield): (1, 1, apple, 12, 90, 0), (2, 1, apple, 4, 95, 0), (3, 1, pear, 30, 70, 0), (4, 2, cherry, 8, 85, 0), (5, 2, cherry, 2, 100, 0), (6, 2, plum, 15, 75, 0), (7, 3, apple, 20, 60, 0), (8, 3, pear, 6, 88, 0), (9, 3, plum, 40, 50, 0), (10, 1, cherry, 10, 92, 0), (11, 2, apple, 7, 81, 0), (12, 3, cherry, 5, 99, 0).

Workers (id, name, farm, skill, wage): (1, `Ada`, 1, 4, 1500), (2, `Bram`, 1, 2, 1100), (3, `Cleo`, 2, 5, 1800), (4, `Dov`, 3, 1, 900).

Ledger empty.

## Embedded version 2 save (219 bytes, hex)

```
4f524348020005004d4554410f0000000700084f6c64204d696c6c50c3000046
41524d2000000002000100084d696c6c706f6e643c000002000a4368616c6b20
526973655f0001574f524b1f0000000300010004456464610100030200044669
6e6e0200040300034775730200014e4f54451900000000017772697474656e20
6279206f72636861726420302e39005452454544000000060003000000010000
64001f00050000000100011e00000008000000020002fa000c00090000000200
03470014000b000000020000900119000c0000000100020c000000
```

## Program and output

A summary line has the form:
`RESULT summary <name> season=<s> treasury=<t> farms=<f> trees=<n> workers=<w> ledger=<l> ages=<sum of ages> health=<sum of health> yield=<sum of last yields>`

1. Build the initial world; print its summary.
2. Simulate 5 seasons; after each print `RESULT season <season number before increment> revenue=<r> wages=<w> treasury=<t> trees=<n>`.
3. Save as version 3; print `RESULT save bytes=<length> fnv=<FNV-1a of the bytes, 8 hex>`.
4. Load those bytes into a new, empty world; print its summary; save it again and print `RESULT reload same=<yes|no>` (yes if the bytes equal those of step 3).
5. Load the embedded version 2 save into a new world; print its summary; simulate 1 season (print the season line); save as version 3 and print `RESULT upgraded bytes=<length> fnv=<8 hex>`.
6. Try to load a copy of the step 3 bytes whose version field is changed to 4; print `RESULT badversion rejected` if the load fails, `RESULT badversion accepted` otherwise.

## Structure required

- Reading and writing of the primitives (u8, u16, u32, i32, string) are separate reusable classes or functions; one writer and one reader object are used for everything.
- Each chunk has its own save function and its own load function; the loader keeps a table from tag to load function.
