"""Within one name, a point keeps its partner at the same address.

`compare_walks` indexed each capture by name keeping the FIRST point, so two
points under one name were paired first-with-first whatever their addresses,
and the second of each side was left to the address pass, which found its
counterpart already claimed. Two captures listing the same two points in the
other order came back as one removal and one addition where nothing moved.

The rule now, per name: when every address on one side is also on the other
(the order changed, a point was removed, a point was added), the points pair
by address. Otherwise the comparison answers exactly as 0.2.6 did: the name's
first point with its first, every other point to the address pass. No new
change kind.

Reported from outside, with a reproduction; b1 to b4 are the reader's four
cases. A cell the addresses settle has the design's answer; every other cell's
answer is what the published 0.2.6 printed for it, measured.
"""
from __future__ import annotations

from presence_audit.conformance import ReferenceVocabulary
from presence_audit.regression import compare_walks

UP = ("upper", "critical")


class _Point:
    def __init__(self, name, path, thresholds=None):
        self.name, self.path, self.reading = name, path, 40.0
        self.is_reading, self.state, self.units, self.is_enabled = True, "good", "C", True
        self.thresholds = dict(thresholds or {})


class _Capture:
    def __init__(self, points, complete=True):
        self._points, self.complete, self.errors = points, complete, ()
        self.captured_at = "2026-12-17T00:00:00Z"

    @property
    def points(self):
        return list(self._points)


def a(path, upper=None):
    return _Point("A", path, {UP: upper} if upper is not None else None)


def _walks(before, after, prefix_map=(), *, before_complete=True, after_complete=True):
    report = compare_walks(_Capture(before, before_complete), _Capture(after, after_complete),
                           prefix_map=prefix_map, vocabulary=ReferenceVocabulary())
    return report, [(c.kind, c.point, c.before_path, c.after_path) for c in report.changes]


def test_b1_the_same_points_in_the_same_order_change_nothing():
    report, changes = _walks([a("/1"), a("/2")], [a("/1"), a("/2")])
    assert changes == [] and report.paired == 2


def test_b2_the_same_points_in_the_other_order_change_nothing():
    report, changes = _walks([a("/1"), a("/2")], [a("/2"), a("/1")])
    assert changes == [] and report.paired == 2


def test_b3_the_removal_is_at_the_address_that_went():
    report, changes = _walks([a("/1"), a("/2")], [a("/2")])
    assert changes == [("point_removed", "A", "/1", None)]
    assert report.paired == 1


def test_b4_thresholds_follow_their_points_across_a_reorder():
    report, changes = _walks([a("/1", 90.0), a("/2", 50.0)],
                             [a("/2", 50.0), a("/1", 90.0)])
    assert changes == [] and report.paired == 2



def test_b6_one_removed_from_the_end():
    report, changes = _walks([a("/1"), a("/2")], [a("/1")])
    assert changes == [("point_removed", "A", "/2", None)]


def test_b7_one_added_at_the_end():
    report, changes = _walks([a("/1")], [a("/1"), a("/2")])
    assert changes == [("point_added", "A", None, "/2")]



def test_b12_the_added_point_is_the_new_address_though_listed_first():
    report, changes = _walks([a("/1")], [a("/2"), a("/1")])
    assert changes == [("point_added", "A", None, "/2")]
    assert report.paired == 1


def test_b13_the_prefix_pass_keeps_partners_by_address_too():
    before = [_Point("OLD_T", "/1", {UP: 90.0}), _Point("OLD_T", "/2", {UP: 50.0})]
    after = [_Point("NEW_T", "/2", {UP: 50.0}), _Point("NEW_T", "/1", {UP: 90.0})]
    report, changes = _walks(before, after, prefix_map=[("OLD_", "NEW_")])
    assert sorted(changes) == [("aggregation_prefix_paired", "NEW_T", "/1", "/1"),
                               ("aggregation_prefix_paired", "NEW_T", "/2", "/2")]
    assert report.paired == 2 and report.prefix_paired == 2



def test_b15_a_name_once_per_side_pairs_whatever_its_addresses():
    report, changes = _walks([a("/1")], [a("/9")])
    assert changes == [] and report.paired == 1


def test_b16_an_incomplete_capture_still_withholds_removals_and_additions():
    for before_complete, after_complete in ((False, True), (True, False)):
        report, changes = _walks([a("/1"), a("/2")], [a("/3")],
                                 before_complete=before_complete,
                                 after_complete=after_complete)
        kinds = [c[0] for c in changes]
        assert "point_removed" not in kinds and "point_added" not in kinds
        assert kinds == ["walk_incomplete"] and report.absence_withheld


# Where no address settles which point is which, the comparison answers as the
# published 0.2.6 answers: the name's first point with its first, every other
# point of the name to the address pass. Each expected list below is what 0.2.6
# printed for the cell, measured (`cures/measured_0.2.6.txt` beside the build).

def test_b5_no_address_shared_answers_as_before():
    report, changes = _walks([a("/1"), a("/2")], [a("/3"), a("/4")])
    assert changes == [("point_removed", "A", "/2", None), ("point_added", "A", None, "/4")]
    assert report.paired == 1


def test_b10_one_address_shared_and_one_not_answers_as_before():
    report, changes = _walks([a("/1"), a("/2")], [a("/2"), a("/3")])
    assert changes == [("point_removed", "A", "/2", None), ("point_added", "A", None, "/3")]
    assert report.paired == 1


def test_b14_a_positional_insert_answers_as_before():
    """The design's *right* here is given up: nothing in two captures says a
    source numbers its addresses by position."""
    before = [a("/t/0", 90.0), a("/t/1", 50.0)]
    after = [_Point("Other", "/t/0"), a("/t/1", 90.0), a("/t/2", 50.0)]
    report, changes = _walks(before, after)
    assert changes == [("point_removed", "A", "/t/1", None),
                       ("point_added", "Other", None, "/t/0"),
                       ("point_added", "A", None, "/t/2")]
    assert report.paired == 1


def test_three_to_three_with_one_gone_and_one_new_answers_as_before():
    report, changes = _walks([a("/1", 90.0), a("/2", 50.0), a("/3", 70.0)],
                             [a("/2", 50.0), a("/3", 70.0), a("/4", 60.0)])
    assert changes == [("threshold_moved", "A", "/1", "/2"),
                       ("point_removed", "A", "/2", None),
                       ("point_added", "A", None, "/4")]
    assert report.paired == 2


def test_a_rename_beside_a_same_name_addition_answers_as_before():
    report, changes = _walks([a("/1"), a("/2")], [a("/1"), a("/3"), _Point("C", "/2")])
    assert changes == [("point_renamed", "C", "/2", "/2"), ("point_added", "A", None, "/3")]
    assert report.paired == 2


def test_order_and_addresses_both_changed_answers_as_before():
    report, changes = _walks([a("/1", 90.0), a("/2", 50.0)], [a("/4", 50.0), a("/3", 90.0)])
    assert changes == [("threshold_moved", "A", "/1", "/4"),
                       ("point_removed", "A", "/2", None),
                       ("point_added", "A", None, "/3")]
    assert report.paired == 1


def test_one_to_two_with_no_address_shared_answers_as_before():
    report, changes = _walks([a("/1")], [a("/2"), a("/3")])
    assert changes == [("point_added", "A", None, "/3")]
    assert report.paired == 1


# Where the addresses settle it, the cure keeps its answer (the tree at cfbdd8b2).

def test_three_reordered_change_nothing():
    report, changes = _walks([a("/1", 90.0), a("/2", 50.0), a("/3", 70.0)],
                             [a("/3", 70.0), a("/1", 90.0), a("/2", 50.0)])
    assert changes == [] and report.paired == 3


def test_three_with_the_middle_removed():
    report, changes = _walks([a("/1"), a("/2"), a("/3")], [a("/1"), a("/3")])
    assert changes == [("point_removed", "A", "/2", None)]


def test_a_repeated_address_pairs_each_copy_while_the_other_side_has_one():
    report, changes = _walks([a("/1"), a("/1")], [a("/1"), a("/1")])
    assert changes == [] and report.paired == 2


# Move 8 of the read: the name pass and the prefix pass competing for one point.

def test_the_prefix_pass_takes_no_after_point_the_name_pass_took():
    report, changes = _walks([_Point("OLD_T", "/1"), _Point("NEW_T", "/2")],
                             [_Point("NEW_T", "/2")], prefix_map=[("OLD_", "NEW_")])
    assert changes == [("point_removed", "OLD_T", "/1", None)]


def test_the_prefix_pass_takes_no_before_point_the_name_pass_took():
    report, changes = _walks([_Point("OLD_T", "/1")],
                             [_Point("OLD_T", "/1"), _Point("NEW_T", "/1")],
                             prefix_map=[("OLD_", "NEW_")])
    assert changes == [("point_added", "NEW_T", None, "/1")]


def test_two_points_of_one_name_at_one_address_on_both_sides_pair_in_capture_order():
    """K2 of the second read, left as built and held. The address is on both
    sides, so no removal and no addition is true of it; which copy is which
    no address says, so the copies pair in capture order, and swapped
    thresholds read as two moves. 0.2.6's removal plus addition here came
    from claiming by address."""
    report, changes = _walks([a("/1", 90.0), a("/1", 50.0)], [a("/1", 50.0), a("/1", 90.0)])
    assert changes == [("threshold_moved", "A", "/1", "/1"),
                       ("threshold_moved", "A", "/1", "/1")]
    assert report.paired == 2
