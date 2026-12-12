"""A made-up levelling platform under a mirror, and a hand that turns its knobs.

Shared by the knob guide's tests. It behaves the way a real one did under a
D750: the reflection's centre wanders by a quarter of a per cent across and a
tenth down from one look to the next; a hand on a knob presses on the
platform and swings the reflection a few per cent while it turns; a whole
turn takes two grips with a pause between; and a hand over the mirror now
and then hides the rings or makes faint ones of its own.
"""

from __future__ import annotations

import math

import numpy as np

#: What one turn clockwise of each knob does, as a real platform's did:
#: across and down, in shares of the frame's height.
KNOB_MOVES = ((0.0121, -0.0013), (0.0038, -0.0193), (-0.0150, 0.0200))

LOOK = 0.2  # seconds between looks


class Platform:
    """Where the reflection is, given how far each knob has been turned."""

    def __init__(self, start=(0.075, -0.055), moves=KNOB_MOVES, seed=3,
                 noise=(0.0025, 0.001), limits=None):
        self.start = np.array(start, dtype=float)
        self.moves = [np.array(m, dtype=float) for m in moves]
        self.turned = [0.0, 0.0, 0.0]
        #: How far each knob goes from where it starts, (anticlockwise,
        #: clockwise) as signed turns: the ends of its thread.
        self.limits = list(limits) if limits else [(-math.inf, math.inf)] * 3
        self.rng = np.random.default_rng(seed)
        self.noise = noise
        #: A push on the platform from a hand, and whether a hand hides it.
        self.push = np.zeros(2)
        self.hidden = False

    def rotate(self, degrees: float) -> None:
        """Turn the platform round under the camera: every knob's move turns."""
        a = math.radians(degrees)
        turn = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
        self.moves = [turn @ m for m in self.moves]
        self.start = turn @ self.start

    @property
    def offset(self) -> np.ndarray:
        position = self.start.copy()
        for move, turned in zip(self.moves, self.turned):
            position += move * turned
        return position

    def look(self) -> "tuple[bool, float, float, float]":
        """found, across, down, score -- as a sighting gives them."""
        if self.hidden:
            return True, -0.6, 0.17, 0.0
        x, y = self.offset + self.push
        x += self.rng.normal(0, self.noise[0])
        y += self.rng.normal(0, self.noise[1])
        touched = bool(np.any(self.push))
        score = 33.0 + self.rng.normal(0, 0.25) + (self.rng.normal(0, 5) if touched else 0)
        if abs(x) > 0.3 or abs(y) > 0.3:
            return False, 0.0, 0.0, 0.0
        return True, float(x), float(y), float(score)


class Hand:
    """Turns the knob a guide asks for, the way a person does.

    Waits a moment, then turns in *grips*, pressing on the platform while each
    lasts and pausing between them, then lets go. Turns a little more or less
    than asked; and can be told to turn the wrong knob, or the wrong way.
    """

    def __init__(self, platform: Platform, guide, *, grips=2, pause=2.0, error=0.1,
                 seed=5, hide=False, every=LOOK):
        self.platform = platform
        self.guide = guide
        self.grips = grips
        self.pause = pause
        self.error = error
        self.rng = np.random.default_rng(seed)
        self.hide = hide
        #: How often the reflection is looked at, in seconds: a fifth of a
        #: second with frames on their own, more with frames integrated.
        self.every = every
        self.t = 0.0
        self.mistake: "tuple[int, float] | None" = None  # (knob, factor) once
        self.turns_made = 0
        #: How many times a knob came to the end of its thread mid-turn.
        self.stops = 0
        self.last_turn: "tuple[int, float] | None" = None
        self.log: "list[str]" = []

    def see(self) -> None:
        found, x, y, score = self.platform.look()
        self.guide.see(self.t, found, x, y, score)
        self.t += self.every

    def wait(self, seconds: float) -> None:
        for _ in range(max(1, int(round(seconds / self.every)))):
            self.see()

    def turn(self, knob: int, turns: float, exactly: bool = False) -> None:
        """Turn *knob* by *turns*, in grips, pressing on the platform."""
        if self.mistake is not None and not exactly:
            knob, factor = self.mistake
            turns *= factor
            self.mistake = None
        actual = turns if exactly else turns * (1 + self.rng.normal(0, self.error))
        self.last_turn = (knob, actual)
        self.turns_made += 1
        self.log.append(f"turned knob {knob + 1} by {actual:+.3f}")
        self.wait(1.0)
        low, high = self.platform.limits[knob]
        stopped = False
        for grip in range(self.grips):
            angle = self.rng.uniform(0, 2 * math.pi)
            self.platform.push = 0.02 * np.array([math.cos(angle), math.sin(angle)])
            self.platform.hidden = self.hide and grip == 0
            steps = max(2, int(round(1.0 / self.every)))
            for _ in range(steps):
                wanted = self.platform.turned[knob] + actual / self.grips / steps
                if not low - 1e-9 <= wanted <= high + 1e-9:
                    stopped = True
                self.platform.turned[knob] = min(max(wanted, low), high)
                self.see()
            self.platform.push = np.zeros(2)
            self.platform.hidden = False
            if grip < self.grips - 1:
                self.wait(self.pause)
        if stopped and not exactly:
            # It would go no further: say so, as a person would.
            self.stops += 1
            self.log.append(f"knob {knob + 1} stopped at {self.platform.turned[knob]:+.3f}")
            self.guide.cannot_turn()

    def follow(self, most_turns: int = 30, most_seconds: float = 900.0) -> None:
        """Do whatever the guide asks until it says square, or for too long."""
        while self.t < most_seconds and self.turns_made < most_turns:
            step = self.guide.step
            if self.guide.lost and self.last_turn is not None:
                # Out of sight: turn back what was just turned, as a person
                # watching the screen would, until it shows again.
                knob, turned = self.last_turn
                self.last_turn = None
                self.turn(knob, -turned, exactly=True)
                self.wait(1.0)
                continue
            if step is None:
                if self.guide.phase in ("square", "stuck"):
                    phase = self.guide.phase
                    self.wait(5.0)
                    if self.guide.step is None and self.guide.phase == phase:
                        return
                self.see()
                continue
            self.turn(step.knob, step.turns)
            # Hands off until the guide has measured it and moved on.
            for _ in range(int(30 / self.every)):
                self.see()
                if self.guide.step is not step:
                    break
