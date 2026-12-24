# FNB-UPC AIS processing

Code that turns the raw NMEA* files of the Barcelona School of Nautical Studies (FNB-UPC) AIS
station (doi:10.34810/DATA3419) into the processed AIS dataset (doi:10.34810/DATA2026).

The station, the datasets, the input format, the decoding and filtering criteria and the
variables of the processed dataset are described in the accompanying article (see
[How to cite](#how-to-cite)), which is not repeated here:

| Topic | Section of the article |
|---|---|
| Raw NMEA* files: naming, appended reception time, sentence prefixes | Data Record, *Raw NMEA\* Data* |
| Decoded message types, filtering criteria, 'not available' values | Methods |
| Processed files: folders, file names, variables and units | Data Record, *Processed AIS Data* |
| Quality checks and limitations of the data | Technical Validation |

This file covers how the code implements those steps. `KNOWN_ISSUES.md` lists where the code,
the deposited data and the article differ.

## Pipeline

| Stage | Code | Output |
|---|---|---|
| 1. Decoding | `fnb_ais.decode` | `decoded_*.txt` (+ `extended_*.csv` with `--extended`) |
| 2. Filtering | `fnb_ais.preprocess` | `filtered_*.csv`, `static_*.csv` |
| 3. Export | `fnb_ais.export` | `YYYYMM/vessel_info_by_range_*.csv` |

Stages 1–2 write intermediate files. Stage 3 starts from them and writes the format of the
processed dataset, which the station's PostgreSQL database also serves to the web portal
https://ais.fnb.upc.edu.

## Usage
    pip install -r requirements.txt            # Python >= 3.11
    python -m fnb_ais.fetch_pyaism             # downloads pyAISm from GitHub (pinned commit)
    python -m fnb_ais.decode     --raw-dir data/raw --out-dir data/interim --extended
    python -m fnb_ais.preprocess --interim-dir data/interim --out-dir data/interim --class ClassA
    python -m fnb_ais.preprocess --interim-dir data/interim --out-dir data/interim --class ClassB
    python -m fnb_ais.export     --in-dir data/interim --out-dir data/processed
    pytest

- `decode` writes `decoded_{4,123,5,18,24A,24B}.txt` and `decode_summary.json`, which counts
  every outcome (written, skipped, undecodable). With `--extended` it also writes
  `extended_dynamic.csv`, `extended_5.csv` and `extended_24.csv`. These hold the fields that the
  `decoded_*.txt` files leave out and stage 3 needs: message type, position accuracy,
  full-precision position, AIS version, call sign, ETA, the 20-character destination, the
  reception time of message 24 part A, and `fold`, which marks the records received after the
  appended minute and second restart within a file (the second occurrence of the local hour
  repeated in October). The `decoded_*.txt` files are the same with or without `--extended`.
- `preprocess` writes `filtered_<Class>.csv`, `static_<Class>.csv` and a summary of the rows
  removed at each step.
- `export` writes the monthly folders and `export_summary.json` (rows read and written).

Parameters are in `config/default.toml`. The values for stages 1–2 (message types, geographic
box, 'not available' codes) are those of the article's Methods. The `[export]` section sets the
input and output time zones, whether to keep `!AIVDO` sentences, and how to write two-day
ranges without data.

## Units of the intermediate files (stages 1–2)
Speed: 1/10 knot, as decoded; ROT: raw AIS code (Class A); course and heading: degrees;
lat/lon: decimal degrees (5 decimals); dimensions: metres.

## Stage 3: implementation details
Dynamic records are the rows kept by stage 2 (`filtered_*.csv`). They are joined on reception
time, MMSI and position to `extended_dynamic.csv` to add the fields that stage 2 does not
carry. Static records are taken from `extended_5.csv` and `extended_24.csv`. Every received
message is kept, so the daily tables of stage 2 (`static_*.csv`) are not used (item A1). Parts
A and B of message 24 are written as separate rows, each with its own reception time.

Each file covers two local days, and the last file of a month with an odd number of days covers
one day. Rows are written in order of reception (in UTC, so the repeated October hour stays in
order). A range without records gives a file that holds
only a JSON note (item B5; `empty_ranges`).

## Licence
MIT (see `LICENSE`). The decoder pyAISm (MIT, P. Payen) is downloaded from GitHub and is not
redistributed here. See `NOTICE.md` for third-party code.

## Layout
    fnb_ais/decode.py          stage 1: NMEA* -> decoded_*.txt (+ extended_*.csv)
    fnb_ais/preprocess.py      stage 2: decoded_*.txt -> filtered_*.csv, static_*.csv
    fnb_ais/export.py          stage 3: filtered_*.csv + extended_*.csv -> vessel_info_by_range_*.csv
    fnb_ais/ais_backend.py     loads pyAISm from external/ and applies three run-time changes
    fnb_ais/fetch_pyaism.py    downloads pyAISm from GitHub (pinned commit, SHA-256 checked)
    fnb_ais/rows.py            output row formats of stage 1
    config/default.toml        parameters
    tests/                     regression tests (stages 1-3) and a 3000-line excerpt of one hour
    KNOWN_ISSUES.md, NOTICE.md, CITATION.cff, LICENSE
`pip install -e .` also installs the commands `fnb-ais-fetch-pyaism`, `fnb-ais-decode`,
`fnb-ais-preprocess` and `fnb-ais-export`. The tests need pyAISm to be downloaded first.

## How to cite
If you use this code or the data it produces, please cite the article:

Mujal-Colilles, A., Uyà, À., Cardona, A., Graells, F. X., Castells-Sanabra, M., Fonollosa, J. &
Llull, T. Northwestern Mediterranean raw AIS dataset for maritime transport analysis.
*Scientific Data* (under review). DOI to be added upon publication.

and the datasets: raw NMEA* messages, https://doi.org/10.34810/DATA3419 (version 2.0);
processed AIS data, https://doi.org/10.34810/DATA2026 (version 4.0). `CITATION.cff` gives the
full references.
