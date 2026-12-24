"""Step 1: decode hourly NMEA* files into 'interim' text files.

Input : hourly files named YYYYMMDDHHAIS.txt. Every line is one NMEA sentence followed by
        four digits mmss (minute and second of reception, added by the Raspberry Pi), e.g.
        !AIVDM,1,1,,B,4028jJ1vM=aTN09cHDGdgrg028B8,0*303630
Output: decoded_4.txt, decoded_123.txt, decoded_5.txt, decoded_18.txt, decoded_24A.txt, decoded_24B.txt
        and decode_summary.json (counts of every outcome) in the output directory.
        With --extended, also extended_dynamic.csv, extended_5.csv and extended_24.csv: the
        fields needed by stage 3 (fnb_ais.export) that the files above do not carry.

Usage : python -m fnb_ais.decode --raw-dir RAW_DIR --out-dir OUT_DIR [--config FILE] [--extended]
"""
import argparse
import csv
import json
import re
import sys
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from .ais_backend import pyAISm
from .config import load_config
from .rows import (format_row_4, format_row_123, format_row_5, format_row_18,
                   format_row_24A, format_row_24B)

OUTPUT_FILES = {'4': 'decoded_4.txt', '123': 'decoded_123.txt', '5': 'decoded_5.txt', '18': 'decoded_18.txt',
                '24A': 'decoded_24A.txt', '24B': 'decoded_24B.txt'}

# Extended output (stage 3). Headed CSV files; the files above are unchanged.
EXTENDED_FILES = {
    'dynamic': ('extended_dynamic.csv',
                ['reception_time', 'talker', 'type', 'mmsi', 'lat_key', 'lon_key',
                 'lat', 'lon', 'accuracy', 'fold']),
    '5': ('extended_5.csv',
          ['reception_time', 'talker', 'mmsi', 'ais_version', 'imo', 'callsign', 'shipname',
           'shiptype', 'to_bow', 'to_stern', 'to_port', 'to_starboard', 'month', 'day',
           'hour', 'minute', 'draught', 'destination', 'fold']),
    '24': ('extended_24.csv',
           ['reception_time', 'talker', 'part', 'mmsi', 'shipname', 'shiptype', 'callsign',
            'to_bow', 'to_stern', 'to_port', 'to_starboard', 'fold']),
}

# A backward jump of the appended minute and second larger than this (in seconds) marks the
# start of the second occurrence of a repeated local hour (clocks moved back in October).
FOLD_JUMP_SECONDS = 1800


def seconds_of_hour(mmss):
    """'mmss' -> seconds since the start of the hour, or None if not four digits."""
    mmss = mmss.strip()[:4]
    if len(mmss) != 4 or not mmss.isdigit():
        return None
    return int(mmss[:2]) * 60 + int(mmss[2:])


def extended_row(kind, data, reception_time, talker, part=None):
    """One row of the extended output, as a list matching EXTENDED_FILES[kind][1].

    lat_key and lon_key are the 5-decimal values written by rows.py; stage 3 uses them to join
    these rows to the filtered tables of stage 2. lat and lon keep the full precision.
    """
    if kind == 'dynamic':
        return [reception_time, talker, data['type'], data['mmsi'],
                '{:.5f}'.format(data['lat']), '{:.5f}'.format(data['lon']),
                repr(data['lat']), repr(data['lon']), data['accuracy']]
    if kind == '5':
        return [reception_time, talker, data['mmsi'], data['ais_version'], data['imo'],
                data['callsign'], data['shipname'], data['shiptype'], data['to_bow'],
                data['to_stern'], data['to_port'], data['to_starboard'], data['month'],
                data['day'], data['hour'], data['minute'], data['draught'],
                data['destination_20']]
    if part == 'A':
        return [reception_time, talker, 'A', data['mmsi'], data.get('shipname', ''),
                '', '', '', '', '', '']
    dims = ['to_bow', 'to_stern', 'to_port', 'to_starboard']
    if pyAISm.is_auxiliary_craft(data['mmsi']):
        values = [data.get('aux_' + k) for k in dims]
    else:
        values = [data.get(k) for k in dims]
    return [reception_time, talker, 'B', data['mmsi'], '', data.get('shiptype', ''),
            data.get('callsign', '')] + ['' if v is None else v for v in values]


def split_line(line):
    """Split a logged line into (sentence, mmss).

    The usual layout after '*' is two checksum digits followed by four mmss digits. If fewer
    than six characters follow the '*' (a checksum cut to one digit), the sentence keeps one
    checksum digit only. The trailing newline is part of `mmss` and is removed by the caller.
    """
    star = line.find('*')
    if len(line[star + 1:-1]) < 6:
        return line[0:star + 2], line[star + 2:]
    return line[0:star + 3], line[star + 3:]


def has_short_tail(line):
    """True if fewer than six characters follow the '*' (see split_line)."""
    return len(line[line.find('*') + 1:-1]) < 6


def payload_bits(sentence):
    """Payload of a sentence as a string of bits (6 bits per character)."""
    return pyAISm.decod_payload(pyAISm.get_payload(sentence))


def screen_sentence(sentence):
    """Decide whether a sentence is passed to the decoder.

    Returns (ok, reason). Reasons: 'not_aivdm_or_aivdo', 'malformed_sentence',
    'empty_payload', 'type5_single_sentence_168_bits'. A message of type 5 needs 424 bits
    (two sentences); a single-sentence type 5 with 168 bits is truncated and is dropped.
    """
    if pyAISm.get_msg_type(sentence) not in ('!AIVDM', '!AIVDO'):
        return False, 'not_aivdm_or_aivdo'
    try:
        bits = payload_bits(sentence)
    except IndexError:
        return False, 'malformed_sentence'
    if bits == '':
        return False, 'empty_payload'
    if int(bits[0:6], 2) == 5 and len(bits) == 168:
        return False, 'type5_single_sentence_168_bits'
    return True, None


def part_of_message_24(sentence):
    """'A' or 'B' for a type 24 message, from the part-number bits."""
    return 'B' if payload_bits(sentence)[38:40] == '01' else 'A'


def decode_file(path, outputs, analysed_types, counts, extended=None):
    """Decode one hourly file; write rows to `outputs`; update the Counter `counts`.

    `extended`, if given, maps 'dynamic', '5' and '24' to csv writers (see EXTENDED_FILES).
    The extended rows also carry `fold`: 0, or 1 after the appended minute and second have
    restarted within the file (second occurrence of the repeated hour in October, see
    FOLD_JUMP_SECONDS). Stage 3 uses it to assign the UTC offset.
    """
    hour_prefix = path.name[0:10]
    fold, previous = 0, None
    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
        for line in fh:
            counts['lines_read'] += 1
            sentence, mmss = split_line(line)
            if has_short_tail(line):
                counts['lines_with_fewer_than_6_chars_after_star'] += 1
            reception_time = (hour_prefix + mmss).rstrip('\n')
            current = seconds_of_hour(mmss)
            if current is not None:
                if not fold and previous is not None and current < previous - FOLD_JUMP_SECONDS:
                    fold = 1
                    counts['files_with_restarted_minute_second'] += 1
                previous = current

            ok, reason = screen_sentence(sentence)
            if not ok:
                counts['skipped_' + reason] += 1
                continue
            try:
                data = pyAISm.decod_ais(sentence.strip())
            except Exception as exc:
                counts['decoder_exception_' + type(exc).__name__] += 1
                continue
            if len(data) == 1:
                if 'none' in data:
                    counts['multipart_fragment_waiting_for_next_sentence'] += 1
                else:
                    counts['type_not_supported_by_decoder_%d' % data['type']] += 1
                continue

            kind = data['type']
            talker = sentence[1:6]
            if kind not in analysed_types:
                counts['decoded_but_not_written_type_%d' % kind] += 1
                continue
            if kind == 4:
                outputs['4'].write(reception_time + format_row_4(data))
                counts['written_4'] += 1
            elif kind in (1, 2, 3):
                outputs['123'].write(reception_time + format_row_123(data))
                counts['written_123'] += 1
                if extended:
                    extended['dynamic'].writerow(
                        extended_row('dynamic', data, reception_time, talker) + [fold])
            elif kind == 5:
                outputs['5'].write(reception_time + ',' + format_row_5(data))
                counts['written_5'] += 1
                if extended:
                    extended['5'].writerow(extended_row('5', data, reception_time, talker) + [fold])
            elif kind == 18:
                outputs['18'].write(reception_time + format_row_18(data))
                counts['written_18'] += 1
                if extended:
                    extended['dynamic'].writerow(
                        extended_row('dynamic', data, reception_time, talker) + [fold])
            elif kind == 24:
                if part_of_message_24(sentence) == 'A':
                    # Part A rows carry no reception time (as in the original scripts).
                    outputs['24A'].write(format_row_24A(data))
                    counts['written_24A'] += 1
                    if extended:
                        extended['24'].writerow(
                            extended_row('24', data, reception_time, talker, 'A') + [fold])
                else:
                    outputs['24B'].write(reception_time + ',' + format_row_24B(data))
                    counts['written_24B'] += 1
                    if extended:
                        extended['24'].writerow(
                            extended_row('24', data, reception_time, talker, 'B') + [fold])


def run(raw_dir, out_dir, cfg=None, pattern='*.txt', quiet=False, extended=False):
    """Decode every hourly file in `raw_dir`; return the counts as a dict.

    extended=True also writes the extended files used by stage 3 (EXTENDED_FILES).
    """
    cfg = cfg or load_config()
    analysed = set(cfg['analysed_message_types'])
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    counts = Counter()
    # pyAISm keeps the first part of a multipart message in a module-level variable; clear it
    # so that each run starts from the same state (runs in one process are independent).
    pyAISm.globPayload = ''
    files = sorted(p for p in raw_dir.glob(pattern) if p.is_file())
    with ExitStack() as stack:
        outputs = {k: stack.enter_context(open(out_dir / v, 'w', encoding='utf-8'))
                   for k, v in OUTPUT_FILES.items()}
        ext = None
        if extended:
            ext = {}
            for k, (name, header) in EXTENDED_FILES.items():
                fh = stack.enter_context(open(out_dir / name, 'w', encoding='utf-8', newline=''))
                ext[k] = csv.writer(fh)
                ext[k].writerow(header)
        for path in files:
            if not re.match(r'\d{10}', path.name):
                print('skipping %s: the name must start with YYYYMMDDHH' % path.name,
                      file=sys.stderr)
                continue
            if not quiet:
                print('decoding', path.name)
            counts['files_read'] += 1
            decode_file(path, outputs, analysed, counts, ext)

    summary = dict(sorted(counts.items()))
    with open(out_dir / 'decode_summary.json', 'w', encoding='utf-8') as fh:
        json.dump(summary, fh, indent=2)
        fh.write('\n')
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--raw-dir', required=True, help='folder with the hourly NMEA* .txt files')
    ap.add_argument('--out-dir', required=True, help='folder for the decoded files')
    ap.add_argument('--pattern', default='*.txt', help='file pattern (default: *.txt)')
    ap.add_argument('--config', help='TOML file (default: config/default.toml)')
    ap.add_argument('--quiet', action='store_true')
    ap.add_argument('--extended', action='store_true',
                    help='also write extended_*.csv, needed by stage 3 (fnb_ais.export)')
    args = ap.parse_args(argv)
    summary = run(args.raw_dir, args.out_dir, load_config(args.config), args.pattern, args.quiet,
                  args.extended)
    width = max(len(k) for k in summary) if summary else 0
    for key, value in summary.items():
        print('%-*s %8d' % (width, key, value))


if __name__ == '__main__':
    main()
