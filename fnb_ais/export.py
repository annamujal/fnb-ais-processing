"""Stage 3: build the processed dataset (doi:10.34810/DATA2026 format) from stages 1 and 2.

Input : from stage 2 (fnb_ais.preprocess): filtered_ClassA.csv, filtered_ClassB.csv
        from stage 1 run with --extended (fnb_ais.decode): extended_dynamic.csv,
        extended_5.csv, extended_24.csv
Output: OUT_DIR/YYYYMM/vessel_info_by_range_YYYY-MM-DD_to_YYYY-MM-DD.csv (32 columns, one file
        per two local days) and export_summary.json.

Dynamic messages are the rows kept by stage 2; the extended file adds msg_type, accuracy and
the full-precision position. Static messages (5 and 24) are taken from the extended stage-1
files, so every received message is kept, as in the deposited dataset; the daily tables of
stage 2 (static_*.csv) are not used. The rules are listed in README.md ("Stage 3").

Usage : python -m fnb_ais.export --in-dir DIR --out-dir DIR [--config FILE]
"""
import argparse
import calendar
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .config import load_config

COLUMNS = ['mmsi', 'lat', 'lon', 'accuracy', 'receiver_timestamp', 'device', 'msg_type', 'eta',
           'course', 'speed', 'heading', 'alt', 'turn', 'status', 'ais_version', 'ship_type',
           'name', 'callsign', 'shipname', 'destination', 'imo', 'draught', 'to_bow',
           'to_stern', 'to_port', 'to_starboard', 'year', 'month', 'day', 'hour', 'minute',
           'second']

EMPTY_RANGE_NOTE = ('{{"end_date":"{end}","message":"No vessel information available for the '
                    'specified date range","start_date":"{start}"}}\n')

DEFAULTS = {
    'input_timezone': 'Europe/Andorra',
    'output_timezone': 'Europe/Andorra',
    'keep_aivdo': False,
    'empty_ranges': 'json',
}


# ---------------------------------------------------------------- conversions

def rot_to_degrees_per_minute(rot):
    """Raw AIS rate of turn (-127..127) -> degrees per minute, as in the processed dataset.

    sign(ROT) * round((ROT / 4.733)^2). The codes +-127 (turning faster than 5 deg per 30 s,
    no turn indicator) are kept as +-127. NaN (code -128, set by stage 2) stays NaN.
    """
    rot = pd.Series(rot, dtype='float64')
    converted = np.sign(rot) * np.round((rot / 4.733) ** 2)
    return converted.where(rot.abs() != 127, rot)


def format_degrees(x):
    """Decimal degrees with up to 6 decimals and no trailing zeros ('41.37318', '2.0')."""
    text = '{:.6f}'.format(x).rstrip('0')
    return text + '0' if text.endswith('.') else text


def receiver_timestamps(reception_time, cfg, fold=None):
    """14-digit reception times (YYYYMMDDHHMMSS) -> 'YYYY-MM-DD HH:MM:SS UTC+hhmm', local date
    and the time as a time-zone-aware value (for sorting).

    The times are read in cfg['input_timezone'], the time zone of the raw file names, and
    written in cfg['output_timezone']. In the local hour that occurs twice when clocks move
    back (October), `fold` tells the two occurrences apart: 0 for the first (summer time),
    1 for the second (winter time); see decode.FOLD_JUMP_SECONDS. Times that do not exist
    (the hour skipped in March) become NaT and are counted by run().
    """
    t = pd.to_datetime(pd.Series(reception_time).astype(str).values, format='%Y%m%d%H%M%S')
    if fold is None:
        fold = np.zeros(len(t), dtype=int)
    first_occurrence = np.asarray(fold, dtype=int) == 0
    t = pd.Series(t.tz_localize(cfg['input_timezone'], ambiguous=first_occurrence,
                                nonexistent='NaT'))
    t = t.dt.tz_convert(cfg['output_timezone'])
    text = t.dt.strftime('%Y-%m-%d %H:%M:%S UTC%z')
    return text, t.dt.date, t


def eta_text(month, day, hour, minute):
    """'MM-DD HH:MM' or '' when any component is 'not available' (0, 0, 24, 60)."""
    ok = (month.between(1, 12) & day.between(1, 31) & hour.between(0, 23)
          & minute.between(0, 59))
    text = (month.map('{:02d}'.format) + '-' + day.map('{:02d}'.format) + ' '
            + hour.map('{:02d}'.format) + ':' + minute.map('{:02d}'.format))
    return text.where(ok, '')


def _int_text(s):
    """Integers as text; NaN as ''."""
    return s.map(lambda v: '' if pd.isna(v) else str(int(v)))


def _float_text(s, fmt='{:.1f}'):
    return s.map(lambda v: '' if pd.isna(v) else fmt.format(v))


# ---------------------------------------------------------------- building the records

def dynamic_records(in_dir, cfg, summary):
    """Stage-2 dynamic rows of both classes joined to the extended stage-1 rows."""
    ext = pd.read_csv(in_dir / 'extended_dynamic.csv', dtype={'lat_key': str, 'lon_key': str})
    if not cfg['keep_aivdo']:
        ext = ext[ext.talker == 'AIVDM']
    ext = ext.drop_duplicates(subset=['reception_time', 'mmsi', 'lat_key', 'lon_key'])

    frames = []
    for mtype, device in (('ClassA', 'Class A'), ('ClassB', 'Class B')):
        path = in_dir / ('filtered_%s.csv' % mtype)
        if not path.exists():
            continue
        f = pd.read_csv(path)
        summary['dynamic_stage2_%s' % mtype] = len(f)
        f['lat_key'] = f['lat'].map('{:.5f}'.format)
        f['lon_key'] = f['lon'].map('{:.5f}'.format)
        f = f.merge(ext, how='inner', left_on=['date', 'mmsi', 'lat_key', 'lon_key'],
                    right_on=['reception_time', 'mmsi', 'lat_key', 'lon_key'],
                    suffixes=('', '_ext'))
        summary['dynamic_joined_%s' % mtype] = len(f)

        out = pd.DataFrame(index=f.index)
        out['reception_time'] = f['date'].astype(str)
        out['fold'] = f['fold'].astype(int)
        out['mmsi'] = f['mmsi'].astype(str)
        out['lat'] = f['lat_ext'].map(format_degrees)
        out['lon'] = f['lon_ext'].map(format_degrees)
        out['accuracy'] = f['accuracy'].map({1: 'True', 0: 'False'})
        out['device'] = device
        out['msg_type'] = f['type'].astype(str)
        out['course'] = _float_text(f['course'])
        out['speed'] = _float_text(f['speed'] / 10)
        out['heading'] = _int_text(f['heading'])
        out['second'] = f['second_sent'].astype(int).astype(str)
        if mtype == 'ClassA':
            out['turn'] = _float_text(rot_to_degrees_per_minute(f['turn']))
            out['status'] = _int_text(f['status'])
        frames.append(out)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def static_records(in_dir, cfg, summary):
    """Every message 5 and 24 of the extended stage-1 files."""
    frames = []
    s5 = pd.read_csv(in_dir / 'extended_5.csv', dtype=str, keep_default_na=False)
    if not cfg['keep_aivdo']:
        s5 = s5[s5.talker == 'AIVDM']
    summary['static_5'] = len(s5)
    if len(s5):
        out = pd.DataFrame(index=s5.index)
        out['reception_time'] = s5['reception_time']
        out['fold'] = s5['fold'].astype(int)
        out['mmsi'] = s5['mmsi']
        out['device'] = 'Class A'
        out['msg_type'] = '5'
        for col in ('ais_version', 'imo', 'callsign', 'shipname', 'destination', 'to_bow',
                    'to_stern', 'to_port', 'to_starboard', 'month', 'day', 'hour', 'minute'):
            out[col] = s5[col]
        out['ship_type'] = s5['shiptype']
        out['draught'] = _float_text(s5['draught'].astype(float))
        num = {k: s5[k].astype(int) for k in ('month', 'day', 'hour', 'minute')}
        out['eta'] = eta_text(num['month'], num['day'], num['hour'], num['minute'])
        frames.append(out)

    s24 = pd.read_csv(in_dir / 'extended_24.csv', dtype=str, keep_default_na=False)
    if not cfg['keep_aivdo']:
        s24 = s24[s24.talker == 'AIVDM']
    summary['static_24A'] = int((s24.part == 'A').sum())
    summary['static_24B'] = int((s24.part == 'B').sum())
    if len(s24):
        out = pd.DataFrame(index=s24.index)
        out['reception_time'] = s24['reception_time']
        out['fold'] = s24['fold'].astype(int)
        out['mmsi'] = s24['mmsi']
        out['device'] = 'Class B'
        out['msg_type'] = '24'
        for col in ('shipname', 'callsign', 'to_bow', 'to_stern', 'to_port', 'to_starboard'):
            out[col] = s24[col]
        out['ship_type'] = s24['shiptype']
        frames.append(out)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


# ---------------------------------------------------------------- writing

def date_ranges(year, month):
    """Two-day ranges of a month: (1,2), (3,4), ... ; the last one may have one day."""
    last = calendar.monthrange(year, month)[1]
    return [(date(year, month, d), date(year, month, min(d + 1, last)))
            for d in range(1, last + 1, 2)]


def write_ranges(records, out_dir, cfg, summary):
    """Write one CSV per two-day range for every month that has records."""
    files = 0
    for (year, month) in sorted({(d.year, d.month) for d in records['local_date']}):
        folder = out_dir / ('%04d%02d' % (year, month))
        folder.mkdir(parents=True, exist_ok=True)
        for start, end in date_ranges(year, month):
            name = 'vessel_info_by_range_%s_to_%s.csv' % (start, end)
            part = records[(records['local_date'] >= start) & (records['local_date'] <= end)]
            if part.empty:
                if cfg['empty_ranges'] == 'skip':
                    continue
                if cfg['empty_ranges'] == 'json':
                    (folder / name).write_text(EMPTY_RANGE_NOTE.format(start=start, end=end),
                                               encoding='utf-8')
                    files += 1
                    continue
            part[COLUMNS].to_csv(folder / name, index=False, lineterminator='\r\n')
            files += 1
    summary['files_written'] = files


def run(in_dir, out_dir, cfg=None):
    cfg = cfg or load_config()
    opts = dict(DEFAULTS, **cfg.get('export', {}))
    in_dir, out_dir = Path(in_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {}

    records = pd.concat([dynamic_records(in_dir, opts, summary),
                         static_records(in_dir, opts, summary)], ignore_index=True)
    stamp, local_date, instant = receiver_timestamps(records['reception_time'], opts,
                                                     records['fold'])
    records['receiver_timestamp'] = stamp.values
    records['local_date'] = local_date.values
    records['instant'] = instant.values
    summary['records_in_second_occurrence_of_repeated_hour'] = int(records['fold'].sum())
    summary['dropped_nonexistent_local_time'] = int(records['instant'].isna().sum())
    records = records[records['instant'].notna()]
    records = records.sort_values('instant', kind='stable')
    for col in COLUMNS:
        if col not in records:
            records[col] = ''
    records[COLUMNS] = records[COLUMNS].fillna('')
    summary['records'] = len(records)

    write_ranges(records, out_dir, opts, summary)
    with open(out_dir / 'export_summary.json', 'w', encoding='utf-8') as fh:
        json.dump(summary, fh, indent=2)
        fh.write('\n')
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--in-dir', required=True,
                    help='folder with filtered_*.csv (stage 2) and extended_*.csv (stage 1)')
    ap.add_argument('--out-dir', required=True, help='folder for the YYYYMM/ folders')
    ap.add_argument('--config', help='TOML file (default: config/default.toml)')
    args = ap.parse_args(argv)
    for key, value in run(args.in_dir, args.out_dir, load_config(args.config)).items():
        print('%-34s %10d' % (key, value))


if __name__ == '__main__':
    main()
