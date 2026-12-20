"""Compare two captures of the same system: what changed between them?

`compare` in this package answers *does the system match its declaration*. This
answers a different question, and the difference is the whole reason the module
exists: **which declared points did this change remove, rename, or re-threshold?**

Those two are not the same check, and running the first one twice does not
produce the second. A change that renames a point to a differently spelled form
of the same name still matches the declaration under the normalised matcher, so a
declaration diff reports nothing while every dashboard, alert rule and query keyed
on the old string goes quiet. A change that widens a threshold both captures agree
on is invisible for the same reason. The comparison has to be capture against
capture, with the declaration out of it.

**Identity is layered, and the layering is what makes a rename derivable.** A
point is paired to its counterpart by NAME first -- the string every downstream
consumer keys on -- and whatever is left is paired by ADDRESS *with the units and
resource type agreeing*, because some sources number points positionally and
inserting one shifts every address after it. A pair that matched that way with two
different names is a rename, stated as one. A point whose name and address both
changed is reported as one removal and one addition, and the report says so rather
than guessing which addition replaced which removal: there is no evidence in two
walks that would settle it, and a wrong guess reads exactly like a right one.

**An incomplete capture withholds absence, on both sides.** The rule `compare`
applies to one capture applies here twice over. A partial *after* capture renders
as a change that deleted a whole subtree of points, which is the most alarming
possible way to report a network timeout.

**An aggregation prefix is DECLARED, never inferred.** A BMC that aggregates a
satellite controller prefixes the resources it republishes, and a prefix that
changes across a firmware or topology change moves every name behind it at once --
which reads here as a mass removal plus a mass addition. `--aggregation-prefix
OLD=NEW` is how an operator states that the two are the same subtree, and the
pairing it produces is annotated so a reader can see the claim it rests on. Nothing
auto-pairs: a prefix map is a claim about topology, and topology claims are
declared. What this module does on its own is *notice* the shape -- a set of names
sharing one leading string vanishing while an identically-shaped set sharing
another appears -- and say so, naming the two prefixes it saw. Surfaced, not
assumed.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Sequence

from . import vocabulary as _vocabulary
from .protocols import Capture, CapturedPoint

__all__ = ["Change", "RegressionReport", "compare_walks", "parse_prefix_map",
           "REGRESSION_KINDS"]

# What counts as *worse*, and therefore fails a firmware gate. The split is not
# about how surprising a change is: it is about whether something that worked
# before stops working now. A point appearing is news; a point vanishing, going
# quiet, changing the name it is keyed under, changing its units, or losing a
# threshold is a downstream consumer breaking.
#: In the core's own word, and written as literals at the sites below, so the
#: kinds this module emits can be read off it -- a consumer's suite does
#: exactly that. A report spells a kind naming a point in the vertical's own
#: noun (`vocabulary.spelled_kind`); a change always carries the neutral one.
REGRESSION_KINDS = frozenset({
    "point_removed", "point_renamed", "reading_lost", "point_disabled",
    "threshold_removed", "threshold_moved", "units_changed",
})


@dataclass(frozen=True)
class Change:
    """One difference between two captures, about one point."""

    kind: str
    point: str
    detail: str
    before_path: str | None = None
    after_path: str | None = None

    @property
    def is_regression(self) -> bool:
        # UNION with the domain's own. The set above is the core's, and a
        # vertical's own kinds were never in it -- so a domain finding the report
        # carried scored as nothing, and `exit_code` reported clean over a defect
        # printed two lines above it. The core's members stay: a vocabulary says
        # which of ITS kinds count, and does not get to say that a declared point
        # being absent does not.
        return (self.kind in REGRESSION_KINDS
                or self.kind in _vocabulary.regression_kinds())

    def __str__(self) -> str:
        return f"[{self.kind}] {self.point} -- {self.detail}"


@dataclass
class RegressionReport:
    changes: list[Change] = field(default_factory=list)
    before_count: int = 0
    after_count: int = 0
    paired: int = 0
    # How many of `paired` were paired only because the operator declared an
    # aggregation prefix map. Counted separately because it is the one part of the
    # pairing that rests on a claim this module did not verify.
    prefix_paired: int = 0
    complete: bool = True
    absence_withheld: bool = False
    # Whether both walks recorded which properties each object carried. A capture
    # written before that existed carries no such record, so field drift cannot be
    # computed -- and saying nothing drifted would be a claim made on no evidence.
    fields_comparable: bool = False

    @property
    def regressions(self) -> list[Change]:
        return [c for c in self.changes if c.is_regression]

    @property
    def compared_nothing(self) -> bool:
        """Neither capture held a single point, so no change could be seen.

        Two empty captures pair nothing, remove nothing and add nothing, and a
        report of *no changes* over them reads exactly like an upgrade that
        changed nothing. Derived from the counts rather than stored beside
        them, so the flag cannot disagree with the numbers it summarises.
        """
        return self.before_count == 0 and self.after_count == 0

    def counts(self) -> dict[str, int]:
        by_kind: dict[str, int] = {}
        for change in self.changes:
            by_kind[change.kind] = by_kind.get(change.kind, 0) + 1
        return by_kind


def _index(points: Sequence[CapturedPoint]) -> tuple[
        dict[str, list[CapturedPoint]], dict[str, CapturedPoint]]:
    """Every point by name, in capture order; by address, the first.

    Takes the POINTS, not the capture. Reading `capture.points` here as well as
    in the caller is what made every pairing depend on a capture handing back
    the same objects twice -- see `_compare_walks`.

    A LIST PER NAME, because a capture can hold one name at two addresses and
    both points survive. Keeping only the first of each name paired first with
    first whatever their addresses, so two captures listing the same two points
    in the other order reported one removal and one addition where nothing had
    moved. Which point of a name pairs with which is `_pair_by_name`'s rule.
    """
    by_name: dict[str, list[CapturedPoint]] = {}
    by_path: dict[str, CapturedPoint] = {}
    for point in points:
        by_name.setdefault(point.name, []).append(point)
        by_path.setdefault(point.path, point)
    return by_name, by_path


def _pair_by_name(olds: Sequence[CapturedPoint],
                  news: Sequence[CapturedPoint]) -> list[tuple[CapturedPoint, CapturedPoint]]:
    """Pair the points of one name across two captures, each point at most once.

    **By address where the addresses settle it:** when every address on one
    side is also on the other -- the points were reordered, or some were
    removed, or some were added -- a point pairs with a counterpart at the
    same address, and what is left over is exactly what came or went. The
    addresses are compared as SETS, so a side that holds one address twice
    counts as holding it; its copies pair in capture order while the other
    side has copies of that address left, and a copy with none left goes to
    the address pass with the rest.

    **Otherwise exactly as before this rule:** the name's first point with its
    first, and every other point of the name to the address pass, where what
    stays unpaired is a removal or an addition. Nothing in two captures says
    which of several same-name points is which when no address settles it, so
    this changes no answer there. Open: a source that numbers its addresses by
    position reads, after an insertion, as a removal and an addition, as it
    always has; and a pair made by position is said by no change of its own.

    Cost: one dictionary per name, one lookup per point -- linear in the
    points of the name.
    """
    if not olds or not news:
        return []
    old_paths = {p.path for p in olds}
    new_paths = {p.path for p in news}
    if not (old_paths <= new_paths or new_paths <= old_paths):
        return [(olds[0], news[0])]
    waiting: dict = {}
    for new in news:
        waiting.setdefault(new.path, deque()).append(new)
    pairs: list[tuple[CapturedPoint, CapturedPoint]] = []
    for old in olds:
        left = waiting.get(old.path)
        if left:
            pairs.append((old, left.popleft()))
    return pairs


def prefix_pairs(renames: Sequence[Sequence[str]]) -> list[tuple[str, str]]:
    """Read (OLD, NEW) pairs given as two values, with no separator involved.

    THE FORM FOR NAMES THAT CONTAIN AN EQUALS SIGN, and one whole family of
    address does: every OPC UA node id is `ns=2;s=...`. `parse_prefix_map`
    partitions on the first `=`, so such an OLD prefix cannot be written down
    there at all -- `ns=2;s==ns=2;s=L1.` reads as a rename of `ns`, declares
    nothing that matches, and produces the mass-removal report the flag exists
    to prevent, with no typo anywhere for anyone to find.

    Kept as a second entry point rather than a change to the first, because the
    string form is what a command line has and two published tools pass it
    through. A caller building pairs itself was always able to hand
    `compare_walks` its own list; this names that path and refuses the same
    empty declarations, so it is the flag form of a capability that existed.
    """
    parsed: list[tuple[str, str]] = []
    for rename in renames:
        try:
            old, new = rename
        except (TypeError, ValueError):
            raise ValueError(
                f"a rename is exactly two values, an old prefix and a new one; "
                f"got {rename!r}") from None
        old, new = str(old), str(new)
        if not old and not new:
            raise ValueError(
                "a rename with neither an old nor a new prefix declares nothing")
        parsed.append((old, new))
    return parsed


def parse_prefix_map(entries: Sequence[str]) -> list[tuple[str, str]]:
    """Read `OLD=NEW` pairs, or raise `ValueError` naming what was wrong.

    Raises rather than skipping. A prefix map is the operator asserting that two
    subtrees are the same one, and a typo that silently declared nothing would
    produce the full mass-removal report the flag was passed to prevent -- with no
    sign that the flag had not been understood.

    **THE OLD PREFIX CANNOT CONTAIN AN EQUALS SIGN.** The split is on the first
    one, so it is the NEW half that may carry them. This is a property of the
    string form and not a bug in the split -- there is no separator a prefix
    cannot contain -- and it is stated because the failure it produces is the
    silent one: a prefix read short declares a rename nothing matches, and the
    report is the mass removal, with no typo to find. `prefix_pairs` takes the
    two halves separately and has no separator to escape.
    """
    parsed: list[tuple[str, str]] = []
    for entry in entries:
        old, sep, new = entry.partition("=")
        if not sep:
            raise ValueError(
                f"--aggregation-prefix {entry!r} is not OLD=NEW. The old prefix is "
                f"the one in the earlier walk; an empty new prefix is allowed and "
                f"means the prefix was dropped, and an empty OLD is allowed and "
                f"means a prefix was added to every name. An old prefix that "
                f"itself contains an equals sign cannot be written in this form "
                f"at all -- pass the two halves to `prefix_pairs` instead")
        if not old and not new:
            # `=` on its own declares nothing and would match every name, so it
            # reads as a typo for one of the two useful forms rather than as an
            # instruction. Refusing it costs nothing; accepting it would make a
            # mistyped flag look like a flag that worked.
            raise ValueError(
                f"--aggregation-prefix {entry!r} has neither an old nor a new "
                f"prefix, so it declares no rename at all")
        parsed.append((old, new))
    return parsed


def _apply_prefix(name: str, prefix_map: Sequence[tuple[str, str]]) -> str:
    """Rewrite a leading declared prefix. First match wins, longest first.

    **Longest first is load-bearing.** Given `HMC_=GPU_` and `HMC_0_=GPU_0_`, a
    shortest-first pass rewrites `HMC_0_Temp1` with the first entry and produces
    `GPU_0_Temp1` only by coincidence -- and produces the wrong answer as soon as
    the two entries disagree about what follows. Sorting here rather than asking the
    operator to order the flags keeps the map a set of claims rather than a program.
    """
    for old, new in sorted(prefix_map, key=lambda pair: len(pair[0]), reverse=True):
        if name.startswith(old):
            return new + name[len(old):]
    return name


def _pair(before_points: Sequence[CapturedPoint], after_points: Sequence[CapturedPoint],
          prefix_map: Sequence[tuple[str, str]] = ()) -> tuple[
              list[tuple[CapturedPoint, CapturedPoint]], list[CapturedPoint], list[CapturedPoint],
              list[tuple[CapturedPoint, CapturedPoint]]]:
    before_names, before_paths = _index(before_points)
    after_names, after_paths = _index(after_points)

    pairs: list[tuple[CapturedPoint, CapturedPoint]] = []
    prefixed: list[tuple[CapturedPoint, CapturedPoint]] = []
    claimed_before: set[int] = set()
    claimed_after: set[int] = set()

    def unclaimed(points, claimed):
        return [p for p in points or () if id(p) not in claimed]

    for name, olds in before_names.items():
        for old, new in _pair_by_name(olds, after_names.get(name, [])):
            pairs.append((old, new))
            claimed_before.add(id(old))
            claimed_after.add(id(new))

    # The declared pass, and it sits here for a reason: an operator's claim about
    # topology outranks the positional-URI heuristic below, and cannot outrank an
    # exact name match, which needs no claim at all.
    #
    # **The NAME is rewritten and the URI is not.** The name is the string every
    # dashboard, alert rule and trend query keys on, so it is the field whose change
    # reads as remove-plus-add. Rewriting the address as well would pair points whose
    # names had also changed -- and a name change on top of a prefix change is
    # exactly the case the existing rule refuses to guess at.
    if prefix_map:
        for name, olds in before_names.items():
            rewritten = _apply_prefix(name, prefix_map)
            if rewritten == name:
                continue
            for old, new in _pair_by_name(
                    unclaimed(olds, claimed_before),
                    unclaimed(after_names.get(rewritten), claimed_after)):
                pairs.append((old, new))
                prefixed.append((old, new))
                claimed_before.add(id(old))
                claimed_after.add(id(new))

    # Third pass, over what the name passes could not place. A URI that survived
    # while its name changed is the rename case; nothing else in two walks
    # distinguishes it from a coincidence, and the URI is the closest thing
    # Redfish has to a stable identifier for a resource.
    #
    # **A URI on its own is not enough, and this was measured rather than
    # reasoned.** Some sources number points positionally -- an address ending in
    # a running index -- so INSERTING one point shifts every address after it. The
    # first cut of this pass paired on address alone and reported two confident
    # renames against a capture that had renamed nothing: a point had been added at
    # the front, and every position moved up one.
    #
    # So the URI must be corroborated by something the rename would not have
    # changed. Units and resource type are what a capture carries: a point still
    # reports the same units after it is renamed, while the point that merely
    # inherited its position is usually measuring something else entirely. A change
    # that renames a point AND changes its units at once is reported as a
    # removal and an addition, which is the honest answer -- there is no longer
    # any evidence tying the two together.
    for path, old in before_paths.items():
        if id(old) in claimed_before:
            continue
        new = after_paths.get(path)
        if new is None or id(new) in claimed_after:
            continue
        if not _vocabulary.member("same_point")(old, new):
            continue
        pairs.append((old, new))
        claimed_before.add(id(old))
        claimed_after.add(id(new))

    gone = [s for s in before_points if id(s) not in claimed_before]
    arrived = [s for s in after_points if id(s) not in claimed_after]
    return pairs, gone, arrived, prefixed


def _common_prefix(names: Sequence[str]) -> str:
    """The longest string every name starts with.

    Computed against the lexicographic extremes, which bound it: any character
    where the smallest and largest names agree is one every name between them
    agrees on too.
    """
    if not names:
        return ""
    first, last = min(names), max(names)
    for index, character in enumerate(first):
        if index >= len(last) or last[index] != character:
            return first[:index]
    return first


def _undeclared_prefix_shift(gone: Sequence[CapturedPoint],
                             arrived: Sequence[CapturedPoint]) -> Change | None:
    """A whole subtree vanishing while an identically-shaped one appears.

    **Reports and does not pair.** The removals stay removals and the gate still
    fails, which is the honest answer: this module has seen a shape consistent with
    an aggregation prefix change and has no evidence that is what happened. Naming
    the prefix it saw is what turns a wall of removals into something an operator
    can act on in one step -- either by declaring the map or by discovering that a
    controller really did go away.

    **No separator is assumed.** The reported prefix is the measured longest common
    leading string, whatever it turns out to be. Trimming it back to the last
    underscore would be guessing at a convention, and the untrimmed string is both
    true and directly usable as `--aggregation-prefix`.

    **Only when the whole unpaired set shifts together.** Partitioning a mixed set
    of removals into subtrees is the guess this refuses to make, so a genuinely
    removed point sitting alongside a shifted subtree suppresses the report. That
    is a miss rather than a wrong answer, and it is the right way round.
    """
    if len(gone) < 2 or len(arrived) < 2:
        # One name changing is a rename, and there is already a pass for that.
        return None
    gone_names = [s.name for s in gone]
    arrived_names = [s.name for s in arrived]
    if len(set(gone_names)) != len(gone_names) or len(set(arrived_names)) != len(
            arrived_names):
        return None

    old_prefix = _common_prefix(gone_names)
    new_prefix = _common_prefix(arrived_names)
    if not old_prefix or not new_prefix or old_prefix == new_prefix:
        return None
    if {n[len(old_prefix):] for n in gone_names} != {
            n[len(new_prefix):] for n in arrived_names}:
        return None

    return Change(
        "aggregation_prefix_shift", "(topology)",
        f"{len(gone_names)} {_vocabulary.noun()[1]} whose names all begin "
        f"{old_prefix!r} are gone, "
        f"and {len(arrived_names)} whose names all begin {new_prefix!r} have "
        f"appeared with identical remainders. That is the shape of an aggregation "
        f"prefix change, and it is reported rather than paired: nothing in two "
        f"walks says a satellite was renamed instead of replaced. If that is what "
        f"happened, re-run with --aggregation-prefix {old_prefix}={new_prefix}")


def _compare_thresholds(old: CapturedPoint, new: CapturedPoint, changes: list[Change]) -> None:
    for slot, value in sorted(old.thresholds.items()):
        bound, level = slot
        current = new.thresholds.get(slot)
        if current is None:
            changes.append(Change(
                "threshold_removed", new.name,
                f"the earlier walk carried a {bound} {level} threshold at {value:g}; "
                f"this one carries none. Nothing will alarm on that limit again",
                old.path, new.path))
        elif not _close(current, value):
            changes.append(Change(
                "threshold_moved", new.name,
                f"{bound} {level} was {value:g}, is now {current:g}",
                old.path, new.path))
    for slot, value in sorted(new.thresholds.items()):
        if slot not in old.thresholds:
            bound, level = slot
            changes.append(Change(
                "threshold_added", new.name,
                f"a {bound} {level} threshold at {value:g} appeared, where the "
                f"earlier walk carried none", old.path, new.path))


def _close(a: float, b: float, *, rel: float = 1e-6) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(a), abs(b))


def compare_walks(before: Capture, after: Capture, *,
                  prefix_map: Sequence[tuple[str, str]] = (),
                  vocabulary=None) -> RegressionReport:
    """Diff two captures of one system, oldest first.

    `vocabulary` supplies the domain for this call only; omit it and the
    registered one is used. See `vocabulary.using`.
    """
    with _vocabulary.using(vocabulary):
        return _compare_walks(before, after, prefix_map=prefix_map)


def _compare_walks(before: Capture, after: Capture, *,
                   prefix_map: Sequence[tuple[str, str]] = ()) -> RegressionReport:
    """Diff two walks of one machine, oldest first.

    `prefix_map` is the operator's declared aggregation-prefix map, `(old, new)`
    pairs. Empty is the normal case and changes nothing.
    """
    # READ ONCE, AND THIS IS THE WHOLE OF THE FIX ABOVE.
    #
    # Every pairing pass below claims points into `claimed_before` /
    # `claimed_after` by object identity, and the leftovers were then computed by
    # reading `capture.points` a SECOND time. `points` is typed `->
    # Iterable[CapturedPoint]` and nothing in the protocol says the same objects
    # come back twice; the kit's own sample capture builds a fresh list on every
    # read, which is the natural reading and the one the kit teaches. Against
    # such a capture nothing was ever claimed, and a capture compared with
    # ITSELF came back as every point removed and every point re-added.
    #
    # The alternative was to require identity-stable `points` in the protocol
    # and check it in the kit -- which would make the kit's own stand-in the
    # first thing to fail, and would put a requirement on every vertical to fix
    # an assumption that only this module makes.
    before_points = list(before.points)
    after_points = list(after.points)
    report = RegressionReport(before_count=len(before_points), after_count=len(after_points),
                              complete=before.complete and after.complete,
                              fields_comparable=_vocabulary.member("captures_comparable")(before, after))
    changes: list[Change] = []

    pairs, gone, arrived, prefixed = _pair(before_points, after_points, prefix_map)
    report.paired = len(pairs)
    report.prefix_paired = len(prefixed)

    renamed_by_prefix = {id(new) for _, new in prefixed}
    for old, new in prefixed:
        # Annotated, not silent. The pairing rests on a claim the operator made and
        # this module cannot check, so the report says which claim and over what.
        changes.append(Change(
            "aggregation_prefix_paired", new.name,
            f"paired with {old.name!r} from the earlier capture through the "
            f"declared prefix map. Everything below about this "
            f"{_vocabulary.noun()[0]} is judged on that claim; nothing here "
            f"verified it", old.path, new.path))

    for old, new in pairs:
        if old.name != new.name and id(new) not in renamed_by_prefix:
            changes.append(Change(
                "point_renamed", new.name,
                f"reported as {old.name!r} in the earlier capture and "
                f"{new.name!r} in this one, at the same address. Every dashboard, "
                f"alert rule and trend query keyed on the old string stops "
                f"matching",
                old.path, new.path))
        # Change rules only this domain can state. Each one reads something the
        # other bridge's capture does not have, so the neutral gate asks rather
        # than knowing.
        changes.extend(_vocabulary.member("point_changes")(
            old, new, comparable=report.fields_comparable))
        _compare_thresholds(old, new, changes)

    if report.complete:
        # Emitted before the removals it explains, and it is why this kind sorts
        # first. A reader who meets forty removals and then the note has already
        # started writing the incident.
        shift = _undeclared_prefix_shift(gone, arrived)
        if shift is not None:
            changes.append(shift)
        for old in gone:
            changes.append(Change(
                "point_removed", old.name,
                f"reported at {old.path} in the earlier capture and not reported "
                f"at all in this one, under any name or address", old.path, None))
        for new in arrived:
            changes.append(Change(
                "point_added", new.name,
                f"reported at {new.path} in this walk and absent from the earlier "
                f"one", None, new.path))
    else:
        # Withheld deliberately, both directions. See the module docstring: a
        # partial walk renders as a firmware that deleted the machine.
        report.absence_withheld = True
        incomplete = "the earlier" if not before.complete else "this"
        if not before.complete and not after.complete:
            incomplete = "both"
        changes.append(Change(
            "walk_incomplete", "(walk)",
            f"{incomplete} capture did not complete, so a point missing from it "
            f"cannot be told apart from a subtree that was never read. "
            f"{_vocabulary.noun()[1].capitalize()} appearing and disappearing are "
            f"not reported"))

    changes.extend(_vocabulary.member("capture_changes")(before, after))

    report.changes = changes
    return report
