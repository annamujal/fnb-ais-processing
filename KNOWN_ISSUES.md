# Known issues

The pipeline has three stages (see `README.md`): 1 decoding, 2 filtering and 3 export to the
format of the processed dataset (doi:10.34810/DATA2026). The data and the processing criteria
are described in the accompanying article (see `README.md`, How to cite); only the points where
the code, the deposited data and the article differ are listed here, grouped by where they apply.
**A**: differences between the intermediate files of stages 1–2 and DATA2026, and how stage 3
handles them.
**B**: properties of DATA2026 that users should know.
**C**: behaviour of stages 1–2 only, kept on purpose because fixing it would change outputs
already produced.

## A. Stages 1–2, DATA2026 and stage 3

| # | Item | Stages 1–2 (intermediate files) | DATA2026 | Stage 3 (`fnb_ais.export`) |
|---|---|---|---|---|
| A1 | Static messages (5, 24) | one row per MMSI and day; dimensions (and IMO, Class A) replaced by the per-MMSI mode | every received message kept as one row; no mode replacement (dimensions can vary within an MMSI) | as DATA2026: reads `extended_5.csv` and `extended_24.csv`, not `static_*.csv` |
| A2 | Message 24 part A | written without reception time | own `receiver_timestamp` | as DATA2026 |
| A3 | Speed | 1/10 knot | knots | as DATA2026 |
| A4 | ROT | raw AIS code (-127…127) | degrees per minute (see B2) | as DATA2026 |
| A5 | Latitude / longitude | 5 decimals | up to 6 decimals | as DATA2026 (full precision from `extended_dynamic.csv`) |
| A6 | Destination | 19 characters (bits 302-420); commas removed | 20 characters; commas kept (quoted CSV field) | as DATA2026 |
| A7 | Ship name | padded to 20 characters | trailing spaces removed | as DATA2026 |
| A8 | Auxiliary craft (MMSI 98xxxxxxx), message 24B | dimensions written as `*` | dimensions as decoded | as DATA2026 (bits 132-161 read as dimensions) |
| A9 | Fields not in `decoded_*.txt` | — | `accuracy`, `callsign`, `ais_version`, ETA (`eta`, `month`, `day`, `hour`, `minute`) | from `extended_*.csv` (`decode --extended`) |
| A10 | Row order | in order of reception | not always chronological (B6) | sorted by reception time |
| A11 | `!AIVDO` (own transponder, MMSI 224187000) | decoded with `!AIVDM` | left out | left out (`keep_aivdo = false`), as in DATA2026 and the article |

Stage 3 has been checked against the rules derived from DATA2026, not record by record against
DATA2026. A record-level comparison for one day, raw and processed, would also settle B1.

## B. Properties of DATA2026

1. **Clock changes in `receiver_timestamp`.** The raw file names and the appended minute and
   second are in the receiver's local time (CET/CEST; see the article). In the local hour that
   occurs twice in October (02:00–02:59), both occurrences are written to the same raw file and
   share the same local time stamps. Stage 3 separates them at the restart of the appended minute
   and second (`fold`) and gives each its UTC offset. If no record of one of the two occurrences
   reaches the file (receiver stopped during that hour), the restart cannot be detected and the
   whole file is read as the first occurrence (+0200). The hour skipped in March has no raw file
   and is not a data gap.
2. **ROT codes ±127 are kept as `127.0` / `-127.0`**. They mean 'turning faster than 5° per 30 s,
   no turn indicator', not 127 °/min. Other
   values are in degrees per minute, rounded to integers (-709 to 709), and -128 ('not
   available') is left empty.
3. **`second` keeps the special codes 60–63** (60: not available; 61: manual input; 62: dead
   reckoning; 63: positioning system inoperative). They must be excluded
   before computing time differences between `second` and `receiver_timestamp`.
4. **`mmsi` is stored as an integer**, so leading zeros are lost. Coast stations (MMSI 00MIDxxxx)
   appear with 7 digits, and a few rows have MMSI `0` or 4 digits.
5. **Ranges without data are exported as a JSON note**, not as a CSV with a header (for example
   21–31 January 2023). Readers should skip files whose first character is `{`.
6. **Rows are not strictly chronological** within a file.
7. **Format details that differ from the article's description of the variables:**
   - `accuracy` is `True`/`False`;
   - `device` is `Class A`/`Class B`;
   - `receiver_timestamp` is `YYYY-MM-DD HH:MM:SS UTC+hhmm`, which is not ISO 8601;
   - `year` is always empty, because AIS ETA has no year;
   - `eta` is empty when any ETA component is 'not available'.

## C. Stages 1–2 only (kept on purpose)

1. **Destination is cut at 19 characters** and read from payload bits 302-420
   (`ais_backend.py`); the AIS field is 20 characters at bits 302-422 (see A6).
2. **Empty-payload sentences** (about a quarter of the lines in a sample hour) are skipped
   without being decoded. They are counted as `skipped_empty_payload` in `decode_summary.json`.
3. **Static data are replaced by the per-MMSI mode** over the whole processed period
   (dimensions, and IMO for Class A), not only outliers (see A1).
4. **Speed is written in 1/10 knot and ROT as the raw AIS code**; no unit conversion is applied
   (see A3, A4).
5. **Message 24 part A rows carry no reception time** (see A2).
6. **Ship names** keep trailing padding; destination commas are removed; auxiliary craft
   (MMSI 98xxxxxxx) get `*` as dimensions (see A6–A8).
7. **`!AIVDO` sentences are decoded** together with `!AIVDM` (see A11).
8. **Repeated October hour in stage 2.** `decoded_*.txt` and `filtered_*.csv` carry the local
   time without `fold`, so in that hour a record of the second occurrence with the same minute,
   second, MMSI and position as one of the first is removed as a duplicate (see B1).
