"""The README says what each change between two captures means.

The section *Comparing two captures* is held here against
`presence_audit.regression`: it names the module, gives every kind of change a
report orders one row with its meaning, marks as worse exactly the kinds the
core counts as worse, and writes the forms of the prefix map as the module reads
them. A kind added there and not here, or a form changed, goes red.
"""

from __future__ import annotations

import pathlib
import re

from presence_audit import regression, report

README = (pathlib.Path(__file__).resolve().parents[1] / "README.md").read_text(
    encoding="utf-8")
ROW = re.compile(r"^\| `([a-z_]+)` \| (.+?) \| (yes|no) \|$", re.M)


def _section() -> str:
    found = re.search(r"^## Comparing two captures\n(.*?)(?=^## |\Z)", README,
                      re.S | re.M)
    assert found, "the section is gone"
    return found.group(1)


def _rows() -> dict:
    return {kind: (meaning, worse) for kind, meaning, worse in ROW.findall(_section())}


def test_it_names_the_module():
    assert "presence_audit.regression" in _section()


def test_every_kind_a_report_orders_has_a_row_and_no_other():
    assert set(_rows()) == set(report.CHANGE_ORDER)


def test_worse_is_said_exactly_of_the_cores_regression_kinds():
    worse = {kind for kind, (_, w) in _rows().items() if w == "yes"}
    assert worse == set(regression.REGRESSION_KINDS)


def test_the_rows_can_be_read():
    # The checks above are vacuous on a section with no table.
    assert len(_rows()) >= 10


def test_the_forms_of_the_prefix_map():
    body = _section()
    for said in ("parse_prefix_map", "prefix_pairs", "`OLD=NEW`", "`OLD=`",
                 "`=NEW`", "equals sign", "longest", "aggregation_prefix_paired",
                 "aggregation_prefix_shift"):
        assert said in body, said


def test_each_written_form_parses_as_the_readme_says():
    assert regression.parse_prefix_map(["A_=B_", "A_=", "=B_"]) == [
        ("A_", "B_"), ("A_", ""), ("", "B_")]
    assert regression.prefix_pairs([("ns=2;s=", "ns=3;s=")]) == [
        ("ns=2;s=", "ns=3;s=")]


def test_one_old_prefix_given_twice_takes_the_first_given():
    assert regression._apply_prefix("A_x", [("A_", "B_"), ("A_", "C_")]) == "B_x"
    assert regression._apply_prefix("A_x", [("A_", "C_"), ("A_", "B_")]) == "C_x"
    assert "the first given wins" in _section()
    assert "does not matter" not in _section()
