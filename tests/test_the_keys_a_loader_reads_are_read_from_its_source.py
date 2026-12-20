"""The keys a loader reads, read again from its source.

`keys_read_in_source` is what each loader's own test calls to hold its listed
keys against the lines that read them, both ways: a literal key read and not
listed, and a listed key that no line reads.
"""

from __future__ import annotations

import pytest

from presence_audit.unread import keys_read_in_source

LOADER = '''
def load(path):
    doc = parse(path)
    name = doc.get("name")
    if "items" in doc:
        for entry in doc["items"]:
            kind = entry.get("kind", "x")
            flag = entry.pop("flag", None)
            if "Note" not in entry:
                pass
    origin = doc.get("origin") or {}
    via = origin["via"]
    other = unrelated.get("not_ours")
    key = "through_a_variable"
    doc.get(key)
    doc["written"] = 1
    return name
'''


class TestKeysReadInSource:
    def test_each_form_on_each_named_variable(self):
        found = keys_read_in_source(
            LOADER, {"": {"doc"}, "items[]": {"entry"}, "origin": {"origin"}})
        assert found == {"": {"name", "items", "origin"},
                         "items[]": {"kind", "flag", "Note"},
                         "origin": {"via"}}

    def test_a_depth_with_no_read_is_an_empty_set(self):
        assert keys_read_in_source(LOADER, {"none": {"absent_name"}}) == {
            "none": set()}

    def test_a_name_may_be_given_as_one_string(self):
        assert keys_read_in_source(LOADER, {"origin": "origin"}) == {
            "origin": {"via"}}

    def test_it_says_its_limit(self):
        doc = keys_read_in_source.__doc__ or ""
        assert "variable" in doc and "literal" in doc

    def test_it_closes_the_check_both_ways_on_a_listed_set(self):
        listed = {"": frozenset({"name", "items", "origin", "never_read"}),
                  "items[]": frozenset({"kind", "flag"})}
        found = keys_read_in_source(LOADER, {"": {"doc"}, "items[]": {"entry"}})
        assert found["items[]"] - listed["items[]"] == {"Note"}       # (a)
        assert listed[""] - found[""] == {"never_read"}               # (b)




def test_a_compare_chain_reads_the_literal_beside_the_holder():
    assert keys_read_in_source('if "j" < "k" in doc: pass', {"": "doc"}) == {
        "": {"k"}}


def test_setdefault_and_keys_are_read():
    source = 'doc.setdefault("s", 1)\nif "k" in doc.keys(): pass\n'
    assert keys_read_in_source(source, {"": "doc"}) == {"": {"s", "k"}}


UNSEEN = {
    "an attribute holder": 'self.doc["a"]',
    "a chained get": 'doc.get("x", {}).get("a")',
    "a match pattern": 'match doc:\n    case {"a": v}: pass',
    "getattr": 'getattr(doc, "a")',
    "a walrus": 'if (d := doc)["a"]: pass',
    "a keyword key": 'doc.get(key="a")',
}


@pytest.mark.parametrize("form", sorted(UNSEEN))
def test_each_form_its_docstring_names_unseen_is_unseen_and_named(form):
    assert "a" not in keys_read_in_source(UNSEEN[form], {"": {"doc", "self"}})[""]
    assert form in (keys_read_in_source.__doc__ or "")
