"""Every live point pairs once, and a declaration that reads nothing never takes
one from a declaration that does.

The pairing kept the FIRST point at each name. Two false reports followed, and
both put `declared_absent` on a point that was in the capture and reading:

1. A declaration that names one point twice -- two parts that can fill one
   position, declared in one record -- against a capture holding two points
   under that name. The first declaration took the first point; the second
   found it claimed and nothing else under the name.
2. A declaration with a non-reading entry under the same name as the point it
   refers to, listed first, against a capture with that one point. The entry
   that reads nothing took it.

Reported from outside with a patch and five tests (cells a1, a2, a3, a4, a7
below, taken with the design's corrections); the other cells are the design's
table, each answer the table's.
"""
from __future__ import annotations

import pytest

from presence_audit import vocabulary as V
from presence_audit.conformance import (
    SAMPLE_CAPTURE, SAMPLE_DECLARATION, Capture, DeclarationSource, ReferenceVocabulary,
)
from presence_audit.diff import compare


@pytest.fixture(autouse=True)
def _vocabulary():
    V.reset()
    V.register(ReferenceVocabulary())
    yield
    V.reset()


def _kinds(report, kind):
    return [f for f in report.findings if f.kind == kind]


class _Point:
    """A live point whose name and path differ, which the kit's stand-in
    cannot express: two points under one name need two paths."""

    def __init__(self, name, path, reading=1.0, thresholds=None):
        self.name, self.path, self.reading = name, path, reading
        self.is_reading, self.state = reading is not None, "good"
        self.thresholds = dict(thresholds or {})
        self.units, self.is_enabled = None, True


class _Capture:
    def __init__(self, points, complete=True, errors=()):
        self.points, self.captured_at = points, "2026-12-17T00:00:00Z"
        self.complete, self.errors = complete, errors


class _Threshold:
    def __init__(self, value):
        self.bound, self.level, self.value = "upper", "critical", value


class _Declared:
    """A declared point carrying thresholds, which the kit's stand-in does not."""

    def __init__(self, tag, name, upper):
        self.name, self.type, self.display_name = name, "speed", f"line1.{tag}"
        self.source, self.expects_reading, self.disabled = "register.yaml", None, False
        self.thresholds, self.is_templated = (_Threshold(upper),), False


class _Declaration:
    def __init__(self, points):
        self.points = points
        self.sources, self.anomalies, self.unreadable = ("register.yaml",), (), ()


class TestANonReadingEntryDoesNotTakeThePoint:
    DECLARATION = {"assets": [{"id": "line1", "type": "mill", "tags": {
        "loop":    {"node": "line1.spindle", "class": "controller"},
        "spindle": {"node": "line1.spindle", "class": "speed"}}}]}
    CAPTURE = {"samples": [{"t": "2026-12-17T00:00:00Z", "nodes": {
        "line1.spindle": {"v": 1490.0, "q": "good"}}}]}

    def test_a1_the_point_that_reads_is_paired(self):
        report = compare(DeclarationSource(self.DECLARATION), Capture(self.CAPTURE))
        assert _kinds(report, "declared_absent") == [], (
            "the spindle is in the capture and reading; the control entry that "
            "names it as input took it")
        [match] = [m for m in report.matches if m.declared.type == "speed"]
        assert match.live.name == "line1.spindle"

    def test_a2_the_report_keeps_declaration_order(self):
        """Readers pair first; the matches still come back in the order they
        were declared. The non-reading entry is declared first and has a point
        of its own, so the order is visible."""
        declaration = {"assets": [{"id": "line1", "type": "mill", "tags": {
            "loop":    {"node": "line1.loop", "class": "controller"},
            "spindle": {"node": "line1.spindle", "class": "speed"}}}]}
        capture = {"samples": [{"t": "2026-12-17T00:00:00Z", "nodes": {
            "line1.loop": {"v": 1.0, "q": "good"},
            "line1.spindle": {"v": 1490.0, "q": "good"}}}]}
        report = compare(DeclarationSource(declaration), Capture(capture))
        assert [m.declared.type for m in report.matches] == ["controller", "speed"]


class TestTwoPointsUnderOneName:
    DECLARATION = {"assets": [{"id": "line1", "type": "mill", "tags": {
        "part_a": {"node": "line1.v_in", "class": "speed"},
        "part_b": {"node": "line1.v_in", "class": "speed"}}}]}

    def test_a3_both_are_paired_when_both_are_live(self):
        walk = _Capture([_Point("line1.v_in", "/a/v_in"), _Point("line1.v_in", "/b/v_in")])
        report = compare(DeclarationSource(self.DECLARATION), walk)
        assert _kinds(report, "declared_absent") == []
        assert _kinds(report, "undeclared_present") == []
        assert sorted(m.live.path for m in report.matches) == ["/a/v_in", "/b/v_in"]
        assert _kinds(report, "duplicate_address") == [], (
            "nothing was left over, so nothing was discarded")

    def test_a4_one_live_point_still_leaves_one_declaration_unpaired(self):
        """Not changed, and not decidable here: whether the second declaration
        is a part not fitted or a part that failed is a fact about the machine."""
        walk = _Capture([_Point("line1.v_in", "/a/v_in")])
        report = compare(DeclarationSource(self.DECLARATION), walk)
        assert len(_kinds(report, "declared_absent")) == 1

    def test_a7_a_leftover_point_is_still_reported(self):
        walk = _Capture([_Point("line1.v_in", "/a/v_in"), _Point("line1.v_in", "/b/v_in"),
                         _Point("line1.v_in", "/c/v_in")])
        report = compare(DeclarationSource(self.DECLARATION), walk)
        [finding] = _kinds(report, "duplicate_address")
        assert "3 points" in finding.detail
        assert [p.path for p in report.unmatched_live] == ["/c/v_in"]

    def test_a9_two_declarations_pair_two_points_by_normalised_name(self):
        walk = _Capture([_Point("LINE1.V-IN", "/a"), _Point("LINE1.V-IN", "/b")])
        report = compare(DeclarationSource(self.DECLARATION), walk)
        assert _kinds(report, "declared_absent") == []
        assert sorted((m.how, m.live.path) for m in report.matches) == [
            ("normalised", "/a"), ("normalised", "/b")]

    def test_a11_an_incomplete_capture_withholds_absence_and_scores_two(self):
        walk = _Capture([_Point("line1.v_in", "/a/v_in")], complete=False,
                        errors=(("/x", "timed out"),))
        report = compare(DeclarationSource(self.DECLARATION), walk)
        assert _kinds(report, "declared_absent") == []
        assert report.absence_withheld and report.exit_code == 2


class TestADisabledDeclarationDoesNotTakeThePoint:
    """Cell a5. A declaration the configuration marks disabled still expects a
    reading by its type; listed first under a shared name with one live point,
    it took the point, so the enabled one was reported absent and the disabled
    one reported live."""

    DECLARATION = {"assets": [{"id": "line1", "type": "mill", "tags": {
        "old_part": {"node": "line1.v_in", "class": "speed", "excluded": True},
        "new_part": {"node": "line1.v_in", "class": "speed"}}}]}

    def test_a5_the_enabled_declaration_is_paired_and_the_disabled_one_is_quiet(self):
        report = compare(DeclarationSource(self.DECLARATION),
                         _Capture([_Point("line1.v_in", "/a/v_in")]))
        [match] = report.matches
        assert match.declared.display_name == "line1.new_part"
        assert _kinds(report, "declared_absent") == []
        assert _kinds(report, "disabled_in_config_but_live") == []


class TestAPairingByOrderIsSaid:
    """Cell a6. Declarations carry no address, so where a name has more than
    one declaration and more than one point, which takes which is capture
    order. That is said, through the existing `matched_inexactly`, rather than
    guessed in silence; what the pairing then finds is still reported."""

    def test_a6_two_declarations_two_points_listed_the_other_way(self):
        declaration = _Declaration([_Declared("part_a", "line1.v_in", 90.0),
                                    _Declared("part_b", "line1.v_in", 50.0)])
        walk = _Capture([_Point("line1.v_in", "/a", thresholds={("upper", "critical"): 50.0}),
                         _Point("line1.v_in", "/b", thresholds={("upper", "critical"): 90.0})])
        report = compare(declaration, walk)
        assert [m.how for m in report.matches] == ["order", "order"]
        said = _kinds(report, "matched_inexactly")
        assert len(said) == 2 and all("capture order" in f.detail for f in said)
        assert len(_kinds(report, "threshold_drift")) == 2
        assert _kinds(report, "declared_absent") == []

    def test_a6_control_one_declaration_one_point_is_exact_and_unsaid(self):
        declaration = _Declaration([_Declared("part_a", "line1.v_in", 90.0)])
        walk = _Capture([_Point("line1.v_in", "/a", thresholds={("upper", "critical"): 90.0})])
        report = compare(declaration, walk)
        assert [m.how for m in report.matches] == ["exact"]
        assert report.findings == []


class TestANonReadingEntryTakesNoPointFromUnderAReader:
    """Cell a8, ruled after the read (cure 3). An entry that expects no reading
    takes no point from under a name a reading declaration took a point from:
    paired with a second point it was judged as reading, so a second point
    that did not read put a regression on an entry that expects none. What it
    would have taken stays as 0.2.6 reported it."""

    DECLARATION = {"assets": [{"id": "line1", "type": "mill", "tags": {
        "loop":    {"node": "line1.spindle", "class": "controller"},
        "spindle": {"node": "line1.spindle", "class": "speed"}}}]}

    def _report(self, second_reading):
        walk = _Capture([_Point("line1.spindle", "/p/1"),
                         _Point("line1.spindle", "/p/2", reading=second_reading)])
        return compare(DeclarationSource(self.DECLARATION), walk)

    def test_a8_the_reader_is_paired_and_the_second_point_is_left_as_before(self):
        report = self._report(1.0)
        assert [(m.declared.type, m.live.path, m.how) for m in report.matches] == [
            ("speed", "/p/1", "exact")]
        assert _kinds(report, "matched_inexactly") == []
        assert _kinds(report, "declared_absent") == []
        assert [f.live_path for f in _kinds(report, "undeclared_present")] == ["/p/2"]
        [finding] = _kinds(report, "duplicate_address")
        assert "2 points" in finding.detail

    def test_a8_a_second_point_not_reading_puts_no_regression_on_the_entry(self):
        report = self._report(None)
        assert [(m.declared.type, m.live.path) for m in report.matches] == [("speed", "/p/1")]
        assert _kinds(report, "declared_unreadable") == []
        assert [f.live_path for f in _kinds(report, "undeclared_present")] == ["/p/2"]
        assert len(_kinds(report, "duplicate_address")) == 1


class TestAPointIsClaimedByItselfNotByItsAddress:
    """Cure 1 of the read. A claim was keyed by the point's address while the
    index is by name, so a second point at an address already taken counted as
    taken though nobody took it: no `duplicate_address`, no `undeclared_present`,
    and a second declaration of the name reported absent. Points with no
    address all shared one key, across names. A point is now claimed by itself.
    """

    ONE = {"assets": [{"id": "line1", "type": "mill", "tags": {
        "r": {"node": "line1.v", "class": "speed"}}}]}
    TWO = {"assets": [{"id": "line1", "type": "mill", "tags": {
        "r1": {"node": "line1.v", "class": "speed"},
        "r2": {"node": "line1.v", "class": "speed"}}}]}

    def test_one_declaration_two_points_at_one_address_says_the_second(self):
        first, second = _Point("line1.v", "/a"), _Point("line1.v", "/a")
        report = compare(DeclarationSource(self.ONE), _Capture([first, second]))
        [match] = report.matches
        assert match.live is first
        [finding] = _kinds(report, "duplicate_address")
        assert "2 points" in finding.detail
        assert report.unmatched_live == [second]

    def test_two_declarations_two_points_at_one_address_pair_both(self):
        first, second = _Point("line1.v", "/a"), _Point("line1.v", "/a")
        report = compare(DeclarationSource(self.TWO), _Capture([first, second]))
        assert [m.live for m in report.matches] == [first, second]
        assert [m.how for m in report.matches] == ["order", "order"]
        assert len(_kinds(report, "matched_inexactly")) == 2
        assert _kinds(report, "declared_absent") == []
        assert _kinds(report, "duplicate_address") == []

    def test_one_declaration_two_points_with_no_address(self):
        first, second = _Point("line1.v", None), _Point("line1.v", None)
        report = compare(DeclarationSource(self.ONE), _Capture([first, second]))
        assert [m.live for m in report.matches] == [first]
        assert len(_kinds(report, "duplicate_address")) == 1

    def test_points_with_no_address_do_not_block_each_other_across_names(self):
        declaration = {"assets": [{"id": "line1", "type": "mill", "tags": {
            "x": {"node": "line1.x", "class": "speed"},
            "y": {"node": "line1.y", "class": "speed"}}}]}
        report = compare(DeclarationSource(declaration),
                         _Capture([_Point("line1.x", None), _Point("line1.y", None)]))
        assert [m.live.name for m in report.matches] == ["line1.x", "line1.y"]
        assert _kinds(report, "declared_absent") == []

    def test_a_first_point_not_reading_and_a_second_reading_at_one_address(self):
        first = _Point("line1.v", "/a", reading=None)
        second = _Point("line1.v", "/a")
        report = compare(DeclarationSource(self.ONE), _Capture([first, second]))
        assert [f.point for f in _kinds(report, "declared_unreadable")] == ["line1.r"]
        assert len(_kinds(report, "duplicate_address")) == 1


class TestTheRulesNoTestHeld:
    """Move 8 of the read: rules of this change that no test failed on when
    turned. Each test below holds one."""

    def test_order_needs_more_than_one_declaration_not_only_more_than_one_point(self):
        declaration = {"assets": [{"id": "line1", "type": "mill", "tags": {
            "r": {"node": "line1.v", "class": "speed"}}}]}
        report = compare(DeclarationSource(declaration),
                         _Capture([_Point("line1.v", "/1"), _Point("line1.v", "/2")]))
        assert [m.how for m in report.matches] == ["exact"]
        assert _kinds(report, "matched_inexactly") == []

    def test_two_declarations_one_point_the_one_that_takes_it_is_exact(self):
        declaration = {"assets": [{"id": "line1", "type": "mill", "tags": {
            "r1": {"node": "line1.v", "class": "speed"},
            "r2": {"node": "line1.v", "class": "speed"}}}]}
        report = compare(DeclarationSource(declaration), _Capture([_Point("line1.v", "/1")]))
        assert [m.how for m in report.matches] == ["exact"]
        assert _kinds(report, "matched_inexactly") == []

    def test_declared_absent_findings_keep_declaration_order(self):
        """A disabled declaration sorts after an enabled one to claim, and is
        expected here because the caller asked for disabled ones: the two
        absences still read in the order they were declared."""
        declaration = {"assets": [{"id": "line1", "type": "mill", "tags": {
            "a": {"node": "line1.a", "class": "speed", "excluded": True},
            "b": {"node": "line1.b", "class": "speed"}}}]}
        report = compare(DeclarationSource(declaration), _Capture([_Point("line1.z", "/z")]),
                         include_disabled_in_config=True)
        assert [f.point for f in _kinds(report, "declared_absent")] == ["line1.a", "line1.b"]


class TestNonReadingEntriesWithNoReaderBesideThem:
    """Cure 3's neighbours, each answered as measured: with no reading
    declaration under the name, nothing is held back."""

    @staticmethod
    def _declare(*tags):
        return DeclarationSource({"assets": [{"id": "line1", "type": "mill", "tags": {
            tag: dict({"node": "line1.v", "class": cls}, **extra)
            for tag, cls, extra in tags}}]})

    def test_one_entry_one_point_pairs_as_0_2_6(self):
        report = compare(self._declare(("n", "controller", {})),
                         _Capture([_Point("line1.v", "/1")]))
        assert [(m.live.path, m.how) for m in report.matches] == [("/1", "exact")]
        assert report.findings == []

    def test_one_entry_two_points_as_0_2_6(self):
        report = compare(self._declare(("n", "controller", {})),
                         _Capture([_Point("line1.v", "/1"), _Point("line1.v", "/2")]))
        assert [(m.live.path, m.how) for m in report.matches] == [("/1", "exact")]
        assert [(f.kind, f.live_path) for f in report.findings] == [
            ("duplicate_address", None), ("undeclared_present", "/2")]

    def test_two_entries_two_points_as_the_tree_had_it(self):
        report = compare(self._declare(("n1", "controller", {}), ("n2", "controller", {})),
                         _Capture([_Point("line1.v", "/1"), _Point("line1.v", "/2")]))
        assert [(m.live.path, m.how) for m in report.matches] == [("/1", "order"),
                                                                  ("/2", "order")]
        assert len(_kinds(report, "matched_inexactly")) == 2

    def test_an_entry_beside_a_disabled_reader_with_one_point_as_the_tree_had_it(self):
        report = compare(self._declare(("n", "controller", {}),
                                       ("r", "speed", {"excluded": True})),
                         _Capture([_Point("line1.v", "/1")]))
        assert [m.declared.display_name for m in report.matches] == ["line1.r"]
        assert [f.kind for f in report.findings] == ["disabled_in_config_but_live"]


def test_a_capture_that_builds_its_points_afresh_on_each_read_is_read_once():
    """A point is claimed by itself, so the capture's points are read once: the
    kit's own stand-in builds new objects on every read, and a second read for
    the leftovers would call every matched point undeclared."""
    report = compare(DeclarationSource(SAMPLE_DECLARATION), Capture(SAMPLE_CAPTURE))
    assert [f.point for f in _kinds(report, "undeclared_present")] == ["line1.rogue"]


class TestTheHoldBackIsByThePassesOwnSpelling:
    """K1 of the second read. An entry that expects no reading was held back in
    the EXACT pass when a reader took a point under another spelling of its
    name, so it lost its own exactly-named point. Now: in the exact pass it is
    held back only by a reader's take under its own exact name; in the
    normalised pass, by a take under its normalised key in either pass.
    Answers marked 0.2.6 are what the published library printed for the cell,
    measured (`cures/measured2_0.2.6.txt`)."""

    DECLARATION = {"assets": [{"id": "line1", "type": "mill", "tags": {
        "n": {"node": "temp_a", "class": "controller"},
        "r": {"node": "Temp A", "class": "speed"}}}]}

    def _report(self, points):
        return compare(DeclarationSource(self.DECLARATION), _Capture(points))

    def test_both_spellings_live_and_reading_pair_each_its_own_as_0_2_6(self):
        report = self._report([_Point("Temp A", "/1"), _Point("temp_a", "/2")])
        assert [(m.declared.display_name, m.live.path, m.how) for m in report.matches] == [
            ("line1.n", "/2", "exact"), ("line1.r", "/1", "exact")]
        assert report.findings == []

    def test_the_entrys_own_point_not_reading_is_judged_as_0_2_6(self):
        report = self._report([_Point("Temp A", "/1"), _Point("temp_a", "/2", reading=None)])
        assert [(m.declared.display_name, m.live.path) for m in report.matches] == [
            ("line1.n", "/2"), ("line1.r", "/1")]
        assert [(f.kind, f.point) for f in report.findings] == [
            ("declared_unreadable", "line1.n")]
        assert report.exit_code == 1

    def test_only_the_entrys_own_spelling_live_as_0_2_6(self):
        report = self._report([_Point("temp_a", "/2")])
        assert [(m.declared.display_name, m.live.path) for m in report.matches] == [
            ("line1.n", "/2")]
        assert [(f.kind, f.point) for f in report.findings] == [("declared_absent", "line1.r")]

    def test_only_the_readers_spelling_live_as_the_tree_had_it(self):
        report = self._report([_Point("Temp A", "/1")])
        assert [(m.declared.display_name, m.live.path) for m in report.matches] == [
            ("line1.r", "/1")]
        assert report.findings == []

    def test_a_third_spelling_is_held_back_in_the_normalised_pass_as_the_tree_had_it(self):
        report = self._report([_Point("Temp A", "/1"), _Point("Temp-A", "/3")])
        assert [(m.declared.display_name, m.live.path) for m in report.matches] == [
            ("line1.r", "/1")]
        assert [(f.kind, f.live_path) for f in report.findings] == [
            ("undeclared_present", "/3")]
