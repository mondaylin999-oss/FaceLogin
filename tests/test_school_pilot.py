"""The pilot reporter accepts only aggregate-safe, labeled outcomes."""

import csv

import pytest

from verify.school_pilot import FIELDS, main, read_attempts, summarize


def _write(path, rows, fields=FIELDS):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _row(kind, accepted, lighting="classroom", camera="webcam", age="under_12"):
    return dict(
        lighting=lighting,
        camera=camera,
        age_group=age,
        attempt_type=kind,
        accepted=str(accepted),
    )


def test_pilot_reports_both_error_types_and_spoofs(tmp_path, capsys):
    path = tmp_path / "pilot.csv"
    rows = (
        [_row("genuine", 1)] * 9
        + [_row("genuine", 0)]
        + [_row("impostor", 0)] * 9
        + [_row("impostor", 1)]
        + [_row("photo", 0)] * 9
        + [_row("photo", 1)]
        + [_row("video", 0)] * 10
        + [_row("genuine", 0, lighting="dim", camera="other")]
    )
    _write(path, rows)
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "genuine: 11 attempts; false rejects: 2 (18.18%)" in output
    assert "impostor: 10 attempts; false matches: 1 (10.00%)" in output
    assert "photo: 10 attempts; photo spoofs accepted: 1" in output
    assert "video: 10 attempts; video spoofs accepted: 0" in output
    assert "classroom / genuine: n=10, errors=1" in output
    assert "dim / genuine" not in output
    assert "suppressed cells:" in output


def test_incomplete_pilot_is_not_silent(tmp_path, capsys):
    path = tmp_path / "pilot.csv"
    _write(path, [_row("genuine", 1)])
    assert main([str(path)]) == 2
    assert "missing impostor, photo, video" in capsys.readouterr().out


@pytest.mark.parametrize(
    "fields, rows",
    [
        ((*FIELDS, "student_id"), [{**_row("genuine", 1), "student_id": "1"}]),
        (FIELDS, [_row("video", 2)]),
        (FIELDS, [_row("unknown", 1)]),
        (FIELDS, [_row("genuine", 1, age="Name With Spaces")]),
    ],
)
def test_rejects_identifiers_and_malformed_results(tmp_path, fields, rows):
    path = tmp_path / "pilot.csv"
    _write(path, rows, fields)
    with pytest.raises(ValueError):
        read_attempts(path)


def test_reporter_does_not_claim_approval():
    assert "not deployment approval" in summarize([_row("genuine", 1)])
