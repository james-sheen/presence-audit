"""Compare what is declared against what is reported. This is the product.

Every other module exists to feed this one. The comparison answers a question no
tool watching live values asks, because none of them read the declaration:
**which declared points should be here and are not?**

Three design commitments, each of which costs code and each of which exists
because the cheap version produces a confidently wrong report:

**Matching is layered and always attributed.** A declared name matches a live one
exactly, or after normalisation, or -- for the roughly one name in eight that
carries a runtime template like `$bus` -- through a pattern derived from that
template. Every match records *how* it was made, so a fuzzy match is visible in
the output rather than indistinguishable from an exact one. A tool that silently
fuzzy-matches will eventually pair two unrelated points and report a clean
capture.

**An incomplete capture is not an empty one.** If any fetch failed, absence
findings are withheld entirely rather than reported against a partial picture.
A transport failure that renders as a page of missing points is worse than no
report, because someone will act on it.

**Presence is three-valued, not two.** Present and reading, present but disabled
or unreadable, and entirely absent are three different conditions with three
different responses. Collapsing the middle one into either neighbour loses the
case this tool was built for -- the disabled point that nothing displays.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from .protocols import DeclarationSource, DeclaredPoint
from . import exit_contract as _exit_contract
from . import vocabulary as _vocabulary
from .protocols import Capture, CapturedPoint

__all__ = ["Finding", "Match", "DiffReport", "compare", "normalise_name",
           "expects_reading"]

# Findings that mean something got worse. The CLI exits non-zero on these so a
# firmware-upgrade gate can fail a release candidate in CI.
REGRESSION_KINDS = frozenset({
    "declared_absent", "declared_unreadable", "declared_disabled",
    "threshold_missing", "threshold_drift", "threshold_direction_conflict",
    "interface_divergence",
})

_SEPARATORS = re.compile(r"[\s_\-]+")

# The template vocabulary lives in one place -- see entity_manager.TEMPLATE_VARS.
# Defining it twice is how the two copies come to disagree, and the direction
# they disagree in here is the dangerous one: a matcher that recognises fewer
# variables than the reader silently wildcards the difference.


def _shown(reading: Any) -> str:
    """A reading as a finding shows it: a number through `:g`, anything else as it is.

    The protocol types `CapturedPoint.reading` as `Optional[float]`, and the one line
    that printed it trusted that. A vertical whose point returned its figure as text --
    to keep every digit of a balance-sheet total -- took the whole run down there with
    a `ValueError` about a format code, and a live point with no number did the same
    with a `TypeError`. The finding is this package's to write; the type is the
    vertical's to get right, and one is no longer the other's crash.
    """
    if reading is None:
        return "a reading with no number"
    if isinstance(reading, bool) or not isinstance(reading, (int, float)):
        return str(reading)
    return f"{reading:g}"


@dataclass(frozen=True)
class Finding:
    """One thing the comparison found, about one point."""

    kind: str
    point: str
    detail: str
    declared_in: str | None = None
    live_path: str | None = None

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


@dataclass(frozen=True)
class Match:
    declared: DeclaredPoint
    live: CapturedPoint
    how: str          # "exact" | "order" | "normalised" | "template"


@dataclass
class DiffReport:
    findings: list[Finding] = field(default_factory=list)
    matches: list[Match] = field(default_factory=list)
    unmatched_declared: list[DeclaredPoint] = field(default_factory=list)
    unmatched_live: list[CapturedPoint] = field(default_factory=list)
    walk_complete: bool = True
    absence_withheld: bool = False
    # Declarations excluded from expectation because their Type does not produce a
    # reading, keyed by kind. Reported, never silently dropped -- an exclusion
    # nobody can see is indistinguishable from a checker that forgot to look.
    not_point_kinds: dict[str, list] = field(default_factory=dict)
    #: The vocabulary this report was BUILT with, when the caller supplied one.
    #:
    #: A report is read after the call that made it returns, and `counts()`
    #: asks the vocabulary what its kinds are called. Without this the argument
    #: to `compare()` would build a report nobody could read: the comparison
    #: would use the domain you passed and the counts would come from whatever
    #: happened to be registered, or raise if nothing was. Found by writing the
    #: two-domain test, not by reasoning about it.
    #:
    #: `None` means the caller supplied nothing, and `using(None)` is a no-op,
    #: so a report built the old way still reads the registry exactly as before.
    vocabulary: Any = None
    # DeclarationSource sources other than entity-manager that this report was judged
    # against. Carried ON THE REPORT rather than passed to each renderer, so a new
    # output format cannot be added without the provenance coming with it. A reader
    # who cannot tell a manufacturer's declaration from a snapshot of one machine is
    # being handed the second while reading it as the first.
    declaration_sources: list = field(default_factory=list)
    #: When the capture this report was built from was taken, exactly as the
    #: capture states it (`Capture.captured_at`), copied and never parsed here.
    #: The report dropped it until 0.2.4, so a run over several captures could
    #: only be placed in time by their order; `feed(..., timed_by="captured_at")`
    #: reads it.
    captured_at: Any = None

    @property
    def regressions(self) -> list[Finding]:
        return [f for f in self.findings if f.is_regression]

    @property
    def exit_code(self) -> int:
        """`0` clean, `1` something got worse, `2` the capture did not complete.

        `2` whatever else was found, because `2` outranks `1` in the exit
        contract. An incomplete capture withholds every absence finding, so a
        report of one with nothing else wrong scored `0` -- and a gate reading
        this passed a run in which nothing could be judged absent. The report
        holds `walk_complete` itself, so it is the report that says so.
        """
        if not self.walk_complete:
            return _exit_contract.INCOMPLETE
        return _exit_contract.FINDINGS if self.regressions else _exit_contract.CLEAN

    def counts(self) -> dict[str, int]:
        with _vocabulary.using(self.vocabulary):
            return self._counts()

    def _counts(self) -> dict[str, int]:
        reading = sum(1 for m in self.matches if m.live.is_reading)
        return {
            "declared": len(self.matches) + len(self.unmatched_declared),
            "matched": len(self.matches),
            "reading": reading,
            "present_not_reading": len(self.matches) - reading,
            "declared_absent": len(self.unmatched_declared),
            "undeclared_present": len(self.unmatched_live),
            # The kinds a vertical reports separately, under the names IT gives
            # them. Naming them here is what made this module know about BMCs.
            **{key: len(self.not_point_kinds.get(kind, []))
               for kind, key in _vocabulary.member("count_keys").items()},
            "findings": len(self.findings),
            "regressions": len(self.regressions),
        }


def normalise_name(name: str) -> str:
    """The matcher's notion of one name being the same name as another.

    Public because precedence between declaration sources has to use exactly this
    function. Two sources declaring one name with a separator the other spells
    differently are declaring one point, and a merge that kept both would expect it
    twice and report one of them permanently absent -- a false regression created
    by the merge itself.
    """
    return _SEPARATORS.sub("_", name.strip().lower())


def _index_live(points: Sequence[CapturedPoint]) -> tuple[
        dict[str, list[CapturedPoint]], dict[str, list[CapturedPoint]]]:
    """Every point by name and by normalised name, in capture order.

    Takes the POINTS, read once by the caller: a claim below is the point
    itself, and a capture may build its points afresh on every read.

    A LIST PER NAME, NOT THE FIRST POINT. This used `setdefault`, keeping the
    first point at a name and discarding the rest, and that made two false
    reports. A declaration that names one point twice (two parts that can fill
    one position, both declared in one record) against a capture with two
    points under that name paired the first and reported the second
    `declared_absent` -- while it sat in the capture, reading. And when the
    capture had one point, the declaration listed first took it, whatever it
    was. The pairing below takes the first point not yet claimed, so each point
    pairs once and each declaration gets the next one under its name.
    """
    exact: dict[str, list[CapturedPoint]] = {}
    normalised: dict[str, list[CapturedPoint]] = {}
    for point in points:
        exact.setdefault(point.name, []).append(point)
        normalised.setdefault(normalise_name(point.name), []).append(point)
    return exact, normalised


def _first_unclaimed(points: list | None, claimed: set) -> CapturedPoint | None:
    """The first of these points not yet claimed.

    CLAIMED BY ITSELF, NEVER BY ITS ADDRESS. Keyed by address, a second point
    at an address already taken counted as taken though nobody took it, so it
    was in no list and no finding; and every point with no address shared one
    key, so the first one paired blocked every other, across names.

    Cost: a name's list is scanned once per declaration of that name, so
    pairing is quadratic in one name's declarations and linear in names.
    """
    for point in points or ():
        if id(point) not in claimed:
            return point
    return None


def _claim_order(declared: DeclaredPoint) -> int:
    """Which declarations claim a point first: enabled ones that expect a
    reading, then disabled ones that do, then those that expect none.

    A format can declare a thing that reads nothing under the name of a point
    it refers to -- a control entry naming the point it takes as input -- and
    in declaration order that entry came first and took the one live point,
    leaving the point itself reported `declared_absent` while present and
    reading. A declaration the configuration marks disabled still expects a
    reading by its type, and listed first it did the same to the enabled one.
    Both are the declaration's own word, read here, not a guess about the
    machine.
    """
    if not expects_reading(declared):
        return 2
    return 1 if declared.disabled else 0


def _pair(declaration: Iterable[DeclaredPoint], points: Sequence[CapturedPoint]) -> tuple[
        list[Match], list[DeclaredPoint], dict[str, int]]:
    exact, normalised = _index_live(points)
    claimed: set[int] = set()
    matches: list[Match] = []
    unmatched: list[DeclaredPoint] = []

    # Stable, so the declaration's order is otherwise unchanged; and put back
    # in declaration order below, so the report reads as it always did.
    declared = list(declaration)
    order = {id(d): i for i, d in enumerate(declared)}
    declared.sort(key=_claim_order)

    # AN ENTRY THAT EXPECTS NO READING TAKES NO POINT FROM UNDER A READER'S
    # NAME. Handed a second point under a name a reading declaration took a
    # point from, it was judged as reading -- a point that did not read put a
    # regression on an entry whose own declaration says it expects none. The
    # point it would have taken stays as it was: unclaimed, and reported so.
    #
    # BY EACH PASS'S OWN SPELLING. In the exact pass the name is the exact
    # one: an entry whose exact name is a different point that only
    # normalises like a reader's keeps that point, as it always did. In the
    # normalised pass it is the normalised key, taken in either pass.
    readers_took_exact: set[str] = set()
    readers_took_normalised: set[str] = set()

    def took(point: DeclaredPoint) -> None:
        if expects_reading(point):
            readers_took_exact.add(point.name)
            readers_took_normalised.add(normalise_name(point.name))

    # Exact, then normalised, then template -- most confident first, so a
    # template pattern can never steal a point an exact name would have claimed.
    # Each rule above holds within each pass, not across them.
    pending: list[DeclaredPoint] = []
    takers: dict[str, int] = {}
    for point in declared:
        if point.name in readers_took_exact and not expects_reading(point):
            unmatched.append(point)
            continue
        live = _first_unclaimed(exact.get(point.name), claimed)
        if live is not None:
            claimed.add(id(live))
            matches.append(Match(point, live, "exact"))
            takers[point.name] = takers.get(point.name, 0) + 1
            took(point)
        else:
            pending.append(point)
    # A declaration carries no address. Where more than one declaration of a
    # name TOOK a point (so the name holds more than one), which took which
    # is capture order and nothing else, so the match says `order` and the
    # report says so (for an enabled declaration: a disabled one's match is
    # judged only on whether it is live), rather than reading as an exact
    # pairing it is not.
    matches = [Match(m.declared, m.live, "order")
               if takers[m.declared.name] > 1 else m
               for m in matches]

    still_pending: list[DeclaredPoint] = []
    for point in pending:
        key = normalise_name(point.name)
        if key in readers_took_normalised and not expects_reading(point):
            unmatched.append(point)
            continue
        live = _first_unclaimed(normalised.get(key), claimed)
        if live is not None:
            claimed.add(id(live))
            matches.append(Match(point, live, "normalised"))
            took(point)
        else:
            still_pending.append(point)

    for point in still_pending:
        pattern = _vocabulary.member("template_pattern")(point.name)
        hit = None
        if pattern is not None:
            for live in points:
                if id(live) not in claimed and pattern.match(live.name):
                    hit = live
                    break
        if hit is not None:
            claimed.add(id(hit))
            matches.append(Match(point, hit, "template"))
        else:
            unmatched.append(point)

    matches.sort(key=lambda m: order[id(m.declared)])
    unmatched.sort(key=lambda d: order[id(d)])
    # A name holding more points than the declarations claimed: still
    # reported, and which ones were left over is the capture's order.
    duplicated = {}
    for name, named in exact.items():
        left = sum(1 for p in named if id(p) not in claimed)
        if len(named) > 1 and left:
            duplicated[name] = len(named)
    return matches, unmatched, duplicated


def _compare_thresholds(match: Match, findings: list[Finding]) -> None:
    """Does the live point carry the thresholds the declaration asked for?

    Drift here is its own finding: an update that keeps a point and quietly widens
    its limits is invisible to presence checking and to ordinary alerting, because
    nothing ever breaches a threshold that moved.
    """
    declared, live = match.declared, match.live
    for threshold in declared.thresholds:
        if threshold.bound is None or threshold.level is None:
            continue
        slot = (threshold.bound, threshold.level)
        actual = live.thresholds.get(slot)
        if actual is None:
            findings.append(Finding(
                "threshold_missing", declared.display_name,
                f"config declares a {threshold.bound} {threshold.level} threshold "
                f"at {threshold.value:g}; the captured point carries none",
                declared.source, live.path))
        elif not _close(actual, threshold.value):
            findings.append(Finding(
                "threshold_drift", declared.display_name,
                f"{threshold.bound} {threshold.level} declared {threshold.value:g}, "
                f"live {actual:g}",
                declared.source, live.path))


def _close(a: float, b: float, *, rel: float = 1e-6) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(a), abs(b))


def expects_reading(point: DeclaredPoint) -> bool:
    """Whether absence of this declaration should count as a regression.

    **The type filter is a fact about ONE declaration format, not about
    declarations in general.** Some formats declare things that never produce a
    reading -- controls, fittings, identifiers -- in exactly the same shape as the
    points that do, so a type this build cannot place is reported and never
    asserted about. The vertical is what knows which is which.

    A declaration source that only ever records things that were READING carries no
    such population, and applying the filter to one is not caution -- it is a silent
    hole. Every entry would classify `UNRECOGNISED` for want of a type the format
    does not carry, so a point that stopped reporting would be counted, printed, and
    never once fail a gate. That is the exact vacuous pass this tool exists to
    catch.

    So the source says. `expects_reading is None` means decide from `type`, which is
    the case for a format that carries one, and the default.
    """
    if point.expects_reading is not None:
        return point.expects_reading
    return _vocabulary.member("is_expected_live")(point.type)


def _classify_excluded(declared: list) -> dict:
    """Group the declarations that will not be expected live, by why.

    Returned rather than discarded so the report can say how many entries were set
    aside and on what grounds. A filter whose output nobody can inspect is a filter
    nobody can challenge.
    """
    excluded: dict = {}
    for point in declared:
        if expects_reading(point):
            continue
        kind = _vocabulary.member("classify")(point.type)
        excluded.setdefault(kind, []).append(point)
    return excluded


def compare(declaration: DeclarationSource, walk: Capture, *,
            include_disabled_in_config: bool = False,
            vocabulary=None) -> DiffReport:
    """Diff a declaration against a walk.

    `include_disabled_in_config` controls whether points the declaration itself
    marks disabled are expected to be present. They are excluded by default:
    reporting a deliberately disabled point as missing on a healthy capture is
    precisely the every-run-red noise that teaches people to stop reading the
    report. How many carry that marker is a fact about one corpus, and it lives
    with the vertical that measured it.

    `vocabulary` supplies the domain for THIS CALL only. Omit it and the
    registered one is used, exactly as before. Pass one and nothing is
    registered, which is what lets two domains run in one process -- and in
    two threads at once, because the lookup is context-local rather than
    module-level.
    """
    with _vocabulary.using(vocabulary):
        return _compare(declaration, walk,
                        include_disabled_in_config=include_disabled_in_config)


def _wants_declaration(hook: object) -> bool:
    """Whether this `capture_findings` accepts the declaration as well.

    True for a parameter named `declaration`, and for a `**kwargs` that would
    absorb it. Anything the signature cannot be read from -- a builtin, a C
    callable, an object whose `__call__` hides behind a descriptor -- answers
    False, which is the arity every published vertical already has.
    """
    try:
        parameters = inspect.signature(hook).parameters
    except (TypeError, ValueError):
        return False
    return any(p.name == "declaration" or p.kind is inspect.Parameter.VAR_KEYWORD
               for p in parameters.values())


def _capture_findings(walk: Capture, declaration: DeclarationSource) -> Sequence[Finding]:
    """The domain's own findings from its own capture, with the declaration
    offered to a vocabulary written to take it."""
    hook = _vocabulary.member("capture_findings")
    if _wants_declaration(hook):
        return hook(walk, declaration=declaration)
    return hook(walk)


def _compare(declaration: DeclarationSource, walk: Capture, *,
             include_disabled_in_config: bool = False) -> DiffReport:
    report = DiffReport(walk_complete=walk.complete,
                        declaration_sources=list(declaration.sources),
                        vocabulary=_vocabulary._ACTIVE.get(),
                        # The protocol declares it; `getattr` because a capture
                        # built before the report carried it may still lack it,
                        # and a comparison must not fail for want of a time.
                        captured_at=getattr(walk, "captured_at", None))
    findings: list[Finding] = []
    # READ ONCE. A point is claimed by itself below, and `points` promises
    # nothing about handing back the same objects twice -- the kit's own
    # stand-in builds them afresh on every read.
    points = list(walk.points)

    # EVERY declared point is paired, including the ones the declaration marks
    # disabled. Excluding them from pairing was the first cut and it was wrong in
    # a way only a run against real data showed: a declaration that disables
    # several points the capture nonetheless reports produced an
    # `undeclared_present` row for each, on a completely healthy capture. Noise on
    # every run is how a report teaches its reader to stop opening it.
    #
    # So they are matched, and only their EXPECTATIONS differ: a disabled point
    # that is absent is not a finding, and one that is live is a finding of its
    # own -- the declaration and the capture disagree about whether that thing is
    # switched on.
    # `.points` on both, never iteration of the object itself. The protocol is
    # the whole contract a second bridge gets: anything this module needs that
    # the protocol does not declare is a requirement nobody outside can discover.
    all_matches, unmatched_declared, duplicated = _pair(list(declaration.points), points)
    for name, count in sorted(duplicated.items()):
        findings.append(Finding(
            "duplicate_address", name,
            f"the capture holds {count} points at this one address and the "
            f"declaration claims fewer; each declaration takes the next one in "
            f"capture order, so which point is left over is the order the "
            f"capture listed them in"))
    matched = {id(m.live) for m in all_matches}
    report.matches = all_matches
    report.unmatched_live = [s for s in points if id(s) not in matched]

    if not include_disabled_in_config:
        unmatched_declared = [s for s in unmatched_declared if not s.disabled]

    # The same move again, for a bigger population and a worse symptom. A
    # declaration entry is not necessarily a point that reads: a format may declare
    # controls, fittings and identifiers the same way, and none of them can ever
    # appear in a capture of live values. Expecting them made a sixth of one real
    # corpus permanently absent, which is a red gate on a healthy capture -- and on
    # most of them. The corpus and its numbers belong to the vertical that has
    # them; what belongs here is that the source is ASKED rather than assumed.
    #
    # Three-valued, because a closed split would force a Type this build has never
    # seen into whichever bucket the default happens to be. An unrecognised type is
    # counted and REPORTED, never asserted about: claiming a regression for
    # something we cannot classify is the exact false positive being removed here.
    report.not_point_kinds = _classify_excluded(unmatched_declared)
    unmatched_declared = [s for s in unmatched_declared if expects_reading(s)]

    # Anything wrong with the declaration itself travels into the report. A
    # defect in the expectation source is a finding no reading-watcher can see.
    for anomaly in declaration.anomalies:
        findings.append(Finding(
            anomaly.kind, _subject(anomaly) or "(config)", anomaly.detail, anomaly.source))
    # Findings only this domain can produce from its own capture. The diff does
    # not know what they are; it knows they belong beside its own.
    #
    # THE DECLARATION IS OFFERED, because a domain finding can depend on what a
    # point was declared as and this hook used to receive the capture alone. Its
    # only caller has held both all along: one vertical reported a scheduled
    # meeting as an unowned item of work, because the tracker row was all it
    # could see and the declaration knew the row was a ceremony. No other
    # member carries both halves, so there was no way to express the finding.
    #
    # Passed only to a vocabulary that asks for it, by signature. A vertical
    # published before this takes one argument, and the conformance kit has
    # required exactly that arity since it shipped -- so an unconditional second
    # argument would raise `TypeError` for every vocabulary in existence. A
    # `try/except TypeError` would do it too and would also swallow a genuine
    # `TypeError` raised three frames inside the vertical, reporting a domain's
    # own bug as an arity mismatch.
    findings.extend(_capture_findings(walk, declaration))
    for source, reason in declaration.unreadable:
        findings.append(Finding(
            "config_unreadable", "(config)",
            f"{reason} -- every point this file declares is unverifiable, not absent",
            source))

    for match in all_matches:
        live = match.live
        name = match.declared.display_name
        if match.declared.disabled:
            # The config says this hardware is switched off. If the machine is
            # reporting it anyway, the two disagree, and the config is the thing
            # every downstream generator trusts.
            if live.is_reading:
                findings.append(Finding(
                    "disabled_in_config_but_live", name,
                    f"the configuration marks this Status: disabled, and the "
                    f"machine is reporting {_shown(live.reading)}"
                    f"{' ' + live.units if live.units else ''}",
                    match.declared.source, live.path))
            continue
        if not live.is_enabled:
            findings.append(Finding(
                "declared_disabled", name,
                f"declared and present, but the capture reports "
                f"State={live.state!r}. A disabled {_vocabulary.noun()[0]} is "
                f"typically invisible wherever this domain normally shows them",
                match.declared.source, live.path))
        elif live.reading is None:
            findings.append(Finding(
                "declared_unreadable", name,
                "declared and present and enabled, but carries no reading",
                match.declared.source, live.path))
        else:
            _compare_thresholds(match, findings)
        if match.how == "order":
            # An exact name, paired by position: the name has more than one
            # declaration and more than one point, and a declaration carries
            # no address to say which is which.
            findings.append(Finding(
                "matched_inexactly", name,
                f"matched to captured point {live.name!r} at {live.path} by capture "
                f"order: more than one declaration and more than one point carry "
                f"this name, and nothing in the declaration says which is which; "
                f"confirm the pairing before trusting its findings",
                match.declared.source, live.path))
        elif match.how != "exact":
            findings.append(Finding(
                "matched_inexactly", name,
                f"matched to captured point {live.name!r} by {match.how}, not by an "
                f"exact name; confirm the pairing before trusting its findings",
                match.declared.source, live.path))

    if walk.complete:
        report.unmatched_declared = unmatched_declared
        for declared in unmatched_declared:
            findings.append(Finding(
                "declared_absent", declared.display_name,
                f"declared by {declared.type or 'an entry'} in the declaration "
                f"and not present in the capture at all",
                declared.source))
        for live in report.unmatched_live:
            findings.append(Finding(
                "undeclared_present", live.name,
                f"present in the capture at {live.path} and declared nowhere "
                f"in the declaration",
                None, live.path))
    else:
        # Withheld on purpose. See the module docstring.
        report.absence_withheld = True
        report.unmatched_declared = []
        errors = list(walk.errors)
        if errors:
            why = (f"{len(errors)} fetch(es) failed, so absence cannot be "
                   f"distinguished from an unread subtree. Absence findings are "
                   f"withheld: first error was {errors[0][0]} ({errors[0][1]})")
        else:
            # THE PROTOCOL CALLS THIS HONEST: a capture may decline to record
            # per-pass errors, and `complete` is where its claim lives. Quoting
            # a first error it never recorded raised IndexError -- a traceback
            # that exits 1, which this family reads as FINDINGS -- and the
            # conformance kit's own stand-in produces exactly this capture when
            # it holds no sample.
            why = ("the capture marks itself incomplete and records no failed "
                   "fetch, so absence cannot be distinguished from an unread "
                   "subtree. Absence findings are withheld")
        findings.append(Finding("walk_incomplete", "(walk)", why))

    report.findings = findings
    return report


def _subject(record: object) -> str | None:
    """The point a vertical's own record names.

    A declaration's anomalies are the vertical's own objects, read by
    attribute, and the attribute is `point`.
    """
    return getattr(record, "point", None)
