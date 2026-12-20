"""A key a file gives and its loader never reads is said, not dropped.

The keys given minus the keys read, at each depth a loader lists, said in one
sentence by the verb that loaded the file. This file holds the shared helper
to that: the rows (`unread_keys`), the hint rule (the engine's: without case
first, then `difflib` at 0.8 on the case-folded words, else none) and the
sentence (`say_unread`).
"""

from __future__ import annotations

import ast
import collections.abc
import contextlib
import dataclasses
import datetime
import inspect
import io
import pathlib
import re
import sys

import pytest

from presence_audit import unread
from presence_audit.unread import (Unread, say_unread, unread_keys)

MODULE = pathlib.Path(unread.__file__)
README = (pathlib.Path(__file__).resolve().parents[1] / "README.md").read_text(
    encoding="utf-8")


def _keyset(rows):
    return {(r.depth, r.key) for r in rows}


# -- each kind of depth ----------------------------------------------------------


class TestEachDepth:
    def test_the_top(self):
        rows = unread_keys({"a": 1, "zz_unread": 2}, {"": frozenset({"a"})})
        assert _keyset(rows) == {("", "zz_unread")}

    def test_a_lists_entries(self):
        payload = {"items": [{"name": "x"}, {"name": "y", "zz_unread": 1}]}
        keys = {"": frozenset({"items"}), "items[]": frozenset({"name"})}
        assert _keyset(unread_keys(payload, keys)) == {("items[]", "zz_unread")}

    def test_a_nested_mapping(self):
        payload = {"origin": {"via": "x", "zz_unread": 1}}
        keys = {"": frozenset({"origin"}), "origin": frozenset({"via"})}
        assert _keyset(unread_keys(payload, keys)) == {("origin", "zz_unread")}

    def test_each_value_of_a_name_map(self):
        payload = {"members": {"alpha": {"owner": "a"},
                               "beta": {"owner": "b", "zz_unread": 1}}}
        keys = {"": frozenset({"members"}), "members.*": frozenset({"owner"})}
        assert _keyset(unread_keys(payload, keys)) == {("members.*", "zz_unread")}

    def test_a_two_level_path(self):
        payload = {"groups": [{"labels": {"l1": {"v": 1, "zz_unread": 2}}},
                              {"labels": {"l2": {"v": 3}}}]}
        keys = {"": frozenset({"groups"}), "groups[]": frozenset({"labels"}),
                "groups[].labels.*": frozenset({"v"})}
        assert _keyset(unread_keys(payload, keys)) == {
            ("groups[].labels.*", "zz_unread")}

    def test_a_mapping_whose_keys_are_data_is_not_compared_unlisted(self):
        # `members` is a name map: its keys are names, and only its listed
        # depth (`members.*`, here absent) would be compared.
        payload = {"members": {"alpha": {"owner": "a", "zz_unread": 1}}}
        assert unread_keys(payload, {"": frozenset({"members"})}) == []

    def test_a_carried_key_gives_no_row(self):
        payload = {"a": 1, "carried_by_producer": 2}
        assert unread_keys(payload, {"": frozenset({"a"})},
                           carried={"": frozenset({"carried_by_producer"})}) == []

    def test_a_key_carried_at_one_depth_is_said_at_another(self):
        # Carried BY DEPTH: a flat set would tolerate the name everywhere.
        payload = {"extra": 1, "items": [{"name": "x", "extra": 2}]}
        keys = {"": frozenset({"items"}), "items[]": frozenset({"name"})}
        rows = unread_keys(payload, keys, carried={"": frozenset({"extra"})})
        assert _keyset(rows) == {("items[]", "extra")}

    def test_a_carried_depth_nobody_compares_is_refused_at_the_call(self):
        with pytest.raises(ValueError, match=r"'origin'.*not a depth"):
            unread_keys({}, {"": frozenset({"a"})},
                        carried={"origin": frozenset({"x"})})

    def test_carried_defaults_to_an_empty_mapping(self):
        default = inspect.signature(unread_keys).parameters["carried"].default
        assert isinstance(default, collections.abc.Mapping) and len(default) == 0

    def test_the_count_rule_is_in_the_docstring(self):
        doc = unread_keys.__doc__ or ""
        assert "ends in a list" in doc and "mappings" in doc

    def test_a_payload_with_none_gives_nothing(self):
        payload = {"a": 1, "items": [{"name": "x"}]}
        keys = {"": frozenset({"a", "items"}), "items[]": frozenset({"name"})}
        assert unread_keys(payload, keys) == []

    @pytest.mark.parametrize("payload", [
        ["not", "a", "mapping"],
        "text",
        None,
        {"items": "not a list"},
        {"items": ["not a mapping", 3]},
        {"origin": ["not a mapping"]},
        {"members": ["not a mapping"]},
        {"members": {"alpha": "not a mapping"}},
    ])
    def test_a_non_mapping_where_one_is_listed_gives_no_row_and_no_error(self, payload):
        # A file the loader refuses: the loader's own refusal is the answer.
        keys = {"items[]": frozenset({"name"}), "origin": frozenset({"via"}),
                "members.*": frozenset({"owner"})}
        assert unread_keys(payload, keys) == []

    def test_a_depth_absent_from_the_payload_gives_nothing(self):
        assert unread_keys({}, {"origin": frozenset({"via"}),
                                "items[]": frozenset({"name"})}) == []


# -- the counts at a list depth ----------------------------------------------------


class TestCounts:
    def test_a_list_depth_says_in_how_many_entries_of_how_many(self):
        payload = {"items": [{"zz_unread": 1}, {"name": "y"}, {"zz_unread": 2}]}
        (row,) = unread_keys(payload, {"items[]": frozenset({"name"})})
        assert (row.given, row.of) == (2, 3)

    def test_a_depth_that_is_no_list_carries_no_count(self):
        (top,) = unread_keys({"zz_unread": 1}, {"": frozenset()})
        (nested,) = unread_keys({"o": {"zz_unread": 1}}, {"o": frozenset()})
        assert (top.given, top.of) == (None, None)
        assert (nested.given, nested.of) == (None, None)

    def test_one_row_per_depth_and_key(self):
        payload = {"items": [{"zz_unread": 1}, {"zz_unread": 2}]}
        rows = unread_keys(payload, {"items[]": frozenset()})
        assert len(rows) == 1


# -- the hint rule: the engine's -----------------------------------------------------


class TestTheHint:
    @pytest.mark.parametrize("given, read, near", [
        ("Type", {"type", "name"}, "type"),
        ("reading", {"readings", "name"}, "readings"),
        ("pin_sha_256", {"pin_sha256", "host"}, "pin_sha256"),
        ("lastTransition", {"days_since_transition", "name", "value"}, None),
        ("last_transition", {"days_since_transition", "name", "value"}, None),
        ("zz_unread", {"name"}, None),
    ])
    def test_the_cells(self, given, read, near):
        (row,) = unread_keys({given: 1}, {"": frozenset(read)})
        assert row.near == near

    def test_without_case_first(self):
        # `WARN` is `warn` without case; `warns` is near it by difflib too.
        (row,) = unread_keys({"WARN": 1}, {"": frozenset({"warn", "warns"})})
        assert row.near == "warn"

    def test_the_hint_names_the_read_keys_own_spelling(self):
        (row,) = unread_keys({"maxAge": 1}, {"": frozenset({"MaxAge"})})
        assert row.near == "MaxAge"

    def test_the_cutoff_is_the_engines(self):
        assert unread.HINT_CUTOFF == 0.8

    def test_the_hint_is_drawn_from_the_same_depth_only(self):
        payload = {"Name": 1, "o": {"x": 1}}
        rows = unread_keys(payload, {"": frozenset({"o"}),
                                     "o": frozenset({"name", "x"})})
        assert [r.near for r in rows] == [None]

    def test_a_carried_key_is_no_hint(self):
        (row,) = unread_keys({"Extra": 1}, {"": frozenset({"a"})},
                             carried={"": frozenset({"extra"})})
        assert row.near is None


# -- the sentence ------------------------------------------------------------------


def _said(rows, source="in.json"):
    out = io.StringIO()
    say_unread(rows, source, out)
    return out.getvalue()


class TestTheSentence:
    def test_the_top(self):
        rows = unread_keys({"zz_unread": 1}, {"": frozenset({"a"})})
        assert _said(rows, "P") == (
            "unread key: P: zz_unread is not a key this build reads, so it has "
            "no effect\n")

    def test_a_list_depth_with_a_hint_and_its_count(self):
        rows = unread_keys({"items": [{"Type": 1}]},
                           {"items[]": frozenset({"type"})})
        assert _said(rows, "P") == (
            "unread key: P: items[].Type is not a key this build reads, so it "
            "has no effect -- did you mean `type`? (1 of 1)\n")

    def test_a_nested_mapping_and_a_name_map(self):
        rows = unread_keys(
            {"o": {"zz_unread": 1}, "m": {"k": {"zz_unread": 2}}},
            {"o": frozenset(), "m.*": frozenset()})
        assert _said(rows, "P").splitlines() == [
            "unread key: P: m.*.zz_unread is not a key this build reads, so it "
            "has no effect",
            "unread key: P: o.zz_unread is not a key this build reads, so it has "
            "no effect",
        ]

    def test_one_line_a_row_sorted_by_depth_then_key(self):
        rows = [Unread("items[]", "b", None, 1, 2), Unread("", "z", None),
                Unread("items[]", "a", None, 2, 2), Unread("", "c", "C")]
        lines = _said(rows).splitlines()
        assert [line.split(": ", 2)[2].split(" ", 1)[0] for line in lines] == [
            "c", "z", "items[].a", "items[].b"]

    def test_nothing_when_there_are_no_rows(self):
        assert _said([]) == ""

    def test_the_words_are_h5s(self):
        # The words, exactly; the README's example holds the same.
        assert unread.SENTENCE == (
            "unread key: {source}: {where}{key} is not a key this build reads, "
            "so it has no effect")

    def test_unread_is_a_small_frozen_record(self):
        row = Unread("", "k", None)
        assert dataclasses.is_dataclass(row)
        with pytest.raises(dataclasses.FrozenInstanceError):
            row.key = "other"  # type: ignore[misc]


# -- the module stands alone ------------------------------------------------------------


class TestTheModule:
    def test_it_imports_only_the_standard_library(self):
        # Absolute, stdlib only: three packages carry a byte-for-byte copy of
        # this file, so a relative import would break them.
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, "a relative import"
                found.add(node.module.split(".")[0])
        assert found, "no import read: the check read nothing"
        assert found - {"__future__"} <= set(sys.stdlib_module_names)

    # The depth keys of the loaders that take this helper: a
    # helper written for all of them names none of them.
    FIELD_WORDS = ("sensor", "points", "sources", "exporter", "entities",
                   "filings", "assets", "tags", "statements", "samples",
                   "nodes", "floors", "targets", "accounts", "forecasts",
                   "units", "reviewed", "published", "redfish", "bmc")

    def test_it_names_no_field_of_use(self):
        text = MODULE.read_text(encoding="utf-8").lower()
        named = [w for w in self.FIELD_WORDS if re.search(rf"\b{w}\b", text)]
        assert named == []

    def test_that_check_can_fire(self):
        assert re.search(r"\bsensor\b", "a sensor here")


# -- the README section -----------------------------------------------------------------


def test_the_readme_says_it_and_its_sentence():
    found = re.search(r"^## Saying a key given and not read\n(.*?)(?=^## |\Z)",
                      README, re.S | re.M)
    assert found, "the section is gone"
    body = found.group(1)
    assert "presence_audit.unread" in body
    assert "exit code" in body
    assert "is not a key this build reads, so it has no effect" in body


def _readme_section() -> str:
    found = re.search(r"^## Saying a key given and not read\n(.*?)(?=^## |\Z)",
                      README, re.S | re.M)
    assert found, "the section is gone"
    return found.group(1)


def test_every_example_of_the_section_runs_as_written_and_prints_its_line():
    blocks = re.findall(r"^```[a-z]*\n(.*?)^```", _readme_section(), re.S | re.M)
    assert blocks, "no example read: the check read nothing"
    for block in blocks:
        promised = [line[2:] for line in block.splitlines()
                    if line.startswith("# unread key: ")]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            exec(compile(block, "README example", "exec"), {"__name__": "example"})
        assert err.getvalue().splitlines() == promised


# -- a key that is not text ---------------------------------------------------------------


class TestAKeyThatIsNotText:
    @pytest.mark.parametrize("key, printed", [(True, "True"), (7, "7"),
                                              (None, "None")])
    def test_it_is_said_by_its_printed_form(self, key, printed):
        (row,) = unread_keys({key: 1, "a": 2}, {"": frozenset({"a"})})
        assert (row.key, row.text, row.near) == (printed, False, None)
        assert _said([row], "P") == (
            f"unread key: P: {printed} is not a key this build reads, so it has "
            f"no effect -- it is not text\n")

    def test_a_yaml_on_read_as_true_at_a_list_depth(self):
        (row,) = unread_keys({"items": [{True: "x"}, {"name": "y"}]},
                             {"items[]": frozenset({"on", "name"})})
        assert _said([row], "P") == (
            "unread key: P: items[].True is not a key this build reads, so it "
            "has no effect -- it is not text (1 of 2)\n")

    def test_a_text_key_is_text(self):
        (row,) = unread_keys({"True": 1}, {"": frozenset()})
        assert row.text is True
        assert "not text" not in _said([row])


# -- the hint is the engine's, beyond ASCII too -----------------------------------------------


@pytest.mark.parametrize("given, read", [("straße", "strasse"),
                                         ("ﬁeld", "field"),
                                         ("STRASSE", "straße")])
def test_the_engine_gives_no_hint_on_these_and_neither_does_this(given, read):
    (row,) = unread_keys({given: 1}, {"": frozenset({read})})
    assert row.near is None


# -- one row, one line -----------------------------------------------------------------------


@pytest.mark.parametrize("key, shown", [("a\nb", "a\\nb"), ("a\rb", "a\\rb"),
                                        ("a\x07b", "a\\x07b"),
                                        ("a b", "a\\u2028b")])
def test_a_control_character_is_printed_escaped(key, shown):
    out = _said(unread_keys({key: 1}, {"": frozenset()}), "P")
    assert out.count("\n") == 1 and len(out.splitlines()) == 1
    assert f": {shown} is not a key" in out


# -- a plain string where a set of keys belongs ------------------------------------------------


class TestAStringForASet:
    def test_in_the_keys_read(self):
        with pytest.raises(ValueError, match=r"keys read at '' .*a string"):
            unread_keys({"name": 1}, {"": "name"})

    def test_in_the_carried_keys(self):
        with pytest.raises(ValueError, match=r"carried at '' .*a string"):
            unread_keys({"k": 1}, {"": frozenset()}, carried={"": "k"})

    def test_carried_that_is_no_mapping(self):
        with pytest.raises(ValueError, match=r"carried .*mapping"):
            unread_keys({}, {"": frozenset()}, carried=frozenset({""}))


# -- rules held one by one --------------------------------------------------------------------


def test_of_counts_only_the_entries_that_are_mappings():
    (row,) = unread_keys({"items": [{"zz": 1}, "text", 3]},
                         {"items[]": frozenset()})
    assert (row.given, row.of) == (1, 1)


def test_the_rows_come_back_sorted():
    payload = {"zz": 1, "aa": 2, "o": {"b": 1, "a": 2}}
    keys = {"o": frozenset(), "": frozenset({"o"})}
    rows = unread_keys(payload, keys)
    assert [(r.depth, r.key) for r in rows] == [("", "aa"), ("", "zz"),
                                                ("o", "a"), ("o", "b")]


# -- the last characters, and keys equal as Python holds them -----------------------------------


def test_a_lone_surrogate_is_escaped_so_a_strict_utf8_stream_takes_the_line():
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="utf-8", errors="strict")
    say_unread(unread_keys({"a\ud800b": 1}, {"": frozenset()}), "P", stream)
    stream.flush()
    assert raw.getvalue().decode("utf-8").startswith("unread key: P: a\\ud800b is")


def test_a_backslash_is_escaped_so_two_keys_never_print_alike():
    newline = _said(unread_keys({"a\nb": 1}, {"": frozenset()}), "P")
    backslash_n = _said(unread_keys({"a\\nb": 1}, {"": frozenset()}), "P")
    assert newline != backslash_n
    assert ": a\\nb is" in newline and ": a\\\\nb is" in backslash_n


def test_keys_equal_as_python_holds_them_are_one_row_and_a_nan_a_row_each():
    (one,) = unread_keys({"items": [{True: 1}, {1: 2}, {1.0: 3}]},
                         {"items[]": frozenset()})
    assert (one.key, one.given, one.of) == ("True", 3, 3)
    nan = float("nan")
    rows = unread_keys({"items": [{nan: 1}, {float("nan"): 2}]},
                       {"items[]": frozenset()})
    assert [(r.key, r.given, r.of) for r in rows] == [("nan", 1, 2), ("nan", 1, 2)]
    doc = " ".join((unread_keys.__doc__ or "").split())
    assert "equal as Python holds them" in doc and "nan" in doc


def test_a_key_that_is_not_text_is_printed_by_repr_not_str():
    when = datetime.date(2026, 1, 2)
    (row,) = unread_keys({when: 1}, {"": frozenset()})
    assert row.key == "datetime.date(2026, 1, 2)"


def test_a_key_that_is_not_text_never_has_a_hint():
    (row,) = unread_keys({True: 1}, {"": frozenset({"true", "True"})})
    assert row.near is None


def test_bytes_for_a_set_of_keys_is_refused():
    with pytest.raises(ValueError, match="a string"):
        unread_keys({"name": 1}, {"": b"name"})
