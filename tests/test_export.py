"""Tests of stage 3 (fnb_ais.export) on the excerpt in tests/data/raw."""
from datetime import date

import pandas as pd
import pytest

from fnb_ais import decode, export, preprocess

HERE = __import__('pathlib').Path(__file__).parent / "data"


@pytest.fixture(scope="module")
def stage3(tmp_path_factory):
    d = tmp_path_factory.mktemp("s3")
    decode.run(HERE / "raw", d, quiet=True, extended=True)
    for c in ("ClassA", "ClassB"):
        preprocess.run(d, d, c)
    summary = export.run(d, d / "out")
    f = d / "out" / "202304" / "vessel_info_by_range_2023-04-27_to_2023-04-28.csv"
    return summary, pd.read_csv(f, dtype=str, keep_default_na=False), d


def test_stage1_outputs_unchanged_by_extended(stage3):
    import filecmp
    _, _, d = stage3
    for name in decode.OUTPUT_FILES.values():
        assert filecmp.cmp(d / name, HERE / "expected" / name, shallow=False)


def test_every_stage2_row_is_exported(stage3):
    s, df, _ = stage3
    assert s["dynamic_joined_ClassA"] == s["dynamic_stage2_ClassA"]
    assert s["dynamic_joined_ClassB"] == s["dynamic_stage2_ClassB"]
    assert len(df) == s["records"] == (s["dynamic_stage2_ClassA"] + s["dynamic_stage2_ClassB"]
                                       + s["static_5"] + s["static_24A"] + s["static_24B"])


def test_columns_and_constant_fields(stage3):
    _, df, _ = stage3
    assert list(df.columns) == export.COLUMNS
    assert set(df.device) == {"Class A", "Class B"}
    assert (df.alt == "").all() and (df.name == "").all() and (df.year == "").all()
    assert df.receiver_timestamp.str.endswith("UTC+0200").all()
    assert set(df[df.msg_type.isin(["1", "3", "18"])].accuracy) <= {"True", "False"}


def test_receiver_time_is_local_with_offset():
    cfg = dict(export.DEFAULTS)
    text, day, _ = export.receiver_timestamps(["20230115233000", "20230427090000"], cfg)
    assert list(text) == ["2023-01-15 23:30:00 UTC+0100", "2023-04-27 09:00:00 UTC+0200"]
    assert list(day) == [date(2023, 1, 15), date(2023, 4, 27)]


def test_repeated_october_hour_uses_fold():
    cfg = dict(export.DEFAULTS)
    text, _, instant = export.receiver_timestamps(["20231029023000", "20231029023000"], cfg,
                                                  [0, 1])
    assert list(text) == ["2023-10-29 02:30:00 UTC+0200", "2023-10-29 02:30:00 UTC+0100"]
    assert (instant.iloc[1] - instant.iloc[0]).total_seconds() == 3600


def test_skipped_march_hour_is_dropped():
    cfg = dict(export.DEFAULTS)
    _, _, instant = export.receiver_timestamps(["20230326023000"], cfg)
    assert instant.isna().all()


def test_fold_detected_in_raw_file(tmp_path):
    """A file whose appended minute and second restart is split into two occurrences."""
    src = (HERE / "raw" / "2023042709AIS.txt").read_text().splitlines()[:400]
    raw = tmp_path / "raw"
    raw.mkdir()
    lines = []
    for i, line in enumerate(src):
        mmss = "5930" if i < 200 else "0030"
        lines.append(line[:-4] + mmss)
    (raw / "2023102902AIS.txt").write_text("\n".join(lines) + "\n")
    out = tmp_path / "out"
    summary = decode.run(raw, out, quiet=True, extended=True)
    assert summary["files_with_restarted_minute_second"] == 1
    for name in ("extended_dynamic.csv", "extended_5.csv", "extended_24.csv"):
        ext = pd.read_csv(out / name)
        if len(ext):
            assert set(ext.fold) <= {0, 1}
    dyn = pd.read_csv(out / "extended_dynamic.csv")
    assert set(dyn.fold) == {0, 1}


def test_rot_conversion_keeps_127_codes():
    out = export.rot_to_degrees_per_minute([0, 5, -5, 126, 127, -127, float("nan")])
    assert list(out[:6]) == [0, 1, -1, 709, 127, -127]
    assert pd.isna(out.iloc[6])


def test_eta_not_available_is_empty():
    s = lambda *v: pd.Series(v)
    assert list(export.eta_text(s(4, 0), s(26, 0), s(17, 24), s(36, 60))) == ["04-26 17:36", ""]


def test_two_day_ranges():
    assert export.date_ranges(2023, 1)[-1] == (date(2023, 1, 31), date(2023, 1, 31))
    assert export.date_ranges(2024, 2)[-1] == (date(2024, 2, 29), date(2024, 2, 29))
    assert len(export.date_ranges(2023, 6)) == 15


def test_speed_not_available_is_empty(stage3):
    _, df, d = stage3
    dyn = df[df.msg_type.isin(["1", "3", "18"])]
    assert not (dyn.speed == "102.3").any()
    filtered = pd.concat([pd.read_csv(d / ("filtered_%s.csv" % c)) for c in ("ClassA", "ClassB")])
    assert (dyn.speed == "").sum() == filtered.speed.isna().sum()
