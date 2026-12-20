"""A comparison whose capture did not complete scores `2`, whatever else it found.

`DiffReport.exit_code` was `1 if regressions else 0`. An incomplete capture
withholds every absence finding and adds one `walk_incomplete`, which is in no
regression set -- so a capture of which nothing could be judged absent scored
`0`, and a gate reading the property passed it. The exit contract says `2` is
*could not complete* and that such a run is never clean; the report holds
`walk_complete` itself, so it is the report that can say so.

Reported from outside, with a reproduction; each cell below is a row of the
design's table, its answer the table's.
"""
from __future__ import annotations

import json
import pathlib
import re

from presence_audit import diff, report as writer, vocabulary
from presence_audit.conformance import (DeclarationSource, ReferenceVocabulary,
                                        SAMPLE_DECLARATION)


class _Point:
    def __init__(self, name, path, reading=40.0):
        self.name, self.path, self.reading = name, path, reading
        self.is_reading = reading is not None
        self.state, self.units, self.is_enabled = "good", None, True
        self.thresholds: dict = {}


class _Capture:
    def __init__(self, points, complete=True, errors=()):
        self._points, self.complete, self.errors = points, complete, errors
        self.captured_at = "2026-12-17T00:00:00Z"

    @property
    def points(self):
        return list(self._points)


class _OwnKind(ReferenceVocabulary):
    """A vocabulary that scores a kind of its own as a regression."""

    regression_kinds = ("own_regression",)

    def capture_findings(s, capture):
        return [diff.Finding("own_regression", "line1.spindle", "the vocabulary's own")]


ONE = {"assets": [{"id": "line1", "type": "mill", "tags": {
    "spindle": {"node": "line1.spindle", "class": "speed"}}}]}


def _compare(declaration, capture, vocabulary=None):
    return diff.compare(DeclarationSource(declaration), capture,
                        vocabulary=vocabulary or ReferenceVocabulary())


def _c1():
    return _compare(SAMPLE_DECLARATION, _Capture([], False, (("/subtree", "timed out"),)))


def _c2():
    return _compare(SAMPLE_DECLARATION, _Capture([], False))


class TestAnIncompleteCapture:

    def test_c1_one_recorded_error_and_nothing_else_scores_two(self):
        assert _c1().exit_code == 2

    def test_c2_no_error_recorded_and_nothing_else_scores_two(self):
        assert _c2().exit_code == 2

    def test_c4_a_regression_on_an_incomplete_capture_still_scores_two(self):
        """2 outranks 1: *could not read* is a different claim from *worse*."""
        report = _compare(ONE, _Capture([_Point("line1.spindle", "/p/1", reading=None)],
                                        False, (("/x", "timed out"),)))
        assert [f.kind for f in report.regressions] == ["declared_unreadable"]
        assert report.exit_code == 2

    def test_c7_the_two_flags_agree(self):
        for report in (_c1(), _c2()):
            assert report.walk_complete is False and report.absence_withheld is True

    def test_the_json_writer_carries_two(self):
        payload = json.loads(writer.as_json(_c1()))
        assert payload["exit_code"] == 2
        assert payload["walk_complete"] is False


class TestACompleteCaptureIsScoredAsBefore:
    """The controls. Without them the cells above pass on a property that
    always says 2."""

    def test_c3_nothing_wrong_scores_zero(self):
        report = _compare({"assets": []}, _Capture([]))
        assert report.walk_complete is True and report.exit_code == 0

    def test_c5_a_regression_scores_one(self):
        report = _compare(ONE, _Capture([_Point("line1.spindle", "/p/1", reading=None)]))
        assert report.exit_code == 1

    def test_c6_a_vocabularys_own_regression_scores_one(self):
        own = _OwnKind()
        report = _compare(ONE, _Capture([_Point("line1.spindle", "/p/1")]), own)
        assert report.walk_complete is True and report.absence_withheld is False
        # Scored inside the vocabulary, as a caller holding one reads it.
        with vocabulary.using(own):
            assert [f.kind for f in report.regressions] == ["own_regression"]
            assert report.exit_code == 1


def test_the_readme_says_compare_scores_it():
    readme = (pathlib.Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8")
    section = re.search(r"^## The exit contract\n(.*?)(?=^## )", readme, re.S | re.M).group(1)
    assert "`DiffReport.exit_code` is `2` for a capture that did not complete" in section
