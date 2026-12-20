"""Say a key a file gave and its loader never read.

A loader that reads the keys it knows and passes over the rest makes every
misspelt or misplaced key silent: the file loads, the key has no effect, and
the run reports as if it had never been written. This module is the one place
the comparison, the hint and the sentence live, so every loader that takes it
says such a key the same way.

A loader lists the keys it reads once, as a mapping from a depth path to the
keys read there:

- ``""`` the top of the file;
- ``"items[]"`` each entry of the list under ``items``;
- ``"origin"`` the mapping under ``origin``;
- ``"members.*"`` each value of the mapping under ``members``, whose own keys
  are names, not keys;
- and any path of those, such as ``"groups[].labels.*"``.

A mapping whose keys are data is compared only at a depth that is listed. Keys a
format lets a producer carry for other readers are tolerated by name and by
depth, in ``carried``, shaped as the keys read are; never by a pattern, never by
default, and never at a depth other than the one they are listed at.

Only a file that loaded is compared. Where the payload holds something other
than a mapping at a listed depth there is no row and no error: the loader's own
refusal is the answer there.

**Nothing here changes an exit code.** The sentence is a notice, written after
the verb's own lines; what the verb decides, it decides as before.

Standard library only, and no import from this package, so that a distribution
that does not depend on the library can carry this file byte for byte.
"""

from __future__ import annotations

import ast
import difflib
import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Iterable, Mapping, Optional

__all__ = ["Unread", "unread_keys", "say_unread", "keys_read_in_source",
           "SENTENCE", "HINT_CUTOFF"]

#: The engine's cutoff for a key's hint (`_did_you_mean`).
HINT_CUTOFF = 0.8

#: The sentence, one line a row. The hint and the count follow it when a row
#: has them.
SENTENCE = ("unread key: {source}: {where}{key} is not a key this build reads, "
            "so it has no effect")


@dataclass(frozen=True)
class Unread:
    """One key given at one depth and not read there.

    ``given`` and ``of`` are set at a list depth only: in how many of the
    list's entries the key was given, of how many entries compared. A key that
    is not text (a YAML ``on:`` read as ``True``, a number, ``None``) is held by
    its printed form, ``repr``, with ``text`` false, and has no hint.
    """

    depth: str
    key: str
    near: Optional[str]
    given: Optional[int] = None
    of: Optional[int] = None
    text: bool = True


def _near(key: str, read: Iterable[str]) -> Optional[str]:
    """The read key without case, else the nearest by difflib, else None.

    The engine's rule exactly: words lower-cased, as the engine does (not
    case-folded, so a non-ASCII pair it gives no hint gets none here), the read
    key's own spelling returned.
    """
    canonical: dict = {}
    for member in sorted(read):
        canonical.setdefault(member.lower(), member)
    folded = key.lower()
    if folded in canonical:
        return canonical[folded]
    near = difflib.get_close_matches(folded, list(canonical), n=1,
                                     cutoff=HINT_CUTOFF)
    return canonical[near[0]] if near else None


def _at(payload, depth: str):
    """The mappings at a depth path, and how many list entries were walked.

    Returns ``(mappings, entries)``; ``entries`` is None unless the path's last
    segment is a list. Anything that is not the shape the path asks for is
    passed over: it is the loader's to refuse.
    """
    found = [payload]
    entries = None
    segments = depth.split(".") if depth else []
    for segment in segments:
        nxt = []
        if segment == "*":
            for holder in found:
                if isinstance(holder, Mapping):
                    nxt.extend(holder.values())
            entries = None
        elif segment.endswith("[]"):
            name = segment[:-2]
            for holder in found:
                if isinstance(holder, Mapping) and isinstance(holder.get(name), list):
                    nxt.extend(holder[name])
            entries = True
        else:
            for holder in found:
                if isinstance(holder, Mapping) and segment in holder:
                    nxt.append(holder[segment])
            entries = None
        found = nxt
    mappings = [m for m in found if isinstance(m, Mapping)]
    return mappings, (len(mappings) if entries else None)


def unread_keys(payload, keys_read: Mapping[str, Iterable[str]], *,
                carried: Mapping[str, Iterable[str]] = MappingProxyType({})) -> list:
    """One `Unread` per (depth, key) given and not read, sorted by depth, key.

    Keys equal as Python holds them (``True``, ``1``, ``1.0``) are one row, and
    a nan, equal to nothing, is a row for each entry that gives one.

    ``keys_read`` maps each depth path the loader reads to the keys it reads
    there. ``carried`` has the same shape: per depth, the keys a format lets a
    producer carry there, which give no row at that depth and are said like
    any other key at another. A carried depth that ``keys_read`` does not list
    raises `ValueError` at the call: a key carried where nothing is compared
    is a mistake in the caller's constants.

    The count ``(given of of)`` is set only at a depth that ends in a list
    (``"items[]"``), and ``of`` counts the entries that are mappings: an entry
    that is not one is the loader's to refuse. A depth ending in a mapping or
    in ``*`` carries no count.
    """
    _check_shape(keys_read, "keys read")
    if not isinstance(carried, Mapping):
        raise ValueError(
            f"carried must be a mapping from depth to keys, as the keys read "
            f"are; got {type(carried).__name__}")
    _check_shape(carried, "keys carried")
    stray = sorted(set(carried) - set(keys_read))
    if stray:
        raise ValueError(
            f"carried keys are listed at {', '.join(map(repr, stray))}, which is "
            f"not a depth the keys read list; a key carried where nothing is "
            f"compared is a mistake in the caller's constants")
    rows = []
    for depth, read in keys_read.items():
        read = frozenset(read)
        tolerated = frozenset(carried.get(depth, ()))
        mappings, of = _at(payload, depth)
        given: dict = {}
        for mapping in mappings:
            for key in mapping:
                if isinstance(key, str) and (key in read or key in tolerated):
                    continue
                given[key] = given.get(key, 0) + 1
        for key, count in given.items():
            text = isinstance(key, str)
            rows.append(Unread(depth, key if text else repr(key),
                               _near(key, read) if text else None,
                               count if of is not None else None, of, text))
    return sorted(rows, key=lambda r: (r.depth, r.key))


def _check_shape(sets, what: str) -> None:
    if not isinstance(sets, Mapping):
        raise ValueError(f"the {what} must be a mapping from depth to keys; "
                         f"got {type(sets).__name__}")
    for depth, keys in sets.items():
        if isinstance(keys, (str, bytes)):
            raise ValueError(
                f"the {what} at {depth!r} are given as a string, {keys!r}; a "
                f"string would be read as its characters, so give a set of keys")


def _one_line(text: str) -> str:
    """Every control or line-breaking character escaped, so a row is a line."""
    return "".join(
        ch.encode("unicode_escape").decode("ascii")
        if unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") else ch
        for ch in text)


def say_unread(rows: Iterable[Unread], source: str, stream) -> int:
    """Write one line a row to ``stream``; nothing when there are none.

    Returns the number of lines written. The verb calls it after every other
    line it writes; in a command line ``stream`` is stderr. A control or
    line-breaking character or a lone surrogate in a key or in the source is
    printed escaped (a newline as backslash-n), so each row stays one line and
    a strict UTF-8 stream takes it; a backslash in a key is doubled, so an
    escaped key and one holding those very characters never print alike.
    """
    written = 0
    for row in sorted(rows, key=lambda r: (r.depth, r.key)):
        line = SENTENCE.format(source=source,
                               where=f"{row.depth}." if row.depth else "",
                               key=row.key.replace("\\", "\\\\"))
        if not row.text:
            line += " -- it is not text"
        if row.near is not None:
            line += f" -- did you mean `{row.near}`?"
        if row.given is not None and row.of is not None:
            line += f" ({row.given} of {row.of})"
        stream.write(_one_line(line) + "\n")
        written += 1
    return written


def _literal(node) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def keys_read_in_source(source_text: str,
                        names_by_depth: Mapping[str, Iterable[str]]) -> dict:
    """The string literals a loader's source reads, per depth: ``{depth: set}``.

    For the test every loader keeps beside its listed keys: compare the result
    with the listed set both ways, a key read and not listed, and a key listed
    and read by no line. ``names_by_depth`` maps each depth to the local
    variable names bound to it in the loader (a single name may be given as a
    string). A read is ``name.get("k")``, ``name.pop("k")``, ``name["k"]``
    (loaded, not assigned), ``name.setdefault("k")``, and ``"k" in name``,
    ``"k" not in name`` or ``"k" in name.keys()``.

    Its limit: only a literal key read from a named local variable, in the
    forms above, is seen. Not seen: a key read through a variable
    (``for key in ("a", "b"): name.get(key)``), which is not a literal;
    an attribute holder (``self.doc["k"]``); a chained get
    (``doc.get("a", {}).get("k")``, where only ``"a"`` is seen);
    a match pattern (``case {"k": v}``); getattr; a walrus
    (``(d := doc)["k"]``); and a keyword key (``doc.get(key="k")``). Such a read is rewritten to a form
    above, or the test names that key itself. A name bound to two depths in
    two functions counts for both.
    """
    by_name: dict = {}
    found: dict = {}
    for depth, names in names_by_depth.items():
        found[depth] = set()
        for name in ([names] if isinstance(names, str) else names):
            by_name.setdefault(name, []).append(depth)

    def add(holder, key):
        if key is not None and isinstance(holder, ast.Name):
            for depth in by_name.get(holder.id, ()):
                found[depth].add(key)

    for node in ast.walk(ast.parse(source_text)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("get", "pop", "setdefault") and node.args):
            add(node.func.value, _literal(node.args[0]))
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            add(node.value, _literal(node.slice))
        elif isinstance(node, ast.Compare):
            left = node.left
            for op, right in zip(node.ops, node.comparators):
                if isinstance(op, (ast.In, ast.NotIn)):
                    keys = isinstance(right, ast.Call) and not right.args and getattr(right.func, "attr", "") == "keys"
                    add(right.func.value if keys else right, _literal(left))
                left = right
    return found
