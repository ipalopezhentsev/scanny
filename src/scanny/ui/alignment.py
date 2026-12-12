"""Squaring the platform to the sensor with a mirror: the lens's own reflection.

Lay a mirror face up on the platform and the camera sees itself: its lens, a
set of concentric rings -- filter thread, name ring, front element, the iris
far inside. Where the reflection sits says how the mirror leans. Square to
the optical axis, the axis comes straight back on itself and the rings are
centred in the frame; tilted, the reflection slides towards whichever side
of the platform is higher. So the platform is square when the rings' common
centre is the frame's centre, and how far off it is says which way to tilt.

Three parts, kept apart so each can be tested on its own:

* :func:`find_rings` looks at one picture and says whether there are
  concentric rings in it, where their common centre is, and how sharp they
  are. Nothing in it knows about cameras.
* :class:`FocusSearch` walks the focus to wherever the rings read sharpest.
  The reflection is twice as far away as the mirror is -- the lens sees
  itself from behind the glass -- so focus left on the film plane shows it
  soft, and the search has to go and find it.
* :func:`advise` turns where the centre is into what to do about it, in the
  directions of the picture on screen.

How the rings are found
-----------------------

Every edge of a ring has its gradient pointing along a radius, so the lines
through the edge pixels along their gradients all pass through the common
centre -- whichever way round each edge is, dark inside or light inside.
That is a vote: each strong edge pixel votes along its gradient line, both
ways, and the centre of concentric rings is where the lines pile up. A
straight edge spreads its votes along a band instead, and texture scatters
them, so neither makes a peak.

A peak is only a candidate. What says it is the centre of rings is the
gradient energy around it split into the part along the radius and the part
across it. Rings put all of theirs along the radius; grain and clutter put
as much across as along, so the difference cancels them and leaves the
rings -- as a profile against the radius with a peak at every ring. Each
peak then has to go round: the radius it is at is cut into sectors, and only
a ring that is radial in most of the sectors where it is on the picture
counts. Two such rings and the picture has concentric rings in it.

The centre is then put exactly: the point nearest, in the least-squares
sense, to every gradient line through the rings' own edges, the far ones
weighed less because a small error in their direction moves them more.

The same split gives the number focus is walked by: the radial energy in
excess of the tangential, over the whole picture, divided by the square of
its level. Sharper rings have steeper edges and more of it; grain adds the
same to both halves and so nothing to the difference; and brightness is
divided out, as it is in :mod:`scanny.ui.sharpness`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = [
    "DEFAULT_TOLERANCE",
    "TOLERANCE_RANGE",
    "Advice",
    "FocusSearch",
    "Move",
    "Result",
    "Rings",
    "Sighting",
    "advise",
    "find_rings",
]

#: How wide a picture is analysed at, at most. Live view sends 640 across;
#: half of that keeps a ring's centre to a tenth of a pixel of the full frame
#: and costs a quarter as much.
_ANALYSIS_WIDTH = 330

#: Rings smaller than this share of the picture's short side are not looked
#: for: the dust on a mirror is round too, and a speck is not a lens.
_SMALLEST = 0.03
#: Nor larger than this share of its long side. The centre has to be on the
#: picture, but a big reflection's outer rings may run off it.
_LARGEST = 0.75

#: Which share of the edge pixels vote: the strongest ones. Enough of every
#: ring to find its centre by, few enough to keep clutter from voting much.
_VOTERS = 0.12
_MOST_VOTERS = 9000

#: How many of the best-voted places are tried as the centre. One is usually
#: enough; clutter can make a peak, and the rings decide between them.
_CANDIDATES = 3

#: How a ring is told from clutter. Its edge has to be radial -- this much
#: more energy along the radius than across it -- in this share of the
#: sectors of its circle that are on the picture, and enough of the circle
#: has to be on the picture to say.
_SECTORS = 36
_RADIAL = 2.0
_GOES_ROUND = 0.6
_ENOUGH_SEEN = 0.25

#: How many rings make the picture one of concentric rings.
_RINGS = 2

#: The weakest ring worth considering, against the strongest of them.
_FAINTEST = 0.08

#: How many rounds of closing in on a candidate, and how many of the
#: profile's strongest peaks guide it while no ring goes round yet.
_CLOSING_IN = 3
_GUIDES = 6

#: How much of the rings' edges has to have its opposite on the picture for
#: the centre to be put by those parts alone; see _Picture.refine.
_BALANCED = 0.25


@dataclass(frozen=True)
class Rings:
    """What :func:`find_rings` made of a picture.

    Positions and radii are in pixels of the picture it was given, whatever
    size that was -- the analysis is done smaller, but the answer is put
    back on the picture handed in.
    """

    #: The common centre of the rings, or of the best candidate there was.
    x: float
    y: float
    #: The radii of the rings that go round, innermost first.
    radii: "tuple[float, ...]"
    #: How sharp the rings are: radial gradient energy in excess of the
    #: tangential, over the square of the level. For walking focus by.
    score: float
    #: How much of each ring's circle, where it is on the picture, is radial.
    coverage: "tuple[float, ...]" = ()

    @property
    def found(self) -> bool:
        """Whether there are concentric rings here at all."""
        return len(self.radii) >= _RINGS


def find_rings(
    grey: np.ndarray, near: "tuple[float, float] | None" = None
) -> Rings:
    """Look for concentric rings in a picture, given as one channel of it.

    Always answers: with no rings in the picture the answer is the best
    candidate there was and no radii, so that its score -- which is what a
    focus search climbs -- still means something while the reflection is too
    soft to call rings.

    *near* is where the centre was last time, in the picture's pixels. It is
    tried first, and when there are rings round it the vote is not taken at
    all: a platform being tilted moves the reflection a little at a time, and
    the vote is most of what finding it costs.
    """
    pixels = np.asarray(grey, dtype=np.float32)
    if pixels.ndim != 2 or min(pixels.shape) < 16:
        return Rings(0.0, 0.0, (), 0.0)
    factor = max(1, int(np.ceil(pixels.shape[1] / _ANALYSIS_WIDTH)))
    small = _smooth(_reduce(pixels, factor))
    level = float(small.mean())
    if level <= 1.0:
        return Rings(0.0, 0.0, (), 0.0)
    picture = _Picture(small)
    tried: "list[tuple[float, float]]" = []
    if near is not None:
        tried.append(((near[0] + 0.5) / factor - 0.5, (near[1] + 0.5) / factor - 0.5))

    best: "tuple | None" = None

    def consider(cx: float, cy: float) -> bool:
        """Close in on the centre near (cx, cy); keep it if it is the best yet.

        A candidate a few pixels out smears every ring across a band of
        radii, and a smeared ring does not go round -- so the centre is
        closed in on by the profile's peaks as well, until it is near
        enough for the rings to show.
        """
        nonlocal best
        for _ in range(_CLOSING_IN):
            radii, _coverage, peaks = picture.rings_round(cx, cy)
            guide = radii or peaks[:_GUIDES]
            if not guide:
                break
            cx, cy = picture.refine(cx, cy, guide)
        radii, coverage, _peaks = picture.rings_round(cx, cy)
        score = picture.score(cx, cy, level)
        ranked = (len(radii) >= _RINGS, score)
        if best is None or ranked > best[0]:
            best = (ranked, cx, cy, radii, coverage, score)
        return len(radii) >= _RINGS

    # The last centre, when there are rings round it, is the answer. Every
    # other way, all the candidates are looked at and the best kept: a light
    # reflected off the glass can make a ring or two of its own, and it is the
    # lens -- many rings, the most radial energy -- that is wanted.
    if not (tried and consider(*tried[0])):
        for cx, cy in picture.candidates():
            consider(cx, cy)
    if best is None:
        return Rings(0.0, 0.0, (), 0.0)
    _ranked, cx, cy, radii, coverage, score = best
    # Back on the picture as given: pixel centres scale about their corners.
    return Rings(
        (cx + 0.5) * factor - 0.5,
        (cy + 0.5) * factor - 0.5,
        tuple(float(r) * factor for r in radii),
        float(score),
        tuple(float(c) for c in coverage),
    )


# -- walking focus to the rings ----------------------------------------------

#: How a sweep across the whole travel tells it has gone past the rings:
#: two readings in a row under this share of the sharpest it has seen.
_PAST = 0.5
#: The same for the walks that close in on the sharpest -- finer steps on a
#: rounded top, so a smaller fall says as much.
_FALLEN = 0.85
#: How many times a walk that found its sharpest at its very start is walked
#: again further down, in case the top is down there.
_EXTENSIONS = 2
#: The most probes one sweep may take, and the whole search: a lens that
#: never says it has reached the end of its travel must not walk forever.
_MOST_SWEEP = 40
_MOST_PROBES = 160


@dataclass(frozen=True)
class Move:
    """What the search wants done next: drive, then look or not.

    *steps* is signed the way :meth:`scanny.camera.nikon.NikonCamera.drive_focus`
    takes it, and nought means looking where the lens already is.
    """

    steps: int
    look: bool = True


@dataclass(frozen=True)
class Result:
    """What came of a :class:`Move`: whether the lens went, and what was seen.

    *moved* is False when the body said the lens was already at the end of
    its travel that way. *score* is None when nothing was looked at.
    """

    moved: bool = True
    score: "float | None" = None
    found: bool = False


class FocusSearch:
    """Walk focus to where the reflection's rings read sharpest.

    The reflection is of the lens, so it is twice as far off as the mirror is
    and focus set for the film shows it soft -- very soft, at the close
    distances a copy stand works at. The rings are found again long before
    they are sharp, which makes this two searches:

    * **A sweep** in big steps -- the coarse increment -- across the travel,
      for wherever the rings are at all: first one way from where the lens
      stands, until the body says it is at the end or the rings have come and
      gone again, then the other way if that found nothing better than the
      start. Skipped when the rings can already be seen where the lens is.
    * **Closing in**, twice: in medium steps across a coarse step either side
      of the sharpest so far, then in fine steps across a medium one. Each
      walk goes the one way, upwards, so the play in the gearing is taken up
      before the first reading of it and never again; and each starts from a
      little further down than it has to, for the same reason. A walk whose
      sharpest is its very first reading is walked again further down.

    The lens is left on the sharpest of the last walk, come to from below
    like every reading of it was. Nothing here talks to a camera: the search
    says what it wants as :class:`Move` and is told what came of each as a
    :class:`Result`, so it can be walked against a made-up lens in the tests.
    """

    def __init__(
        self, coarse: int, medium: int, fine: int, *, sweep: "bool | None" = None
    ) -> None:
        """*sweep*: True always to sweep, None to sweep only if the first
        look finds no rings -- which is what starting the alignment does --
        and False never to."""
        self.coarse = max(1, abs(int(coarse)))
        self.medium = max(1, min(abs(int(medium)), self.coarse))
        self.fine = max(1, min(abs(int(fine)), self.medium))
        self._sweep = sweep
        #: Where the lens is, in drive steps from where the search began.
        self.position = 0
        #: How many times the picture has been looked at.
        self.probes = 0
        #: The sharpest reading so far, and where it was.
        self.best: "tuple[float, int, bool] | None" = None
        #: What it is doing, in a few words, for the progress line.
        self.doing = "looking where focus is"
        self._play = self.medium
        # Where the last walk of closing in found its sharpest.
        self._level_best: "int | None" = None
        #: Where the near end of the travel is, once the body has said the
        #: lens is already there: a drive it refuses is one that moved
        #: nothing, so the count is exact at that moment. Nothing is driven
        #: past it after that -- a drive that ran into the end part way
        #: would leave the count out by however far it did not go.
        self.floor: "int | None" = None
        self._plan = self._walk()
        self._move: "Move | None" = next(self._plan)

    @property
    def move(self) -> "Move | None":
        """What to do next, or None once the lens stands on the sharpest."""
        return self._move

    def answer(self, result: Result) -> "Move | None":
        """Hear what came of the last move, and say what to do next."""
        if self._move is None:
            return None
        if result.moved:
            self.position += self._move.steps
        elif self._move.steps < 0:
            self.floor = self.position
        if self._move.look and result.moved and result.score is not None:
            self.probes += 1
            if self.best is None or result.score > self.best[0]:
                self.best = (float(result.score), self.position, bool(result.found))
        if self.probes >= _MOST_PROBES:
            self._move = None
            return None
        try:
            self._move = self._plan.send(result)
        except StopIteration:
            self._move = None
        return self._move

    @property
    def found(self) -> bool:
        """Whether the sharpest reading so far had rings in it."""
        return self.best is not None and self.best[2]

    # -- the plan -----------------------------------------------------------

    def _walk(self):
        here = yield Move(0)
        if self._sweep or (self._sweep is None and not here.found):
            yield from self._sweep_travel(here)
        for span, step, doing in (
            (self.coarse, self.medium, "closing in, medium steps"),
            (self.medium, self.fine, "closing in, fine steps"),
        ):
            self.doing = doing
            yield from self._close_in(span, step)
        self.doing = "settling on the sharpest"
        target = self._target
        yield from self._go_to(target)

    def _sweep_travel(self, here: Result):
        """Big steps one way, then the other if that did not find better."""
        start = self.position
        self.doing = "sweeping, one way"
        past = yield from self._sweep_one_way(+1, here)
        # Rings seen anywhere but where it started, or seen and gone past,
        # and the other way can only be worse: the reflection has one focus.
        if past or (self.found and self.best[1] != start):
            return
        self.doing = "sweeping, the other way"
        back = yield Move(start - self.position, look=False)
        if not back.moved:
            return
        yield from self._sweep_one_way(-1, here)

    def _sweep_one_way(self, direction: int, here: Result):
        """Coarse steps one way, until the end or until past the rings.

        True when it went past them: they were seen, and fell away again.
        """
        seen = [(here.score or 0.0, here.found)]
        for _ in range(_MOST_SWEEP):
            result = yield Move(direction * self.coarse)
            if not result.moved:
                return False
            seen.append((result.score or 0.0, result.found))
            sharpest = max(seen)
            if (
                sharpest[1]
                and len(seen) >= 3
                and sharpest not in seen[-2:]
                and all(score < _PAST * sharpest[0] for score, _f in seen[-2:])
            ):
                return True
        return False

    def _close_in(self, span: int, step: int):
        """Walk up across *span* either side of the sharpest, in *step*s."""
        centre = self._target
        for _ in range(1 + _EXTENSIONS):
            start = centre - span
            if self.floor is not None:
                start = max(start, self.floor)
            first = yield from self._go_to(start)
            low_end = not first.moved or start == self.floor
            walk = [(first.score or 0.0, self.position)]
            drops = 0
            for _ in range(4 * span // step + 2):
                sharpest = max(walk)[0]
                if self.position >= centre + span and walk[-1][0] < sharpest:
                    break
                result = yield Move(step)
                if not result.moved:
                    break
                walk.append((result.score or 0.0, self.position))
                drops = drops + 1 if walk[-1][0] < _FALLEN * max(walk)[0] else 0
                if drops >= 2:
                    break
            top = max(walk)
            self._level_best = top[1]
            if top[1] != walk[0][1] or low_end:
                return
            centre = start

    def _go_to(self, target: int):
        """Come to *target* from below and look there; answer what was seen.

        From below, always: going down, it goes a play's worth further than
        it needs and comes back up, so every reading the search compares was
        taken with the gearing loaded the same way. A body that says it is
        already at the end on the way down has been come to the end of, and
        what is seen is from there.
        """
        if self.floor is not None:
            target = max(target, self.floor)
        if target < self.position:
            below = target - self._play
            if self.floor is not None:
                below = max(below, self.floor)
            down = yield Move(below - self.position, look=False)
            result = yield Move(target - self.position)
            if not down.moved:
                return Result(False, result.score, result.found)
            return result
        result = yield Move(target - self.position)
        return result

    @property
    def _target(self) -> int:
        """Where to close in round: the last walk's sharpest, or the best yet."""
        if self._level_best is not None:
            return self._level_best
        return self.best[1] if self.best is not None else self.position

    def describe(self) -> str:
        """A line for the progress readout."""
        if self.best is None:
            return self.doing
        sharpest, _where, rings = self.best
        seen = "rings seen" if rings else "no rings yet"
        return (
            f"{self.doing}: {self.probes} look{'' if self.probes == 1 else 's'}, "
            f"sharpest {sharpest:.2f} ({seen})"
        )


# -- where the reflection is, and what to do about it -------------------------

#: How near the frame's centre counts as square, by default: a share of the
#: frame's height. Half a per cent is a tenth of a millimetre on a full-frame
#: sensor, and on a copy stand working near life size it leaves a frame of
#: film a few hundredths of a millimetre higher at one edge than the other --
#: a small part of any depth of field worth working at.
DEFAULT_TOLERANCE = 0.005
TOLERANCE_RANGE = (0.0005, 0.05)


@dataclass(frozen=True)
class Sighting:
    """Where one picture put the reflection: a place on the sensor.

    In fractions of the **whole frame**, as everything kept on the sensor is
    here, so that it means the same thing at any magnification. The frame's
    centre is (0.5, 0.5), and that is where the optical axis meets it.
    """

    #: Whether the picture had concentric rings in it at all.
    found: bool
    #: Their common centre, in fractions of the whole frame.
    x: float
    y: float
    #: Their radii, in fractions of the frame's height.
    radii: "tuple[float, ...]"
    #: The frame's width over its height, which turns the two kinds of
    #: fraction into one distance.
    aspect: float
    #: How sharp the rings were, for the record.
    score: float = 0.0

    @classmethod
    def of(cls, rings: Rings, frame, width: int, height: int) -> "Sighting":
        """Place *rings*, found on a *width* by *height* picture, on the sensor.

        *frame* is the live-view frame the picture is of -- anything with its
        ``crop_normalised``, ``image_width`` and ``image_height`` -- whose crop
        says which part of the sensor the picture shows.
        """
        left, top, across, down = frame.crop_normalised
        aspect = (
            frame.image_width / frame.image_height
            if frame.image_height
            else width / max(height, 1)
        )
        # A picture pixel as a share of the frame's height: the picture is
        # *across* of the frame's width over *width* pixels.
        scale = across * aspect / max(width, 1)
        return cls(
            rings.found,
            left + (rings.x + 0.5) / max(width, 1) * across,
            top + (rings.y + 0.5) / max(height, 1) * down,
            tuple(r * scale for r in rings.radii),
            aspect,
            rings.score,
        )

    @property
    def offset(self) -> "tuple[float, float]":
        """How far the centre is from the frame's: across, down, as shares of
        the frame's height."""
        return ((self.x - 0.5) * self.aspect, self.y - 0.5)

    @property
    def distance(self) -> float:
        return float(np.hypot(*self.offset))


@dataclass(frozen=True)
class Advice:
    """What a sighting means for the platform, in words and a direction."""

    #: Whether the platform is square to the sensor, within the tolerance.
    aligned: bool
    #: The short answer: how far off, or that it is square.
    headline: str
    #: What to do about it.
    action: str
    #: Which way the reflection has to go on screen, a unit vector, or None.
    towards: "tuple[float, float] | None" = None


def advise(
    sighting: "Sighting | None", tolerance: float, orientation=None
) -> Advice:
    """What to do with the platform, the way the picture is being shown.

    A tilted mirror sends the axis back off to one side, and the reflection
    slides **towards whichever side of the platform is higher**: so it is that
    side that wants lowering, or the one across from it raising. Said in the
    directions of the picture on screen -- turned and mirrored the way the
    view is -- because the picture is what is being looked at while the
    screws are turned, and the platform's sides are where the picture shows
    them.
    """
    if sighting is None:
        return Advice(False, "", "")
    if not sighting.found:
        return Advice(
            False,
            "No reflection found",
            "Look for the lens in the picture: a set of rings, one inside the "
            "other. Not there at all, and the platform is too far off to see "
            "it -- tilt it until the lens comes into view. There but soft, "
            "focus again on it.",
        )
    across, down = _on_screen(*sighting.offset, orientation)
    distance = float(np.hypot(across, down))
    off = f"{_percent(distance)} off centre"
    if distance <= tolerance:
        return Advice(
            True,
            f"Square to the sensor: {off}",
            "The reflection is centred. Nothing to do, unless the "
            "platform is knocked.",
        )
    sides: "list[tuple[str, str, float]]" = []
    if abs(across) > tolerance / 2:
        sides.append(("right", "left", across) if across > 0 else ("left", "right", -across))
    if abs(down) > tolerance / 2:
        sides.append(("bottom", "top", down) if down > 0 else ("top", "bottom", -down))
    where = " and ".join(
        f"{_percent(amount)} "
        + {
            "right": "right of",
            "left": "left of",
            "top": "above",
            "bottom": "below",
        }[side]
        for side, _other, amount in sides
    )
    high = " and the ".join(side for side, _other, _amount in sides)
    low = " and the ".join(other for _side, other, _amount in sides)
    plural = "s" if len(sides) > 1 else ""
    action = (
        f"The reflection is {where} the frame's centre. Lower the platform's "
        f"side{plural} at the {high} of the picture, or raise the one{plural} "
        f"at the {low}: raising a side moves the reflection towards it."
    )
    return Advice(False, off, action, (-across / distance, -down / distance))


def _on_screen(
    across: float, down: float, orientation=None
) -> "tuple[float, float]":
    """A direction on the sensor as the same direction on screen.

    The turning part of :meth:`scanny.ui.orientation.Orientation.to_view`:
    a mirror across the vertical middle, then quarter turns clockwise.
    """
    if orientation is None:
        return across, down
    if orientation.mirrored:
        across = -across
    for _ in range(orientation.turns):
        across, down = -down, across
    return across, down


def _percent(share: float) -> str:
    """A share of the frame's height as a percentage, as finely as it matters."""
    value = 100.0 * share
    return f"{value:.2f}%" if value < 1.0 else f"{value:.1f}%"


# -- the arithmetic ---------------------------------------------------------


class _Picture:
    """One picture's gradients, and everything asked of them.

    Made once per picture, because every question about a candidate centre
    wants the same gradients and the same grid of pixel positions, and
    making those is a good part of the cost.
    """

    def __init__(self, pixels: np.ndarray) -> None:
        self.height, self.width = pixels.shape
        self.gx, self.gy = _gradients(pixels)
        self.energy = self.gx * self.gx + self.gy * self.gy
        ys, xs = np.mgrid[0 : self.height, 0 : self.width]
        self.xs = xs.astype(np.float32)
        self.ys = ys.astype(np.float32)
        self.smallest = max(3.0, _SMALLEST * min(self.height, self.width))
        self.largest = _LARGEST * max(self.height, self.width)

    # -- where the centre might be ---------------------------------------

    def candidates(self) -> "list[tuple[float, float]]":
        """The places most gradient lines pass through, best first."""
        flat = self.energy.ravel()
        count = min(_MOST_VOTERS, max(16, int(_VOTERS * flat.size)))
        if count >= flat.size:
            chosen = np.arange(flat.size)
        else:
            chosen = np.argpartition(flat, -count)[-count:]
        chosen = chosen[flat[chosen] > 1e-6]
        if chosen.size < 16:
            return [(self.width / 2, self.height / 2)]
        ys, xs = np.divmod(chosen, self.width)
        strength = np.sqrt(flat[chosen])
        nx = (self.gx.ravel()[chosen] / strength).astype(np.float32)
        ny = (self.gy.ravel()[chosen] / strength).astype(np.float32)
        # Into cells of two pixels, a vote every two pixels along each line:
        # plenty to find a peak by, which refine() then puts exactly. Votes
        # that leave the picture all go to one cell past its end rather than
        # being picked out, which is the slow part of doing it the other way.
        cols, rows = (self.width + 1) // _CELL, (self.height + 1) // _CELL
        outside = rows * cols
        reach = np.arange(self.smallest, self.largest, _CELL, dtype=np.float32)
        tally = np.zeros(outside + 1, dtype=np.float64)
        for sign in (1.0, -1.0):
            px = (xs[:, None] + sign * nx[:, None] * reach[None, :]) / _CELL
            py = (ys[:, None] + sign * ny[:, None] * reach[None, :]) / _CELL
            ix = px.astype(np.int32)
            iy = py.astype(np.int32)
            cell = iy * cols + ix
            cell[(px < 0) | (py < 0) | (ix >= cols) | (iy >= rows)] = outside
            tally += np.bincount(cell.ravel(), minlength=outside + 1)
        grid = tally[:outside].reshape(rows, cols)
        for _ in range(2):
            grid = _smooth(grid)
        found: "list[tuple[float, float]]" = []
        apart = max(3, int(self.smallest / _CELL))
        for _ in range(_CANDIDATES):
            row, col = np.unravel_index(int(np.argmax(grid)), grid.shape)
            if grid[row, col] <= 0:
                break
            found.append(((col + 0.5) * _CELL - 0.5, (row + 0.5) * _CELL - 0.5))
            grid[
                max(0, row - apart) : row + apart + 1,
                max(0, col - apart) : col + apart + 1,
            ] = 0.0
        return found or [(self.width / 2, self.height / 2)]

    # -- what is round it -------------------------------------------------

    def _polar(
        self, cx: float, cy: float
    ) -> "tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]":
        """Every pixel's offset and radius from (cx, cy), and its gradient's
        energy along that radius and across it."""
        dx = self.xs - np.float32(cx)
        dy = self.ys - np.float32(cy)
        radius = np.hypot(dx, dy)
        safe = np.maximum(radius, np.float32(1e-6))
        along = (self.gx * dx + self.gy * dy) / safe
        across = (self.gy * dx - self.gx * dy) / safe
        return dx, dy, radius, along * along, across * across

    def rings_round(
        self, cx: float, cy: float
    ) -> "tuple[list[float], list[float], list[float]]":
        """The rings about (cx, cy) that go round, how far round each goes,
        and the radii of every peak of the profile, strongest first."""
        dx, dy, radius, along, across = self._polar(cx, cy)
        excess = (along - across).ravel()
        bins = np.rint(radius).astype(np.int32).ravel()
        top = int(self.largest) + 2
        keep = bins < top
        counts = np.bincount(bins[keep], minlength=top).astype(np.float64)
        profile = np.bincount(bins[keep], weights=excess[keep], minlength=top)
        profile = _smooth_line(profile / np.maximum(counts, 1.0))
        start = int(np.ceil(self.smallest))
        if start >= top - 2:
            return [], [], []
        strongest = float(profile[start:].max(initial=0.0))
        if strongest <= 0.0:
            return [], [], []
        inner = profile[start : top - 1]
        before = profile[start - 1 : top - 2]
        after = profile[start + 1 : top]
        peaks = list(
            start
            + np.flatnonzero(
                (inner > _FAINTEST * strongest) & (inner >= before) & (inner > after)
            )
        )
        # One edge blurred over several pixels is one ring, not three.
        peaks.sort(key=lambda index: -profile[index])
        chosen: "list[int]" = []
        for index in peaks:
            if all(abs(index - other) >= 3 for other in chosen):
                chosen.append(int(index))

        # Sectors by the signs and the slope of the offset rather than by
        # arctan2, which is the costliest thing that could be asked here.
        angle = np.arctan2(dy.ravel(), dx.ravel())
        sector = ((angle + np.pi) * (_SECTORS / (2 * np.pi))).astype(np.int32)
        sector = np.minimum(sector, _SECTORS - 1)
        radius = radius.ravel()
        along, across = along.ravel(), across.ravel()
        centres = (np.arange(_SECTORS) + 0.5) / _SECTORS * 2 * np.pi - np.pi
        radii: "list[float]" = []
        coverage: "list[float]" = []
        for index in sorted(chosen):
            r = _peak_radius(profile, index)
            band = np.abs(radius - r) <= max(1.5, 0.015 * r)
            radial = np.bincount(sector[band], weights=along[band], minlength=_SECTORS)
            tangential = np.bincount(
                sector[band], weights=across[band], minlength=_SECTORS
            )
            # Only the part of the circle that is on the picture can be judged.
            sx = cx + r * np.cos(centres)
            sy = cy + r * np.sin(centres)
            seen = (
                (sx >= 1) & (sx <= self.width - 2) & (sy >= 1) & (sy <= self.height - 2)
            )
            if seen.sum() < _ENOUGH_SEEN * _SECTORS:
                continue
            radial_here = radial > _RADIAL * tangential
            share = float((radial_here & seen).sum()) / float(seen.sum())
            if share >= _GOES_ROUND:
                radii.append(r)
                coverage.append(share)
        return radii, coverage, [float(index) for index in chosen]

    # -- exactly where ----------------------------------------------------

    def refine(
        self, cx: float, cy: float, radii: "list[float]"
    ) -> "tuple[float, float]":
        """The point nearest every gradient line through the rings' own edges.

        Each line is weighed by its edge's energy and by how far it is from
        the centre: an error of a degree in a gradient's direction moves its
        line by a pixel at sixty pixels out and by nothing at all where it
        starts. The lines that miss by much -- lettering, clutter on a ring --
        are let go, a few at a time, as the centre closes in.

        **Only the parts of a ring whose opposite part is on the picture too**
        are used, when there are enough of them. Every edge's direction is a
        little off, and how far off depends on how the edge lies across the
        pixel grid -- which is the same at opposite sides of a circle, where
        the error moves the two lines the opposite ways and cancels. A ring
        run off the edge of the picture keeps the errors of the arc that is
        left, and a ring bigger than the frame put the centre most of a pixel
        out before this; balanced, it is a tenth of that.
        """
        radius = np.hypot(self.xs - np.float32(cx), self.ys - np.float32(cy))
        band = np.zeros(radius.shape, dtype=bool)
        for r in radii:
            band |= np.abs(radius - r) <= max(2.0, 0.02 * r)
        band &= self.energy > 1e-6
        if band.sum() < 8:
            return cx, cy
        opposite_x = np.float32(2 * cx) - self.xs
        opposite_y = np.float32(2 * cy) - self.ys
        paired = (
            (opposite_x >= 1)
            & (opposite_x <= self.width - 2)
            & (opposite_y >= 1)
            & (opposite_y <= self.height - 2)
        )
        balanced = band & paired
        if balanced.sum() >= max(64, _BALANCED * band.sum()):
            band = balanced
        px = self.xs[band].astype(np.float64)
        py = self.ys[band].astype(np.float64)
        energy = self.energy[band].astype(np.float64)
        strength = np.sqrt(energy)
        # The tangent at each edge pixel: across its gradient.
        tx = -self.gy[band] / strength
        ty = self.gx[band] / strength
        dot = tx * px + ty * py
        for spread in (3.0, 1.5, 0.75):
            r = np.hypot(px - cx, py - cy)
            doubt = 0.5**2 + (0.02 * r) ** 2
            miss = (cx - px) * tx + (cy - py) * ty
            weight = energy / doubt * np.exp(
                -0.5 * miss * miss / (spread * spread * doubt)
            )
            a = np.array(
                [
                    [np.sum(weight * tx * tx), np.sum(weight * tx * ty)],
                    [np.sum(weight * tx * ty), np.sum(weight * ty * ty)],
                ]
            )
            if np.linalg.cond(a) > 1e8:
                break
            b = np.array([np.sum(weight * tx * dot), np.sum(weight * ty * dot)])
            cx, cy = (float(v) for v in np.linalg.solve(a, b))
        return cx, cy

    # -- how sharp --------------------------------------------------------

    def score(self, cx: float, cy: float, level: float) -> float:
        """Radial gradient energy in excess of tangential, over the level squared."""
        _dx, _dy, radius, along, across = self._polar(cx, cy)
        outside = radius >= self.smallest
        excess = float(np.sum((along - across)[outside])) / max(1, int(outside.sum()))
        return max(0.0, 1000.0 * excess / (level * level))


#: The size of a cell of the vote, in analysed pixels, and the distance
#: between two votes along a line.
_CELL = 2


def _reduce(pixels: np.ndarray, factor: int) -> np.ndarray:
    """The picture *factor* times smaller each way, by averaging blocks."""
    if factor <= 1:
        return pixels
    h = pixels.shape[0] // factor * factor
    w = pixels.shape[1] // factor * factor
    blocks = pixels[:h, :w].reshape(h // factor, factor, w // factor, factor)
    return blocks.mean(axis=(1, 3), dtype=np.float32)


def _smooth(pixels: np.ndarray) -> np.ndarray:
    """A 1-2-1 blur each way: JPEG blocking and grain off the gradients."""
    padded = np.pad(pixels, 1, mode="edge")
    across = (padded[:, :-2] + 2 * padded[:, 1:-1] + padded[:, 2:]) / 4
    return (across[:-2] + 2 * across[1:-1] + across[2:]) / 4


def _smooth_line(values: np.ndarray) -> np.ndarray:
    padded = np.pad(values, 1, mode="edge")
    return (padded[:-2] + 2 * padded[1:-1] + padded[2:]) / 4


def _gradients(pixels: np.ndarray) -> "tuple[np.ndarray, np.ndarray]":
    """Central differences, nought along the border where there is no pair."""
    gx = np.zeros_like(pixels)
    gy = np.zeros_like(pixels)
    gx[1:-1, 1:-1] = (pixels[1:-1, 2:] - pixels[1:-1, :-2]) / 2
    gy[1:-1, 1:-1] = (pixels[2:, 1:-1] - pixels[:-2, 1:-1]) / 2
    return gx, gy


def _peak_radius(profile: np.ndarray, index: int) -> float:
    """Where between the bins the peak is, from a parabola through three."""
    left, middle, right = profile[index - 1], profile[index], profile[index + 1]
    bend = left - 2 * middle + right
    if bend >= 0:
        return float(index)
    return float(index) + 0.5 * float(left - right) / float(bend)
