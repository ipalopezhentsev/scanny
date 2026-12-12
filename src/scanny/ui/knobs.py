"""Squaring the platform by hand, one knob at a time, from the mirror's reflection.

The platform stands on three posts, each raised or lowered by a knob. Turning
one tilts the platform about the line through the other two, so the lens's
reflection in a mirror lying on it slides by an amount and in a direction
that are that knob's own: in proportion to how far it is turned, and the same
every time -- as long as the platform is not turned round under the camera.
One such direction per knob is everything needed to say which knob to turn,
which way and how far, to bring the reflection to the frame's centre. So the
guide does two things:

* **It finds the knobs.** Each is turned by a known amount in turn, and where
  that took the reflection is measured. That is kept, and done again only
  when a knob turned as asked sends the reflection somewhere else than it
  should -- which is what a platform turned round under the camera does.
* **It guides.** It says which knob to turn and how far, waits for the hand
  to leave the platform and the reflection to hold still, measures where it
  went, and says the next -- learning from every turn how far each knob
  really moves it.

One turn at a time, and measured only once the platform is left alone,
because a hand on a knob presses on the platform: on a real one that moved
the reflection two to four times as far as a whole turn of the knob did, and
a hand over the mirror hides the reflection or makes rings of its own. So a
look only counts once the reflection has held still for a while, and looks
whose rings are much fainter than usual are not taken at all.

Three posts tilt a platform two ways, and three knobs are one more than
that needs: raising all three together moves nothing. So any two knobs whose
directions are not too alike can take the reflection anywhere, and the guide
picks the two that need the least turning between them -- and says the one
that moves it more first. The turns of the three, each measured on its own,
should add up to nothing; how far they do not is a check on the finding.

That one to spare is also what gets round a knob at the end of its thread.
Turning a knob clockwise tilts the platform just as turning the other two
anticlockwise by as much does -- the difference is only the whole platform
being higher or lower. So a knob that will go no further one way is left be
that way from then on, and the other two make up for it: the guide is told,
keeps count of how far each knob has gone since, and asks for turns that
stay inside what it knows of each knob's travel.

Nothing here talks to a camera or a screen: the guide is told what each look
at the reflection saw, and says what to do in words, so it can be walked
against a made-up platform in the tests -- and driven by motors one day
instead of a hand.

Positions are offsets of the reflection's centre from the frame's, across
and down the sensor, in shares of the frame's height, as
:attr:`scanny.ui.alignment.Sighting.offset` gives them. Turns are signed,
clockwise as seen from above being positive.
"""

from __future__ import annotations

import itertools
import math
from collections import deque
from dataclasses import dataclass, replace

import numpy as np

__all__ = [
    "KNOBS",
    "Knobs",
    "KnobGuide",
    "Step",
    "Still",
    "Travel",
    "Watch",
    "describe_turns",
    "quantise",
]

#: How many knobs the platform has.
KNOBS = 3

# -- telling a platform left alone from one being handled ---------------------

#: How long the reflection has to hold still before where it is counts, in
#: seconds. A platform let go of settles in well under a second; this is for
#: enough looks to tell a slow turn of a knob from none, and to average the
#: noise down.
_SETTLE = 3.0
#: The fewest looks that make a still stretch. Looks come five times a
#: second with each frame on its own, and as seldom as one every second and
#: a half with 64 frames integrated into each picture: then a stretch goes
#: back as far as it has to for this many, up to this many times _SETTLE.
_STILL_LOOKS = 6
_LONGEST = 3.0
#: How far the reflection may drift across a still stretch, along either
#: axis, and how far any one look of it may be from the rest, at the least,
#: whatever the noise.
_DRIFT_FLOOR = 0.001
_SPREAD_FLOOR = 0.006
#: How many standard errors of a stretch's drift make it a move.
_DRIFT_ERRORS = 2.5
#: What one look's noise is taken to be, across and down, before there are
#: enough looks to say, as a share of the frame's height: a D750 looking at
#: a tilted mirror put it at 0.25% across and 0.1% down.
_NOISE = (0.0025, 0.001)
_NOISE_RANGE = (0.0003, 0.006)
#: The fewest pairs of looks the noise is worked out from, and the longest
#: time between the two of a pair.
_NOISE_PAIRS = 10
_PAIRED_WITHIN = 2.5
#: How far the rings' score may wander across a still stretch, as a share of
#: its middle: a hand near the mirror makes it jump by a fifth either way.
_STEADY_SCORE = 0.1
#: A look whose rings score less than this share of the usual is not taken:
#: a hand over the mirror makes rings of its own, faint and anywhere.
_FAINT = 0.5
#: How long without a look worth taking before the reflection counts as lost.
_LOST_AFTER = 4.0
#: How long looks are kept for.
_KEPT = 30.0


@dataclass(frozen=True)
class Still:
    """Where the reflection held still, and on how much evidence."""

    #: Its median offset from the frame's centre, across and down.
    x: float
    y: float
    #: How many looks the stretch had in it, and when its first one was.
    looks: int
    since: float

    @property
    def at(self) -> "tuple[float, float]":
        return (self.x, self.y)


class Watch:
    """Looks at the reflection, and whether it is holding still.

    A stretch is still when it is long enough, every look in it was taken,
    the rings' score is steady across it, no look is far from the rest, and
    the line through its looks against time is level along both axes -- to
    within what that many looks of this noise can say. A knob turned slowly
    moves the reflection steadily, and that is a slope; a hand on the
    platform makes it and the score jump about, and that is a spread.

    The noise is each axis's own, worked out from the differences between
    one look and the next: a slow move hardly shows in those, so a platform
    being handled does not make the noise look bigger and the test easier
    -- which is what working it out from the spread of a stretch did.
    """

    def __init__(self, settle: float = _SETTLE) -> None:
        self.settle = settle
        self._looks: "deque[tuple[float, bool, float, float, float]]" = deque()
        #: How strong the rings usually are, once something has been still.
        self.typical: "float | None" = None
        #: When the last look worth taking was, and the last one that was not.
        self.last_seen: "float | None" = None
        self.last_refused: "float | None" = None
        #: Why the last stretch asked about was not still, or "".
        self.why_not = ""

    def add(self, t: float, found: bool, x: float, y: float, score: float) -> bool:
        """One look at time *t*; whether it was worth taking."""
        taken = (
            bool(found)
            and score > 0.0
            and math.isfinite(x)
            and math.isfinite(y)
            and (self.typical is None or score >= _FAINT * self.typical)
        )
        self._looks.append((t, taken, float(x), float(y), float(score)))
        while self._looks and self._looks[0][0] < t - _KEPT:
            self._looks.popleft()
        if taken:
            self.last_seen = t
        else:
            self.last_refused = t
        return taken

    def recent(self, count: int) -> "tuple[float, float] | None":
        """The median of the last *count* looks taken, or None."""
        taken = [look for look in self._looks if look[1]][-count:]
        if len(taken) < count:
            return None
        return (
            float(np.median([look[2] for look in taken])),
            float(np.median([look[3] for look in taken])),
        )

    @property
    def noise_xy(self) -> "tuple[float, float]":
        """One look's noise across and down, from the looks kept: the median
        difference between one taken look and the next taken straight after
        it, which is 0.95 of the noise when there is nothing but noise."""
        pairs = [
            (later[2] - earlier[2], later[3] - earlier[3])
            for earlier, later in zip(self._looks, list(self._looks)[1:])
            if earlier[1] and later[1] and later[0] - earlier[0] < _PAIRED_WITHIN
        ]
        if len(pairs) < _NOISE_PAIRS:
            return _NOISE
        low, high = _NOISE_RANGE
        differences = np.abs(np.array(pairs))
        return tuple(  # type: ignore[return-value]
            min(max(float(np.median(differences[:, axis])) / 0.954, low), high)
            for axis in (0, 1)
        )

    @property
    def rate(self) -> float:
        """How many looks a second there have been lately."""
        if len(self._looks) < 2:
            return 0.0
        span = self._looks[-1][0] - self._looks[0][0]
        return (len(self._looks) - 1) / span if span > 0 else 0.0

    @property
    def noise(self) -> float:
        """One look's noise along its worse axis."""
        return max(self.noise_xy)

    def precision(self, looks: int) -> float:
        """How far the median of *looks* looks is likely out: its standard
        error, a median's being a quarter more than a mean's."""
        return 1.25 * self.noise / math.sqrt(max(1, looks))

    def still(self, now: float) -> "Still | None":
        """Where the reflection is, if it has held still up to *now*."""
        still, self.why_not = self._judge(now)
        return still

    def _judge(self, now: float) -> "tuple[Still | None, str]":
        """Still or not, and if not, why not -- in a few words, for whoever
        is waiting for it to be."""
        window = [look for look in self._looks if look[0] > now - self.settle]
        if len(window) < _STILL_LOOKS:
            # Looks come seldom -- many frames integrated into each picture
            # -- so the stretch reaches back far enough to hold enough.
            window = list(self._looks)[-_STILL_LOOKS:]
            if len(window) < _STILL_LOOKS or window[0][0] < now - _LONGEST * self.settle:
                return None, "too few looks yet"
        if any(not look[1] for look in window):
            return None, "a look without the rings in it, or with faint ones"
        if window[0][0] > now - 0.8 * self.settle:
            return None, "not long enough yet"
        times = np.array([look[0] for look in window])
        scores = np.array([look[4] for look in window])
        middle = float(np.median(scores))
        if middle <= 0 or float(np.max(np.abs(scores - middle))) > _STEADY_SCORE * middle:
            return None, "the rings' score is jumping: a hand near the mirror?"
        times = times - times.mean()
        span = float(times[-1] - times[0])
        spread = float(np.sum(times * times))
        if span <= 0 or spread <= 0:
            return None, "too few looks yet"
        noise = self.noise_xy
        centre = []
        for axis, sigma, name in zip((2, 3), noise, ("across", "down")):
            values = np.array([look[axis] for look in window])
            # The slope of the best line through them, as how far it goes
            # across the stretch; its standard error is sigma sqrt(12 / n).
            drift = abs(float(np.sum(times * (values - values.mean())) / spread)) * span
            allowed = max(_DRIFT_FLOOR, _DRIFT_ERRORS * sigma * math.sqrt(12 / len(window)))
            if drift > allowed:
                return None, (
                    f"drifting {100 * drift:.2f}% {name} over {span:.0f} s "
                    f"({100 * allowed:.2f}% allowed)"
                )
            median = float(np.median(values))
            jump = float(np.max(np.abs(values - median)))
            if jump > max(_SPREAD_FLOOR, 5 * sigma):
                return None, f"a look {100 * jump:.2f}% {name} from the rest"
            centre.append(median)
        self.typical = middle
        return Still(centre[0], centre[1], len(window), window[0][0]), ""


# -- what the knobs do -----------------------------------------------------

#: The most one step asks for, in turns: a knob far out is brought in over a
#: few steps, so that a knob found a little wrong is not trusted too far.
_MOST_TURNS = 4.0
#: Two knobs whose directions are closer than this, either way round, are
#: not used together: one would have to undo most of what the other did.
_ALIKE = math.radians(15)
#: A knob that moves the reflection less than this a turn is no use.
_FEEBLE = 1e-4


def quantise(turns: float) -> float:
    """*turns* as a hand can turn a knob: to an eighth of a turn, or a
    sixteenth below that, or none."""
    amount = abs(float(turns))
    if amount >= 3 / 32:
        amount = round(amount * 8) / 8
    else:
        amount = round(amount * 16) / 16
    return math.copysign(amount, turns) if amount else 0.0


#: How far short of where a knob was found to stop it is asked to go, in
#: turns: what it was turned since it stopped is counted as asked, not as
#: made, and a knob jammed at the end of its thread once need not be again.
_SHY = 0.125


@dataclass(frozen=True)
class Travel:
    """How much further each knob goes, either way, as far as is known.

    ``room[k]`` is (clockwise, anticlockwise), in turns: endless until the
    knob was found to go no further that way, and from then on what it has
    been turned back since. Where the knobs stand and not what they do, so
    kept apart from :class:`Knobs` -- and not between runs of the program:
    a knob turned while it was shut would make it wrong, and a knob thought
    to stop where it does not would never be turned that way again.
    """

    room: "tuple[tuple[float, float], ...]" = ((math.inf, math.inf),) * KNOBS

    @property
    def limited(self) -> bool:
        """Whether any knob has been found to stop either way."""
        return any(math.isfinite(way) for pair in self.room for way in pair)

    def allowed(self, knob: int) -> "tuple[float, float]":
        """How far *knob* may be asked to go, clockwise and anticlockwise."""
        return tuple(max(0.0, way - _SHY) for way in self.room[knob])  # type: ignore[return-value]

    def ends(self) -> "list[tuple[int, float]]":
        """The knobs that are as far as they go, and which way: +1 for
        clockwise, -1 for anticlockwise."""
        return [
            (knob, way)
            for knob in range(KNOBS)
            for way, allowed in zip((1.0, -1.0), self.allowed(knob))
            if allowed <= 0.0
        ]

    def turned(self, knob: int, turns: float) -> "Travel":
        """*knob* turned by *turns*, clockwise positive."""
        clockwise, anticlockwise = self.room[knob]
        return self._with(knob, (max(0.0, clockwise - turns), max(0.0, anticlockwise + turns)))

    def stopped(self, knob: int, way: float, turns: float = 0.0) -> "Travel":
        """*knob* went no further *way* (+1 clockwise, -1 anticlockwise),
        after *turns* of the turn it was given."""
        clockwise, anticlockwise = self.turned(knob, turns).room[knob]
        return self._with(knob, (0.0, anticlockwise) if way > 0 else (clockwise, 0.0))

    def _with(self, knob: int, room: "tuple[float, float]") -> "Travel":
        rooms = list(self.room)
        rooms[knob] = room
        return Travel(tuple(rooms))


def _bounds(travel: "Travel | None") -> "tuple[np.ndarray, np.ndarray]":
    """The least and most each knob may be turned, as signed turns."""
    rooms = [travel.allowed(k) if travel else (math.inf, math.inf) for k in range(KNOBS)]
    return (
        np.array([-anticlockwise for _, anticlockwise in rooms]),
        np.array([clockwise for clockwise, _ in rooms]),
    )


def _nearest_turns(
    moves: np.ndarray, goal: np.ndarray, lower: np.ndarray, upper: np.ndarray
) -> "np.ndarray | None":
    """Turns of the three, each between its *lower* and *upper*, that move
    the reflection by as near *goal* as can be: exactly *goal* when the
    travel allows it.

    Least squares with each turn kept inside its bounds. At the best, each
    turn is at one of its bounds or free; so every way of choosing which is
    which -- 27 at most -- is tried: the free ones solved for with the rest
    held at their bounds, and kept if they come out inside theirs.
    """
    best: "tuple[float, np.ndarray] | None" = None
    for states in itertools.product((0, -1, 1), repeat=KNOBS):
        turns = np.zeros(KNOBS)
        free = []
        for knob, state in enumerate(states):
            bound = lower[knob] if state < 0 else upper[knob] if state > 0 else None
            if bound is None:
                free.append(knob)
            elif math.isfinite(bound):
                turns[knob] = bound
            else:
                break
        else:
            if free:
                rest = goal - moves @ turns
                solved = np.linalg.lstsq(moves[:, free], rest, rcond=None)[0]
                if np.any(solved < lower[free] - 1e-9) or np.any(solved > upper[free] + 1e-9):
                    continue
                turns[free] = np.clip(solved, lower[free], upper[free])
            residual = float(np.linalg.norm(moves @ turns - goal))
            if best is None or residual < best[0] - 1e-12:
                best = (residual, turns)
    return None if best is None else best[1]


@dataclass(frozen=True)
class Knobs:
    """What each knob does: where one turn clockwise moves the reflection.

    ``vectors[k]`` is that move, across and down the sensor in shares of the
    frame's height, or None for a knob not found yet. Knobs are numbered from
    nought here and from one wherever they are named to someone.
    """

    vectors: "tuple[tuple[float, float] | None, ...]" = (None,) * KNOBS
    #: How far to turn a knob to find what it does: enough to move the
    #: reflection well clear of the noise, and no more.
    identify_turns: float = 1.0

    @property
    def complete(self) -> bool:
        return all(vector is not None for vector in self.vectors)

    @property
    def found(self) -> int:
        return sum(vector is not None for vector in self.vectors)

    def next_unknown(self) -> "int | None":
        for knob, vector in enumerate(self.vectors):
            if vector is None:
                return knob
        return None

    def with_vector(self, knob: int, vector: "tuple[float, float]") -> "Knobs":
        vectors = list(self.vectors)
        vectors[knob] = (float(vector[0]), float(vector[1]))
        return replace(self, vectors=tuple(vectors))

    def forgotten(self) -> "Knobs":
        """None of them known, but the amount that finds them kept."""
        return Knobs(identify_turns=self.identify_turns)

    def closure(self) -> "float | None":
        """How far the three knobs' moves are from adding up to nothing, as a
        share of an average one. Raising all three posts together moves the
        platform up and tilts it not at all, so for knobs of one thread
        turned as asked this is small; a large one says a knob was turned
        more or less than asked, or the wrong way, while it was found."""
        if not self.complete:
            return None
        vectors = np.array(self.vectors, dtype=float)
        mean = float(np.mean(np.hypot(vectors[:, 0], vectors[:, 1])))
        if mean <= 0.0:
            return None
        return float(np.hypot(*vectors.sum(axis=0))) / mean

    def levelled(self) -> "Knobs":
        """The knobs made to add up to nothing, as three posts of one thread
        under one platform do -- each moved by a share of what they are out
        by, in proportion to its size squared: a turn miscounted, or taken
        up by play in the thread, is out by a share of what that knob does.

        Planned with, not just checked: knobs that do not add up have the
        platform raised or lowered by some other mix of the three than one
        turn of each, and that mix tilts a real platform -- so a knob at the
        end of its thread made up for with it, and the judging of whether
        the knobs' travel reaches square, both go wrong. On a real platform
        whose knobs were found 45% out, the mix was one turn of the first,
        1.3 of the second and two of the third.
        """
        if not self.complete:
            return self
        vectors = np.array(self.vectors, dtype=float)
        sizes = np.sum(vectors * vectors, axis=1)
        if float(sizes.sum()) <= 0.0:
            return self
        out = vectors.sum(axis=0)
        vectors = vectors - np.outer(sizes / sizes.sum(), out)
        return replace(self, vectors=tuple((float(x), float(y)) for x, y in vectors))

    def predict(self, knob: int, turns: float) -> "tuple[float, float]":
        vector = self.levelled().vectors[knob]
        assert vector is not None
        return (vector[0] * turns, vector[1] * turns)

    def learned(self, knob: int, seen: "tuple[float, float]", weight: float) -> "Knobs":
        """*knob* taken *weight* of the way toward doing *seen* a turn, the
        three kept adding up to nothing: the knobs are levelled, the change
        made to the one, and levelled again -- so the others take a little
        of it, as much as they would have been out by."""
        knobs = self.levelled()
        known = knobs.vectors[knob]
        assert known is not None
        changed = knobs.with_vector(
            knob,
            (known[0] + weight * (seen[0] - known[0]), known[1] + weight * (seen[1] - known[1])),
        )
        return changed.levelled()

    def reachable(
        self, offset: "tuple[float, float]", travel: "Travel | None" = None
    ) -> "tuple[float, float]":
        """Where the reflection can be brought nearest the frame's centre
        from *offset*, with every knob inside its travel: the centre itself
        unless the travel runs out first."""
        if not self.complete:
            return tuple(offset)  # type: ignore[return-value]
        moves = np.array(self.levelled().vectors, dtype=float).T
        lower, upper = _bounds(travel)
        turns = _nearest_turns(moves, -np.asarray(offset, dtype=float), lower, upper)
        if turns is None:
            return tuple(offset)  # type: ignore[return-value]
        x, y = np.asarray(offset, dtype=float) + moves @ turns
        return (float(x), float(y))

    def shortfall(self, offset: "tuple[float, float]", travel: "Travel | None" = None) -> float:
        """How many turns in all square from *offset* is past the knobs'
        travel: nought if it is inside it. Of every way there -- any one,
        and equal turns of all three more -- the one going least past the
        knobs' ends; a post packed up by as much as that many turns of its
        thread lifts it brings square inside the travel."""
        if not self.complete:
            return 0.0
        moves = np.array(self.levelled().vectors, dtype=float).T
        way = np.cross(moves[0], moves[1])
        if float(np.linalg.norm(way)) <= 1e-12:
            return 0.0
        way = way / way[np.argmax(np.abs(way))]
        lower, upper = _bounds(travel)
        middle = np.linalg.pinv(moves) @ -np.asarray(offset, dtype=float)

        def past(share: float) -> float:
            turns = middle + share * way
            return float(np.sum(np.maximum(0.0, lower - turns) + np.maximum(0.0, turns - upper)))

        # Least where some knob is just at one of its ends.
        places = [0.0] + [
            (end - middle[k]) / way[k]
            for k in range(KNOBS)
            for end in (lower[k], upper[k])
            if math.isfinite(end) and abs(way[k]) > 1e-9
        ]
        return min(past(place) for place in places)

    def plan(
        self, offset: "tuple[float, float]", travel: "Travel | None" = None
    ) -> "tuple[int, float] | None":
        """Which knob to turn next, and by how many turns, to take the
        reflection from *offset* to the frame's centre -- or as near it as
        *travel* lets the knobs go; None if no turn a hand can make would
        bring it nearer.

        Of :meth:`turns_for`'s turns of the three, the knob that moves the
        reflection furthest goes first. The next step is worked out afresh
        from wherever this one leaves it, so this says only the first.
        """
        turns = self.turns_for(offset, travel)
        if turns is None:
            return None
        lengths = [math.hypot(*v) for v in self.levelled().vectors]  # type: ignore[misc]
        knob = max(range(KNOBS), key=lambda k: abs(turns[k]) * lengths[k])
        amount = quantise(max(-_MOST_TURNS, min(_MOST_TURNS, turns[knob])))
        if amount == 0.0:
            return None
        return knob, amount

    def turns_for(
        self, offset: "tuple[float, float]", travel: "Travel | None" = None
    ) -> "tuple[float, ...] | None":
        """How far to turn each of the three to take the reflection from
        *offset* to the frame's centre, with the least turning in all and
        none past what *travel* lets each go; None if the knobs are not all
        known.

        The knobs are :meth:`levelled` first. Then two knobs can take it
        anywhere, and every way of taking it there lies on one line: any one
        of them, and all three turned by as much more -- the platform higher
        or lower, tilted the same. The least turning along it leaves one knob
        be, so with nothing in the way it is the pair needing least between
        them, of the pairs whose directions are not too alike. A knob that
        goes no further one way cuts the line short, and the least turning
        may then need all three -- the platform raised or lowered at the
        other two. If no point of it is inside every knob's travel, it is to
        wherever nearest the centre the travel does reach, by whatever way
        that takes: not merely as far toward the centre as a straight line
        goes, which can stop well short of it.
        """
        if not self.complete:
            return None
        knobs = self.levelled()
        lower, upper = _bounds(travel)
        moves = np.array(knobs.vectors, dtype=float).T  # across and down, by knob
        lengths = np.hypot(moves[0], moves[1])
        if float(lengths.max()) < _FEEBLE:
            return None
        way = np.cross(moves[0], moves[1])
        if float(np.linalg.norm(way)) <= 1e-3 * float(
            np.linalg.norm(moves[0]) * np.linalg.norm(moves[1])
        ):
            return knobs._nearest_one(offset, lower, upper)
        way = way / np.linalg.norm(way)
        # Where to take it: the centre, or as near it as the travel goes.
        nearest = _nearest_turns(moves, -np.asarray(offset, dtype=float), lower, upper)
        if nearest is None:
            return None
        goal = moves @ nearest
        # Taking it there with no more turning than need be, though perhaps
        # with all three: everything else on the line is this and some of
        # *way*, as much as keeps every knob inside its travel.
        middle = np.linalg.pinv(moves) @ goal
        least, most = -math.inf, math.inf
        for knob in range(KNOBS):
            if abs(way[knob]) < 1e-9:
                continue
            ends = sorted(((lower[knob] - middle[knob]) / way[knob], (upper[knob] - middle[knob]) / way[knob]))
            least, most = max(least, ends[0]), min(most, ends[1])
        if least > most + 1e-9:
            return tuple(float(t) for t in nearest)
        if least > most:
            least = most = (least + most) / 2
        # Turning in all is least where a knob is left be, or at an end of
        # the stretch the travel leaves.
        # (Knob 3 left be first, so that of two pairs needing as much, the
        # first two knobs are the ones asked for.)
        places = [-middle[k] / way[k] for k in (2, 1, 0) if abs(way[k]) >= 1e-9]
        places = [p for p in places if least - 1e-9 <= p <= most + 1e-9]
        places += [p for p in (least, most) if math.isfinite(p)]
        best: "tuple[float, np.ndarray] | None" = None
        for place in places:
            turns = middle + min(max(place, least), most) * way
            if knobs._alike_pair(turns, lengths):
                continue
            cost = float(np.abs(turns).sum())
            if best is None or cost < best[0] - 1e-12:
                best = (cost, turns)
        if best is None:
            # No two knobs are different enough: one on its own.
            return knobs._nearest_one(offset, lower, upper)
        return tuple(float(t) for t in best[1])

    def _alike_pair(self, turns: np.ndarray, lengths: np.ndarray) -> bool:
        """Whether *turns* turns just two knobs, and ones too alike to use
        together -- or a knob that does nothing."""
        used = [k for k in range(KNOBS) if abs(turns[k]) > 1e-9]
        if any(lengths[k] < _FEEBLE for k in used):
            return True
        if len(used) != 2:
            return False
        one, other = (self.vectors[k] for k in used)
        sine = abs(one[0] * other[1] - one[1] * other[0]) / (lengths[used[0]] * lengths[used[1]])  # type: ignore[index]
        return sine < math.sin(_ALIKE)

    def _nearest_one(
        self, offset: "tuple[float, float]", lower: np.ndarray, upper: np.ndarray
    ) -> "tuple[float, ...] | None":
        """No two knobs are different enough: the one whose direction lies
        nearest the way to go, as far as it helps and its travel lets it."""
        error = np.asarray(offset, dtype=float)
        best: "tuple[float, int, float] | None" = None
        for knob, vector in enumerate(self.vectors):
            length = math.hypot(*vector)  # type: ignore[misc]
            if length < _FEEBLE:
                continue
            turns = -float(error @ np.asarray(vector)) / length**2
            turns = min(max(turns, lower[knob]), upper[knob])
            if best is None or abs(turns) * length > best[0]:
                best = (abs(turns) * length, knob, turns)
        if best is None:
            return None
        turns = [0.0] * KNOBS
        turns[best[1]] = best[2]
        return tuple(turns)

    # -- kept between runs ----------------------------------------------

    def to_dict(self) -> dict:
        return {
            "vectors": [list(v) if v is not None else None for v in self.vectors],
            "identify_turns": self.identify_turns,
        }

    @classmethod
    def from_dict(cls, data: object) -> "Knobs":
        """The knobs as :meth:`to_dict` kept them; anything unreadable is
        not known."""
        if not isinstance(data, dict):
            return cls()
        vectors: "list[tuple[float, float] | None]" = []
        raw = data.get("vectors")
        for knob in range(KNOBS):
            try:
                x, y = raw[knob]  # type: ignore[index]
                vector = (float(x), float(y))
                vectors.append(vector if all(map(math.isfinite, vector)) else None)
            except (TypeError, ValueError, IndexError, KeyError):
                vectors.append(None)
        try:
            turns = float(data.get("identify_turns", 1.0))
        except (TypeError, ValueError):
            turns = 1.0
        if not (0.0 < turns <= _MOST_TURNS):
            turns = 1.0
        return cls(tuple(vectors), turns)


# -- saying a turn -----------------------------------------------------------

_EIGHTHS = {1: "⅛", 2: "¼", 3: "⅜", 4: "½", 5: "⅝", 6: "¾", 7: "⅞"}


def describe_turns(turns: float) -> str:
    """A turn as it is shown: "1¼ turns clockwise", "⅜ turn anticlockwise
    (135°)". Clockwise is positive."""
    way = "clockwise" if turns >= 0 else "anticlockwise"
    amount = abs(turns)
    if round(amount * 16) == 1:
        return f"1/16 turn {way} (about 20°)"
    eighths = round(amount * 8)
    whole, part = divmod(eighths, 8)
    if whole == 0:
        return f"{_EIGHTHS.get(part, '0')} turn {way} ({round(amount * 360)}°)"
    if part == 0:
        return f"{whole} turn{'s' if whole > 1 else ''} {way}"
    return f"{whole}{_EIGHTHS[part]} turns {way}"


def _percent(share: float) -> str:
    return f"{100 * share:.2f}%" if abs(share) < 0.01 else f"{100 * share:.1f}%"


def _where(at: "tuple[float, float]") -> str:
    """A place, for the log: "+3.20% across, -1.05% down"."""
    return f"{100 * at[0]:+.2f}% across, {100 * at[1]:+.2f}% down"


def _vectors(knobs: "Knobs") -> str:
    """What each knob does, for the log."""
    return "; ".join(
        f"{k + 1} ({100 * v[0]:+.2f}%, {100 * v[1]:+.2f}%)" if v else f"{k + 1} not found"
        for k, v in enumerate(knobs.vectors)
    )


def _angle(one: "tuple[float, float]", other: "tuple[float, float]") -> float:
    """The angle between two moves, in degrees, nought to 180."""
    a = math.atan2(one[1], one[0]) - math.atan2(other[1], other[0])
    return abs(math.degrees(math.atan2(math.sin(a), math.cos(a))))


# -- the guide ------------------------------------------------------------------

#: The least move that says anything, as a share of the frame's height:
#: what finding a knob has to see, and what a wrong way has to be before it
#: is believed. Several times what a still reflection is put to.
_SIGNAL = 0.004
#: The median of this many looks this far from where a step started, at
#: the least, says the platform has been touched; and so does a look whose
#: rings score this much more or less than usual -- a hand near the mirror
#: moved a real one's score by a fifth.
_TOUCHED = 0.004
_TOUCHED_LOOKS = 5
_TOUCHED_SCORE = 0.15
#: A knob that sends the reflection further than this from where it should
#: have, in degrees, has not done what it did before.
_WRONG_WAY = 50.0
#: What finding a knob aims to move the reflection by: plenty to measure,
#: little enough to stay in sight.
_IDENTIFY_AIM = 0.02
#: How much of what one turn showed is taken into what a knob does, at most.
_LEARN = 0.5
#: How far from adding up the three knobs found may be, as a share of what
#: one does, before it is said: a real platform's came to 5% found with care
#: and to 35-70% found with turns miscounted.
_ADDS_UP = 0.5
#: How long the reflection has to have held still, all told, before a turn
#: counts as done: a whole turn takes a hand two or three grips, and the
#: platform holds still between them -- for two or three seconds, on a real
#: one. A turn of a known knob that has gone nearly all the way it should is
#: done as soon as it is still; one being found has nothing to go by.
_PATIENCE = 7.0
#: How long a turn that has gone nearly all the way it should has to have
#: held still: longer than a hand's pause between two grips, so that a turn
#: overshooting a little in two grips of three is not taken for done.
_SURE = 4.5
#: How much of the way it should go makes a turn of a known knob look done:
#: more than two grips of three, less than a turn a little short.
_MOST_OF_THE_WAY = 0.85
#: How many places it held still are kept to show where it has been.
_TRAIL = 30
#: Square, once it was, until the reflection is this much further out than
#: the tolerance: it does not flicker between steps at the edge of it.
_HYSTERESIS = 1.25


@dataclass(frozen=True)
class Step:
    """One thing to do: turn *knob* by *turns*, clockwise positive."""

    knob: int
    turns: float
    #: "identify", to find what the knob does, or "correct".
    purpose: str
    #: Where the turn should move the reflection by, once the knob is known.
    expected: "tuple[float, float] | None" = None

    @property
    def shown(self) -> str:
        return f"Knob {self.knob + 1}: {describe_turns(self.turns)}"


class KnobGuide:
    """Says which knob to turn and how far, and checks what each turn did.

    Fed every look at the reflection by :meth:`see`. Says what to do in
    :attr:`step`, :attr:`headline` and :attr:`detail`, and anything worth
    writing down as it happens in :attr:`news` -- (kind, text) pairs, the
    kind one of "step", "found", "square", "warning" or "note", for whoever
    shows it to take and clear.
    """

    def __init__(
        self,
        knobs: "Knobs | None" = None,
        tolerance: float = 0.005,
        travel: "Travel | None" = None,
    ) -> None:
        self.knobs = knobs if knobs is not None else Knobs()
        self.tolerance = float(tolerance)
        #: How far each knob goes yet, as far as is known.
        self.travel = travel if travel is not None else Travel()
        self.watch = Watch()
        #: The turn asked for now, or None while there is nothing to do yet.
        self.step: "Step | None" = None
        #: "waiting", "identifying", "guiding", "square", or "stuck" when the
        #: knobs' travel will not take it any nearer.
        self.phase = "waiting"
        #: Where the reflection last held still, and where it held still
        #: before each turn, oldest first.
        self.position: "tuple[float, float] | None" = None
        self.trail: "list[tuple[float, float]]" = []
        self.headline = "Hold still..."
        self.detail = (
            "Hands off the platform: where the reflection is gets measured "
            "once it holds still."
        )
        #: Something that happened which the next steps do not undo, said
        #: until the next step is done: a knob that went the wrong way.
        self.notice = ""
        self.news: "list[tuple[str, str]]" = []
        #: How many turns have been measured.
        self.turns_measured = 0
        # The knobs as they were before a wrong way had them found again,
        # for when it was the hand that went wrong and not the platform.
        self._before: "Knobs | None" = None
        # The step under way: where it started, when the platform was first
        # seen touched, and whether it was said to be done -- or said that
        # the knob would go no further.
        self._start: "Still | None" = None
        self._touched_at: "float | None" = None
        self._done_said = False
        self._stopped_said = False
        # A step given up because the reflection went out of sight during
        # it: what it did is not known, but what it was says what next.
        self._interrupted: "Step | None" = None
        # When the reflection began holding still since the platform was
        # touched, while it still is.
        self._still_from: "float | None" = None
        # Finding one knob, in as many turns as it takes: where its first
        # turn started and how far it has been turned since.
        self._origin: "Still | None" = None
        self._turned = 0.0
        # A knob whose turn last went along the line of another one, and
        # which: twice running, and it is the other that was found wrong.
        self._alike: "tuple[int, int] | None" = None
        self._lost = False
        self._now = 0.0

    # -- told -----------------------------------------------------------

    @property
    def can_carry_on(self) -> bool:
        """Whether there are knobs to go back to after a wrong way."""
        return self._before is not None

    @property
    def measuring(self) -> bool:
        """Whether the platform has been touched and a turn is awaited."""
        return self.step is not None and self._touched_at is not None

    @property
    def held(self) -> float:
        """How long the reflection has held still since the platform was
        touched, in seconds: nought while it is moving."""
        if self._still_from is None:
            return 0.0
        return self._now - self._still_from

    def see(self, t: float, found: bool, x: float, y: float, score: float) -> None:
        """One look at the reflection, taken at time *t*, in seconds."""
        self._now = t
        taken = self.watch.add(t, found, x, y, score)
        if self.step is not None and self._touched_at is None:
            typical = self.watch.typical
            if not taken or (
                typical is not None and abs(score - typical) > _TOUCHED_SCORE * typical
            ):
                # A hand over the mirror, or near it, is a hand at the knobs.
                self._touched_at = t
                self._show_step()
        seen = self.watch.last_seen
        if seen is None or t - seen > _LOST_AFTER:
            self._go_missing()
            return
        if self._lost and taken:
            self._lost = False
            self.headline = "Back in sight"
            self.detail = (
                "Hands off the platform: where the reflection is now gets "
                "measured once it holds still."
            )
        still = self.watch.still(t)
        if self.step is None:
            if still is not None:
                if self._interrupted is not None:
                    self._after_losing(still)
                self._decide(still)
            return
        if self._touched_at is None:
            recent = self.watch.recent(_TOUCHED_LOOKS)
            start = self._start
            if recent is not None and start is not None:
                moved = math.hypot(recent[0] - start.x, recent[1] - start.y)
                if moved > max(_TOUCHED, 6 * self.watch.precision(_TOUCHED_LOOKS)):
                    self._touched_at = t
                    self._show_step()
        if (
            self._touched_at is None
            or still is None
            or still.since <= self._touched_at
        ):
            self._still_from = None
            return
        if self._still_from is None:
            self._still_from = still.since
        if (
            self._done_said
            or self.held >= _PATIENCE
            or (self.held >= _SURE and self._gone_far_enough(still))
        ):
            self._finish(still)

    def done(self) -> None:
        """The knob has been turned: measure as soon as the reflection is
        still, whether or not it looked touched or went far enough."""
        if self.step is None:
            return
        self._done_said = True
        if self._touched_at is None:
            self._touched_at = self._now
        self._show_step()

    def cannot_turn(self) -> None:
        """The knob will not turn as far as asked: it is at the end of its
        thread. Where it stopped is measured once the reflection is still,
        and from then on it is left be that way -- the other two, turned
        the other way, tilt the platform just the same, and raise or lower
        all of it instead."""
        if self.step is None:
            return
        self._stopped_said = True
        self.done()

    @property
    def awaited(self) -> bool:
        """Whether the turn was said to be done -- or the knob to go no
        further -- and only the reflection holding still is waited for."""
        return self.step is not None and self._done_said

    @property
    def stopping(self) -> bool:
        """Whether the knob being turned was said to go no further."""
        return self.step is not None and self._stopped_said

    def forget_limits(self) -> None:
        """Every knob goes as far as it is asked again: one said to stop
        turned out to turn after all, or something under a post changed."""
        if not self.travel.limited:
            return
        self.travel = Travel()
        self.notice = ""
        self._drop_step()
        self._say("note", "Forgetting where the knobs stop")

    def _gone_far_enough(self, still: Still) -> bool:
        """Whether a turn of a known knob has taken the reflection nearly all
        the way it should, along the way it should. A knob being found has
        nothing to go by -- the others can move it twice as far or half -- so
        its turn is done only when the reflection has stayed still long
        enough, or when it is said to be."""
        step, start = self.step, self._start
        if step is None or start is None or step.expected is None:
            return False
        along = step.expected
        reach = along[0] * along[0] + along[1] * along[1]
        if reach <= 0:
            return True
        progress = ((still.x - start.x) * along[0] + (still.y - start.y) * along[1]) / reach
        return progress >= _MOST_OF_THE_WAY

    @property
    def target(self) -> "tuple[float, float] | None":
        """Where the turn asked for should take the reflection, as an offset
        from the frame's centre: where the turn started from and what the
        knob does. None while there is no such turn, or the knob is not
        known yet."""
        step, start = self.step, self._start
        if step is None or start is None or step.expected is None:
            return None
        return (start.x + step.expected[0], start.y + step.expected[1])

    @property
    def patience(self) -> float:
        """How long the reflection has to hold still for a turn to count as
        done without being said to be, in seconds."""
        return _PATIENCE

    @property
    def lost(self) -> bool:
        """Whether the reflection has been out of sight for a while."""
        return self._lost

    def set_tolerance(self, tolerance: float) -> None:
        self.tolerance = float(tolerance)

    def identify_again(self) -> None:
        """Forget what the knobs do and find it again, from the next still."""
        if self.knobs.complete:
            self._before = self.knobs
        self.knobs = self.knobs.forgotten()
        self.notice = ""
        self._drop_step()
        self._say("note", "Finding what each knob does again")

    def carry_on(self) -> None:
        """It was the hand that went wrong, not the platform: go back to the
        knobs as they were and on from wherever the reflection is now."""
        if self._before is None:
            return
        self.knobs, self._before = self._before, None
        self.notice = ""
        self._drop_step()
        self._say("note", "Carrying on with the knobs as they were")

    # -- deciding ---------------------------------------------------------

    def _decide(self, still: Still) -> None:
        """Nothing is asked for: say the next turn, from where it is now."""
        self.position = still.at
        knob = self.knobs.next_unknown()
        if knob is not None:
            if self._origin is None:
                self._origin, self._turned = still, 0.0
            self.phase = "identifying"
            self._ask(Step(knob, self._finding_turn(knob), "identify"), still)
            self._say("note", f"From {_where(still.at)}")
            return
        tolerance = self.tolerance * (_HYSTERESIS if self.phase == "square" else 1.0)
        distance = math.hypot(*still.at)
        plan = None
        nearest = still.at
        if distance > tolerance:
            nearest = self.knobs.reachable(still.at, self.travel)
            reach = math.hypot(*nearest)
            # Out of travel: square is not inside it, and nothing nearer that
            # is would be worth a turn.
            if (
                reach > tolerance
                and distance - reach < _SIGNAL
                and self.knobs.plan(still.at) is not None
            ):
                self._out_of_travel(still, distance, nearest)
                return
            plan = self.knobs.plan(still.at, self.travel)
            if plan is None and self.travel.limited and self.knobs.plan(still.at) is not None:
                self._out_of_travel(still, distance, nearest)
                return
        if plan is None:
            if not self.trail or self.trail[-1] != still.at:
                self.trail = (self.trail + [still.at])[-_TRAIL:]
            if self.phase != "square":
                self.phase = "square"
                self.notice = ""
                self._say(
                    "square",
                    f"Square: the reflection is {_percent(distance)} off centre. "
                    "No more turns.",
                )
            self.headline = "Square: no more turns"
            self.detail = (
                f"{_percent(distance)} off centre, within "
                f"{_percent(self.tolerance)}. Leave the platform be."
            )
            return
        knob, turns = plan
        self.phase = "guiding"
        self._ask(Step(knob, turns, "correct", self.knobs.predict(knob, turns)), still)
        # Written down for working out afterwards what it did and why.
        whole = self.knobs.turns_for(still.at, self.travel) or ()
        self._say(
            "note",
            f"From {_where(still.at)}, turns in all: "
            + ", ".join(f"{k + 1} {t:+.2f}" for k, t in enumerate(whole))
            + (
                f"; the travel reaches no nearer than {_where(nearest)}"
                if math.hypot(*nearest) > tolerance
                else ""
            ),
        )

    def _finding_turn(self, knob: int) -> float:
        """How far to turn *knob* to find what it does: clockwise, unless it
        goes further the other way than that."""
        turns = self.knobs.identify_turns
        clockwise, anticlockwise = self.travel.allowed(knob)
        if clockwise >= turns or clockwise >= anticlockwise:
            room, way = clockwise, 1.0
        else:
            room, way = anticlockwise, -1.0
        # As much as it has, if that is less but still enough to see; a knob
        # found to stop both ways is asked for the whole turn regardless.
        amount = quantise(min(turns, room))
        if amount < 0.25:
            amount = turns
        return way * amount

    def _out_of_travel(
        self, still: Still, distance: float, nearest: "tuple[float, float]"
    ) -> None:
        """Not square, and every turn nearer would take a knob past where
        it was found to stop."""
        if not self.trail or self.trail[-1] != still.at:
            self.trail = (self.trail + [still.at])[-_TRAIL:]
        ends = " and ".join(
            f"knob {knob + 1} as far {'clockwise' if way > 0 else 'anticlockwise'} as it goes"
            for knob, way in self.travel.ends()
        )
        if self.phase != "stuck":
            self.phase = "stuck"
            # This says it all: what the last knob to stop left is said in it.
            self.notice = ""
            rooms = ", ".join(
                f"{k + 1} {clockwise:g} clockwise / {anticlockwise:g} anticlockwise"
                for k, (clockwise, anticlockwise) in enumerate(self.travel.room)
            )
            self._say(
                "warning",
                f"Out of travel {_percent(distance)} off centre, at {_where(still.at)}: "
                f"{ends}. The travel reaches no nearer than {_where(nearest)}. "
                f"Turns left: {rooms}. Knobs (a turn clockwise): {_vectors(self.knobs)}",
            )
        short = self.knobs.shortfall(still.at, self.travel)
        self.headline = "The knobs have run out of travel"
        self.detail = (
            f"{_percent(distance)} off centre, and nearer needs a knob further than "
            f"it goes: {ends}. Square is about {short:.1f} turns past their ends: "
            f"packing a post up by what {short:.1f} turns of its knob would raise it "
            "brings it within reach. If a knob turns further after all, press "
            "Forget where the knobs stop."
        )

    def _ask(self, step: Step, still: Still) -> None:
        self.step = step
        self._start = still
        if not self.trail or self.trail[-1] != still.at:
            self.trail = (self.trail + [still.at])[-_TRAIL:]
        self._touched_at = None
        self._still_from = None
        self._done_said = False
        self._stopped_said = False
        self._show_step()
        self._say("step", step.shown)

    def _show_step(self) -> None:
        step = self.step
        if step is None:
            return
        if self._stopped_said:
            self.headline = f"Knob {step.knob + 1}: at its end, hands off"
            self.detail = (
                "Where it stopped is measured once the reflection has held still; "
                "then the other knobs make up for it."
            )
            return
        # The turn stays said all the while it is under way: someone turning
        # a knob looks up to see how far it was to go, not to be hurried.
        self.headline = step.shown
        if self._done_said:
            self.detail = (
                "Done: measured as soon as the reflection holds still. Hands off "
                "the platform."
            )
            return
        if self._touched_at is not None:
            self.detail = (
                "Turning. When the turn is done, take your hand off the platform: "
                f"it is measured once the reflection has held still for "
                f"{_PATIENCE:.0f} s -- sooner after Done turning."
            )
            return
        if step.purpose == "identify":
            self.detail = (
                f"Finding what each knob does: {self.knobs.found + 1} of {KNOBS}. "
                "Turn it in one go, then take your hand off the platform."
            )
        else:
            self.detail = (
                f"{_percent(math.hypot(*self._start.at)) if self._start else ''} "
                "off centre. Turn it in one go, then take your hand off the "
                "platform."
            ).strip()

    def _drop_step(self) -> None:
        self.step = None
        self._start = None
        self._touched_at = None
        self._still_from = None
        self._done_said = False
        self._stopped_said = False
        self._interrupted = None
        self._origin = None
        self._turned = 0.0
        self.phase = "waiting"
        self.headline = "Hold still..."
        self.detail = (
            "Hands off the platform: where the reflection is gets measured "
            "once it holds still."
        )

    def _go_missing(self) -> None:
        """Out of sight for a while. A turn under way is given up there and
        then -- what it did cannot be measured, and asking for it still
        would ask for it again -- and the way back is said instead."""
        if self._lost:
            return
        self._lost = True
        step = self.step or self._interrupted
        if self.step is not None:
            self._interrupted = self.step
            self.step = None
            self._start = None
            self._touched_at = None
            self._still_from = None
            self._done_said = False
            self._stopped_said = False
        self.headline = "The reflection is out of sight"
        back = ""
        if step is not None:
            way = "anticlockwise" if step.turns > 0 else "clockwise"
            back = (
                f" If the turn took it out of view, turn knob {step.knob + 1} "
                f"back {way} until it is in sight again."
            )
        self.detail = "A hand over the mirror hides it: take it away." + back
        self._say("warning", "The reflection is out of sight." + back)

    def _after_losing(self, still: Still) -> None:
        """In sight and still again after a turn that lost it: start afresh
        from here, and find a knob with less turning than lost it."""
        step, self._interrupted = self._interrupted, None
        self._origin, self._turned = None, 0.0
        if step is None:
            return
        if step.purpose == "identify":
            turns = max(0.25, quantise(self.knobs.identify_turns / 2))
            self.knobs = replace(self.knobs, identify_turns=turns)
            self._say(
                "note",
                f"Knob {step.knob + 1} took the reflection out of sight; finding "
                f"it again with {describe_turns(turns).replace(' clockwise', '')}",
            )
        else:
            self._say(
                "note",
                f"Knob {step.knob + 1}: the reflection went out of sight during "
                "the turn, so it says nothing about the knob",
            )

    # -- measuring what a turn did -----------------------------------------------

    def _finish(self, still: Still) -> None:
        step, start = self.step, self._start
        assert step is not None and start is not None
        stopped = self._stopped_said
        self.step = None
        self._touched_at = None
        self._still_from = None
        self._done_said = False
        self._stopped_said = False
        self.position = still.at
        self.turns_measured += 1
        moved = (still.x - start.x, still.y - start.y)
        if stopped:
            self._stopped(step, moved)
        else:
            self.travel = self.travel.turned(step.knob, step.turns)
            if step.purpose == "identify":
                self._identified(step, still)
            else:
                self._corrected(step, moved)
        if self.step is None:
            self._decide(still)

    def _stopped(self, step: Step, moved: "tuple[float, float]") -> None:
        """A knob that went no further: it is left be that way from now on.
        How far it went first is not known, so it says nothing of what the
        knob does."""
        knob = step.knob
        way = 1.0 if step.turns > 0 else -1.0
        # As much of the turn as the reflection went of the way it should,
        # for a knob known; half, for one being found.
        made = 0.5
        if step.expected is not None:
            reach = step.expected[0] ** 2 + step.expected[1] ** 2
            if reach > 0:
                along = (moved[0] * step.expected[0] + moved[1] * step.expected[1]) / reach
                made = min(max(along, 0.0), 1.0)
        self.travel = self.travel.stopped(knob, way, made * step.turns)
        if step.purpose == "identify":
            # What it moved on the way to its end is a turn of unknown size:
            # it is found again from here, the other way.
            self._origin, self._turned = None, 0.0
        named = "clockwise" if way > 0 else "anticlockwise"
        if step.purpose == "identify":
            self.notice = (
                f"Knob {knob + 1} is as far {named} as it goes, so it is found "
                "by turning it the other way."
            )
        else:
            self.notice = (
                f"Knob {knob + 1} is as far {named} as it goes. From here it is "
                "left be that way: the other knobs, turned the other way, tilt the "
                "platform just the same and raise or lower all of it instead."
            )
        self._say(
            "warning",
            f"Knob {knob + 1} goes no further {named}: it stopped "
            + (
                f"about {made:.0%} of the way through"
                if step.expected is not None
                else "part of the way through"
            )
            + f" {describe_turns(step.turns)}, at {_where(self.position or (0.0, 0.0))}",
        )

    def _identified(self, step: Step, still: Still) -> None:
        """A turn of a knob being found: is it enough to say what it does?"""
        knob = step.knob
        origin = self._origin or still
        self._turned += step.turns
        moved = (still.x - origin.x, still.y - origin.y)
        size = math.hypot(*moved)
        if size < max(_SIGNAL, 5 * self.watch.precision(still.looks)):
            self._say(
                "note",
                f"Knob {knob + 1}: {abs(self._turned):g} turns moved the reflection only "
                f"{_percent(size)} -- turning it further",
            )
            return
        vector = (moved[0] / self._turned, moved[1] / self._turned)
        for other, known in enumerate(self.knobs.vectors):
            if known is None or other == knob:
                continue
            angle = _angle(vector, known)
            if math.degrees(_ALIKE) <= angle <= 180 - math.degrees(_ALIKE):
                continue
            self._origin, self._turned = None, 0.0
            if self._alike == (knob, other):
                # Knob *knob* has done this twice now: it is knob *other*
                # that was found wrong -- turned in its place, perhaps.
                self._alike = None
                self.knobs = self.knobs.with_vector(knob, vector)
                vectors = list(self.knobs.vectors)
                vectors[other] = None
                self.knobs = replace(self.knobs, vectors=tuple(vectors))
                self.notice = (
                    f"Knob {knob + 1} went along the same line again, so it is "
                    f"knob {other + 1} that needs finding again."
                )
                self._say("warning", self.notice)
                return
            self._alike = (knob, other)
            self.notice = (
                f"That moved the reflection along the same line knob "
                f"{other + 1} does. Was it knob {knob + 1} that was "
                "turned? Finding it again."
            )
            self._say("warning", self.notice)
            return
        self._alike = None
        self.knobs = self.knobs.with_vector(knob, vector)
        self._origin, self._turned = None, 0.0
        per_turn = math.hypot(*vector)
        # Enough turning to find the next with, by what this one did.
        aim = quantise(_IDENTIFY_AIM / per_turn) if per_turn > 0 else 1.0
        self.knobs = replace(
            self.knobs, identify_turns=min(max(aim, 0.25), _MOST_TURNS)
        )
        self.notice = ""
        self._say(
            "found",
            f"Knob {knob + 1}: a turn clockwise moves the reflection "
            f"{_percent(per_turn)} ({_percent(vector[0])} across, "
            f"{_percent(vector[1])} down)",
        )
        closure = self.knobs.closure()
        if closure is not None:
            # Found again in full: the knobs from before are not gone back to.
            self._before = None
            self._say(
                "note",
                f"All three knobs found; one turn of each together moves the "
                f"reflection {closure:.0%} of what one alone does",
            )
            # Made to add up, as a platform's three posts do: what is out is
            # what finding them got wrong, and it is shared out among them.
            self.knobs = self.knobs.levelled()
            self._say("note", f"Knobs made to add up: {_vectors(self.knobs)}")
            if closure > _ADDS_UP:
                self.notice = (
                    f"The three knobs' moves are {closure:.0%} out from adding up, "
                    "as a platform's three posts should: a turn was probably more or "
                    "less than asked while they were found. Guiding with them anyway; "
                    "if it goes astray, press Find the knobs again."
                )
                self._say("warning", self.notice)

    def _corrected(self, step: Step, moved: "tuple[float, float]") -> None:
        """A correcting turn: did it go where it should, and what it says."""
        expected = step.expected or (0.0, 0.0)
        size, meant = math.hypot(*moved), math.hypot(*expected)
        enough = max(_SIGNAL, 5 * self.watch.precision(_STILL_LOOKS))
        if size >= enough and meant > 0 and _angle(moved, expected) > _WRONG_WAY:
            angle = _angle(moved, expected)
            self._before = self.knobs
            self.knobs = self.knobs.forgotten()
            self._origin, self._turned = None, 0.0
            self.notice = (
                f"Knob {step.knob + 1} sent the reflection {angle:.0f}° away from "
                "where it should have gone. If the platform was turned round, "
                "the knobs need finding again, and that starts now. If you "
                "turned another knob or the other way, press Carry on instead."
            )
            self._say(
                "warning",
                f"Knob {step.knob + 1} sent the reflection the wrong way. "
                "Finding the knobs again.",
            )
            return
        if meant >= 1.5 * _SIGNAL and size < 0.3 * meant:
            self._say(
                "note",
                f"Knob {step.knob + 1}: the reflection hardly moved "
                f"({_percent(size)} of {_percent(meant)} expected) -- was it turned?",
            )
            return
        self.notice = ""
        self._say(
            "note",
            f"Knob {step.knob + 1}, {describe_turns(step.turns)}: moved "
            f"{_percent(size)}, {_percent(meant)} expected, "
            f"{_angle(moved, expected) if size and meant else 0:.0f}° off; "
            f"now at {_where(self.position or (0.0, 0.0))}",
        )
        if size >= 3 * self.watch.precision(_STILL_LOOKS):
            # What this turn showed, in with what was known: by how big a
            # turn it was against the one the knob was found with.
            seen = (moved[0] / step.turns, moved[1] / step.turns)
            weight = _LEARN * min(1.0, abs(step.turns) / self.knobs.identify_turns)
            self.knobs = self.knobs.learned(step.knob, seen, weight)

    def _say(self, kind: str, text: str) -> None:
        self.news.append((kind, text))
