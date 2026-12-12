"""Squaring the platform with a mirror: the lens's reflection, found and followed."""

from __future__ import annotations

import math

import numpy as np
import pytest
from PySide6.QtCore import QBuffer, QByteArray, QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from scanny.camera.nikon import CameraError, LiveViewFrame
from scanny.ui import main_window as mw
from scanny.ui.alignment import (
    Advice,
    FocusSearch,
    Result,
    Rings,
    Sighting,
    Steady,
    advise,
    find_rings,
)
from scanny.ui.orientation import Orientation

# -- pictures of a lens in a mirror ------------------------------------------

#: A lens front as a mirror shows it, from the outside in: the camera body
#: round it, the filter ring, the name ring with its lettering, the front
#: element's rim, the dark glass and the iris far inside. Radius as a share
#: of the reflection's size, and the level inside it.
_LENS = (
    (0.48, 50.0),
    (0.40, 205.0),
    (0.36, 35.0),
    (0.30, 90.0),
    (0.26, 25.0),
    (0.10, 70.0),
    (0.05, 15.0),
)


def _box(pixels: np.ndarray, radius: int) -> np.ndarray:
    """A box blur of *radius* each way, twice: near enough a defocused lens."""
    if radius <= 0:
        return pixels
    out = pixels.astype(np.float64)
    k = 2 * radius + 1
    for _ in range(2):
        summed = np.cumsum(np.pad(out, ((radius + 1, radius), (0, 0)), mode="edge"), axis=0)
        out = (summed[k:] - summed[:-k]) / k
        summed = np.cumsum(np.pad(out, ((0, 0), (radius + 1, radius)), mode="edge"), axis=1)
        out = (summed[:, k:] - summed[:, :-k]) / k
    return out


def _lens(
    width: int = 640,
    height: int = 424,
    cx: float = 320.0,
    cy: float = 212.0,
    size: float = 424.0,
    blur: int = 0,
    noise: float = 3.0,
    clutter: bool = True,
    seed: int = 1,
) -> np.ndarray:
    """A lens's reflection centred at (cx, cy) pixels, *size* across its body."""
    rng = np.random.default_rng(seed)
    sub = 3
    ys, xs = np.mgrid[0 : height * sub, 0 : width * sub]
    x = (xs + 0.5) / sub - 0.5
    y = (ys + 0.5) / sub - 0.5
    r = np.hypot(x - cx, y - cy)
    picture = np.full(r.shape, 170.0)
    if clutter:
        # The room round the camera, reflected too: blocks of light and dark.
        blocks = rng.normal(0, 30, (height // 8 + 2, width // 8 + 2))
        picture += np.kron(blocks, np.ones((8 * sub, 8 * sub)))[: height * sub, : width * sub]
    for share, level in _LENS:
        picture = np.where(r < share * size, level, picture)
    angle = np.arctan2(y - cy, x - cx)
    lettering = (
        (np.sin(angle * 60) > 0.6)
        & (r > 0.31 * size)
        & (r < 0.34 * size)
        & (np.sin(angle * 3) > -0.2)
    )
    picture = np.where(lettering, 160.0, picture)
    picture = picture.reshape(height, sub, width, sub).mean(axis=(1, 3))
    picture = _box(picture, blur) + rng.normal(0, noise, picture.shape)
    return np.clip(picture, 0, 255).astype(np.float32)


def _texture(width: int = 640, height: int = 424, seed: int = 2) -> np.ndarray:
    """Anything but a lens: soft texture, a straight edge and some blobs."""
    rng = np.random.default_rng(seed)
    field = _box(rng.normal(0, 1, (height, width)), 2) * 400 + 128
    field[:, width // 3 : width // 3 + 4] += 60
    field[height // 2 :, :] -= 30
    ys, xs = np.mgrid[0:height, 0:width]
    for _ in range(25):
        bx, by, br = rng.uniform(0, width), rng.uniform(0, height), rng.uniform(3, 30)
        field = np.where(np.hypot(xs - bx, ys - by) < br, rng.uniform(20, 230), field)
    return np.clip(field + rng.normal(0, 3, field.shape), 0, 255).astype(np.float32)


def _image(pixels: np.ndarray) -> QImage:
    height, width = pixels.shape
    grey = np.clip(pixels, 0, 255).astype(np.uint8)
    buffer = np.zeros((height, width, 4), np.uint8)
    for channel in range(3):
        buffer[:, :, channel] = grey
    buffer[:, :, 3] = 255
    return QImage(buffer.tobytes(), width, height, width * 4, QImage.Format.Format_RGB32).copy()


def _jpeg(pixels: np.ndarray, quality: int = 90) -> bytes:
    data = QByteArray()
    sink = QBuffer(data)
    sink.open(QBuffer.OpenModeFlag.WriteOnly)
    _image(pixels).save(sink, "JPG", quality)
    return bytes(data.data())


def _green(jpeg: bytes) -> np.ndarray:
    from scanny.ui.pixels import green

    return green(QImage.fromData(jpeg, "JPG"))


# -- finding the rings ---------------------------------------------------------


@pytest.mark.parametrize(
    "cx, cy",
    [(320.0, 212.0), (250.3, 180.7), (391.6, 240.2), (330.5, 199.5)],
)
def test_the_rings_centre_is_found_to_a_fraction_of_a_pixel(cx, cy):
    rings = find_rings(_lens(cx=cx, cy=cy))
    assert rings.found
    assert len(rings.radii) >= 4, "the lens has many rings, and most of them go round"
    assert rings.x == pytest.approx(cx, abs=0.35)
    assert rings.y == pytest.approx(cy, abs=0.35)


def test_the_radii_are_the_lens_s_own():
    rings = find_rings(_lens(cx=300.0, cy=200.0, clutter=False))
    for share in (0.48, 0.40, 0.26):
        assert min(abs(r - share * 424) for r in rings.radii) < 2.5


def test_a_reflection_far_off_centre_with_its_rings_off_the_picture_is_still_found():
    """The platform badly out: most of every ring runs off the edge."""
    rings = find_rings(_lens(cx=120.2, cy=330.4))
    assert rings.found
    assert rings.x == pytest.approx(120.2, abs=0.4)
    assert rings.y == pytest.approx(330.4, abs=0.4)


@pytest.mark.parametrize("size", [170.0, 680.0])
def test_small_and_large_reflections_are_both_found(size):
    """How big the lens looks depends on the lens and the working distance."""
    rings = find_rings(_lens(cx=340.4, cy=190.8, size=size))
    assert rings.found
    assert (rings.x, rings.y) == pytest.approx((340.4, 190.8), abs=0.5)


def test_soft_rings_are_found_and_put_as_exactly_as_sharp_ones():
    """Blur is the same all the way round, so it moves no centre."""
    for blur in (2, 6, 12):
        rings = find_rings(_lens(cx=330.6, cy=220.1, blur=blur, seed=blur))
        assert rings.found, f"blur {blur}"
        assert (rings.x, rings.y) == pytest.approx((330.6, 220.1), abs=0.4)


def test_the_score_falls_as_the_rings_go_soft():
    """What the focus search climbs: sharper rings, more of it."""
    scores = [
        find_rings(_lens(cx=310.0, cy=205.0, blur=blur, seed=4)).score
        for blur in (0, 1, 3, 6, 12, 24)
    ]
    assert all(a > b for a, b in zip(scores, scores[1:])), scores


def test_grain_moves_neither_the_centre_nor_much_of_the_score():
    """Grain is as much across a radius as along it, so the difference drops it."""
    quiet = find_rings(_lens(cx=310.4, cy=205.9, noise=1.0, seed=5))
    grainy = find_rings(_lens(cx=310.4, cy=205.9, noise=12.0, seed=5))
    assert grainy.found
    assert (grainy.x, grainy.y) == pytest.approx((310.4, 205.9), abs=0.4)
    assert grainy.score == pytest.approx(quiet.score, rel=0.1)


@pytest.mark.parametrize("seed", range(5))
def test_a_picture_with_no_lens_in_it_has_no_rings(seed):
    """Texture, straight edges and round blobs: a blob is one ring, not two."""
    assert not find_rings(_texture(seed=seed)).found


def test_a_lone_disc_is_not_concentric_rings():
    ys, xs = np.mgrid[0:424, 0:640]
    disc = np.where(np.hypot(xs - 300, ys - 200) < 90, 40.0, 180.0).astype(np.float32)
    assert not find_rings(disc).found


def test_through_live_view_s_jpeg_the_answer_is_the_same():
    pixels = _lens(cx=301.3, cy=209.6, seed=6)
    rings = find_rings(_green(_jpeg(pixels, 80)))
    assert rings.found
    assert (rings.x, rings.y) == pytest.approx((301.3, 209.6), abs=0.4)


def test_the_answer_is_in_the_pixels_of_the_picture_given():
    """Analysed smaller or not, a 320-wide picture is answered in its own pixels."""
    rings = find_rings(_lens(width=320, height=212, cx=150.4, cy=101.2, size=212.0))
    assert rings.found
    assert (rings.x, rings.y) == pytest.approx((150.4, 101.2), abs=0.4)
    assert max(rings.radii) < 212


def test_starting_from_the_last_centre_gives_the_same_answer():
    pixels = _lens(cx=300.3, cy=190.7, seed=7)
    afresh = find_rings(pixels)
    for off in (0.0, 6.0, 30.0):
        followed = find_rings(pixels, near=(300.3 + off, 190.7 - off))
        assert followed.found
        assert (followed.x, followed.y) == pytest.approx((afresh.x, afresh.y), abs=0.3)


def test_a_last_centre_with_nothing_round_it_is_not_held_on_to():
    """The reflection jumped -- the platform was knocked -- and is looked for afresh."""
    rings = find_rings(_lens(cx=420.0, cy=150.0, seed=8), near=(150.0, 330.0))
    assert rings.found
    assert (rings.x, rings.y) == pytest.approx((420.0, 150.0), abs=0.4)


def _barrel(cx: float = 330.0, cy: float = 211.0, seed: int = 1) -> np.ndarray:
    """A lens front lit from the left, as a real one on a copy stand is.

    The far side of every ring is a thirtieth as bright as the near side,
    and the barrel between the rings is ribbed and grainy -- grain that is
    lit with the rest, so it is strongest where the rings are.
    """
    rng = np.random.default_rng(seed)
    ys, xs = np.mgrid[0:424, 0:640].astype(np.float64)
    r = np.hypot(xs - cx, ys - cy)
    light = 0.03 + 0.97 * (0.5 - 0.5 * np.cos(np.arctan2(ys - cy, xs - cx)))

    def edge(radius: float, step: float) -> np.ndarray:
        return step / (1 + np.exp(-(r - radius) / 1.2))

    rings = (
        edge(167, 25) - edge(175, 10) + edge(192, 18)
        - edge(199, 12) + edge(205, 10) + edge(217, 15)
    )
    ribs = ((r > 175) & (r < 240)) * 4 * np.sin(2 * np.pi * r / 3.3)
    picture = 8.0 + light * (rings + ribs + 8.0 * rng.normal(0, 1, r.shape))
    return np.clip(picture + rng.normal(0, 1.0, r.shape), 0, 255).astype(np.float32)


@pytest.mark.parametrize("off", [0.0, 6.0, 12.0])
def test_a_lens_lit_from_one_side_is_followed_to_its_own_centre(off):
    """Not to one held a few pixels out, with only one side of its rings.

    On a real lens the rings were drawn ten pixels left of the real ones --
    touching them on the left, inside them everywhere else -- and inside
    the tolerance, so the platform was called square when it was not.
    """
    near = (330.0 - off, 211.0)
    for seed in range(4):
        rings = find_rings(_green(_jpeg(_barrel(seed=seed), 75)), near=near)
        assert rings.found, f"look {seed}"
        assert len(rings.radii) >= 5, "every ring goes round about the right centre"
        near = (rings.x, rings.y)
    assert near == pytest.approx((330.0, 211.0), abs=0.4)


def test_a_still_lens_followed_look_after_look_holds_still():
    """Fresh grain in every look, and the centre stays put to a fraction of a pixel."""
    near, seen = (330.0, 211.0), []
    for seed in range(6):
        rings = find_rings(_green(_jpeg(_barrel(seed=10 + seed), 75)), near=near)
        near = (rings.x, rings.y)
        seen.append(near)
    xs, ys = zip(*seen)
    assert max(xs) - min(xs) < 0.5 and max(ys) - min(ys) < 0.5, seen


@pytest.mark.parametrize("step", [0.5, 3.0])
def test_a_lens_lit_from_one_side_is_followed_as_it_moves(step):
    """A knob being turned: the centre goes with the rings, look by look.

    Lit from one side, the lit side of every ring lines up nearly as well
    from where the centre was as from where it is now, and the centre
    stayed behind: the rings were drawn where the reflection had been
    before the platform was tilted, touching the real ones on one side.
    """
    near = (330.0, 211.0)
    for look in range(1, 13):
        cx = 330.0 + step * look
        rings = find_rings(_green(_jpeg(_barrel(cx=cx, seed=look), 75)), near=near)
        assert rings.found
        assert (rings.x, rings.y) == pytest.approx((cx, 211.0), abs=0.4), f"look {look}"
        near = (rings.x, rings.y)


def test_a_blank_picture_says_nothing_and_does_not_fail():
    for pixels in (np.zeros((424, 640), np.float32), np.full((424, 640), 128.0, np.float32)):
        assert not find_rings(pixels).found
    assert not find_rings(np.zeros((4, 4), np.float32)).found


# -- walking focus to them -----------------------------------------------------


class _Lens:
    """A lens with ends to its travel and play in its gearing.

    The rings read sharpest at *peak* and fall away either side; with no
    rings found further off than *seen* steps. The optics are carried between
    two faces of the driver, *play* apart, so the first steps after a
    reversal move nothing.
    """

    def __init__(self, start, peak, low=0, high=6000, play=40, width=400.0,
                 seen=1500.0, noise=0.02, seed=0):
        self.position = float(start)
        self.optics = float(start)
        self.low, self.high = low, high
        self.play, self.peak, self.width, self.seen = play, peak, width, seen
        self.rng = np.random.default_rng(seed)
        self.looks: "list[float]" = []
        self.visited: "list[float]" = []

    def drive(self, steps: int) -> bool:
        if steps == 0:
            return True
        if (steps < 0 and self.position <= self.low) or (steps > 0 and self.position >= self.high):
            return False
        self.position = min(max(self.position + steps, self.low), self.high)
        self.optics = min(max(self.optics, self.position - self.play), self.position)
        self.visited.append(self.position)
        return True

    def look(self) -> Result:
        self.looks.append(self.optics)
        away = (self.optics - self.peak) / self.width
        score = 10.0 / (1.0 + away * away) * (1.0 + self.rng.normal(0, 0.02))
        return Result(True, score, abs(self.optics - self.peak) < self.seen)


def _search(lens: _Lens, sweep=None) -> FocusSearch:
    search = FocusSearch(1000, 250, 50, sweep=sweep)
    move = search.move
    for _ in range(400):
        if move is None:
            break
        moved = lens.drive(move.steps)
        move = search.answer(lens.look() if move.look and moved else Result(moved))
    assert search.move is None, "the search has to end by itself"
    return search


@pytest.mark.parametrize(
    "start, peak",
    [(1500, 4200), (5000, 4200), (1500, 900), (300, 5800), (5900, 150), (2000, 2600)],
)
@pytest.mark.parametrize("play", [0, 40, 120])
def test_focus_is_walked_to_the_sharpest_rings_from_wherever_it_starts(start, peak, play):
    lens = _Lens(start, peak, play=play)
    search = _search(lens)
    assert search.found
    assert abs(lens.optics - peak) <= 60, (
        f"left at {lens.optics:.0f} against a peak at {peak}"
    )
    assert search.probes < 60


def test_rings_already_in_sight_are_closed_in_on_without_a_sweep():
    """No trip to the ends of the travel when the reflection is there to see."""
    lens = _Lens(3900, 4200, play=40)
    search = _search(lens)
    assert abs(lens.optics - 4200) <= 60
    assert min(lens.visited) > 2500 and max(lens.visited) < 5500
    assert search.probes < 40


def test_focusing_again_sweeps_the_travel_even_with_rings_in_sight():
    lens = _Lens(3900, 1200, play=40, seen=4000)
    search = _search(lens, sweep=True)
    assert abs(lens.optics - 1200) <= 60, "a better focus elsewhere is found"
    assert search.found


def test_every_reading_closing_in_is_taken_on_the_way_up():
    """The gearing loaded the same way for every reading that is compared."""
    lens = _Lens(1500, 4200, play=80)
    readings: "list[tuple[float, float]]" = []
    search = FocusSearch(1000, 250, 50)
    move = search.move
    while move is not None:
        before = lens.position
        moved = lens.drive(move.steps)
        if move.look and moved:
            readings.append((before, lens.position))
        move = search.answer(lens.look() if move.look and moved else Result(moved))
    fine = [after - before for before, after in readings if abs(after - before) <= 300]
    assert fine and all(step >= 0 for step in fine)


def test_no_rings_anywhere_still_ends_and_says_so():
    lens = _Lens(3000, 4200, seen=0.0)
    search = _search(lens)
    assert not search.found
    assert search.probes < 80


# -- where it is, and what to do ---------------------------------------------


def _frame(crop=(3008, 2008, 6016, 4016), width=640, height=424, jpeg=b"") -> LiveViewFrame:
    cx, cy, w, h = crop
    return LiveViewFrame(
        jpeg=jpeg, width=width, height=height, image_width=6016, image_height=4016,
        crop_width=w, crop_height=h, crop_center_x=cx, crop_center_y=cy,
        af_width=324, af_height=270, af_x=cx, af_y=cy,
    )


def test_a_sighting_on_the_whole_frame_is_where_the_picture_put_it():
    rings = Rings(319.5, 211.5, (106.0, 212.0), 5.0)
    seen = Sighting.of(rings, _frame(), 640, 424)
    assert (seen.x, seen.y) == pytest.approx((0.5, 0.5))
    assert seen.distance == pytest.approx(0.0, abs=1e-9)
    # Radii come out as shares of the frame's height.
    assert seen.radii == pytest.approx((0.25 * 6016 / 4016 * 424 / 640, 0.5 * 6016 / 4016 * 424 / 640), rel=1e-6)


def test_a_sighting_on_a_magnified_view_is_still_a_place_on_the_sensor():
    """The middle of a quarter-size view centred a quarter of the way across."""
    magnified = _frame(crop=(1504, 1004, 1504, 1004))
    seen = Sighting.of(Rings(319.5, 211.5, (64.0, 96.0), 1.0), magnified, 640, 424)
    assert (seen.x, seen.y) == pytest.approx((0.25, 0.25))
    # A quarter of the frame across the picture, so a quarter the share.
    whole = Sighting.of(Rings(319.5, 211.5, (64.0, 96.0), 1.0), _frame(), 640, 424)
    assert seen.radii[0] == pytest.approx(whole.radii[0] / 4)


def test_the_offset_is_measured_in_shares_of_the_height_both_ways():
    seen = Sighting(True, 0.51, 0.49, (0.1, 0.2), 1.5)
    across, down = seen.offset
    assert across == pytest.approx(0.015)
    assert down == pytest.approx(-0.01)


def test_within_the_tolerance_it_is_square():
    advice = advise(Sighting(True, 0.501, 0.4995, (0.1, 0.2), 1.5), 0.005)
    assert advice.aligned
    assert "Square" in advice.headline
    assert advice.towards is None


def test_off_centre_it_says_which_sides_to_lower():
    """The reflection slides towards the higher side, so that side is lowered."""
    advice = advise(Sighting(True, 0.53, 0.48, (0.1, 0.2), 1.5), 0.005)
    assert not advice.aligned
    assert "4.9% off centre" == advice.headline
    assert "right of and 2.0% above" in advice.action
    assert "Lower the platform's sides at the right and the top" in advice.action
    assert "raise the ones at the left and the bottom" in advice.action
    # The way it has to go: left and down.
    assert advice.towards[0] < 0 < advice.towards[1]


def test_a_small_part_of_the_offset_is_not_worth_a_word():
    advice = advise(Sighting(True, 0.51, 0.501, (0.1, 0.2), 1.5), 0.005)
    assert "the side at" not in advice.action
    assert "Lower the platform's side at the right of the picture" in advice.action
    assert "top" not in advice.action and "bottom" not in advice.action


@pytest.mark.parametrize(
    "orientation, lower",
    [
        (Orientation(), "right"),
        (Orientation(mirrored=True), "left"),
        (Orientation(turns=1), "bottom"),
        (Orientation(turns=3), "top"),
        (Orientation(turns=2), "left"),
    ],
)
def test_the_sides_are_the_ones_the_picture_on_screen_shows(orientation, lower):
    """Right of centre on the sensor is wherever the view has put it."""
    advice = advise(Sighting(True, 0.52, 0.5, (0.1, 0.2), 1.5), 0.005, orientation)
    assert f"Lower the platform's side at the {lower} of the picture" in advice.action


def test_no_rings_says_what_to_look_for():
    advice = advise(Sighting(False, 0.3, 0.3, (), 1.5), 0.005)
    assert not advice.aligned and advice.headline == "No reflection found"
    assert advise(None, 0.005) == Advice(False, "", "")


# -- holding what is drawn steady ----------------------------------------------


def _wobbling(count, *, x=0.55, y=0.45, seed=4, start=0.0, every=0.2):
    """Looks at a still reflection the way live view gave them: the centre
    wobbling a little, and hopping 1.7 pixels of 424 whenever the faint
    inner ring was missed, with every radius a little bigger then."""
    rng = np.random.default_rng(seed)
    looks = []
    for n in range(count):
        missed = rng.random() < 0.25
        hop = 0.004 if missed else 0.0
        radii = (0.118, 0.283, 0.349, 0.648, 0.679, 0.728)
        if missed:
            radii = tuple(r + hop for r in radii[1:])
        looks.append(
            (
                start + n * every,
                Sighting(
                    True,
                    x + (hop + rng.normal(0, 0.0007)) / 1.5,
                    y + rng.normal(0, 0.0007),
                    radii,
                    1.5,
                    33.0,
                ),
            )
        )
    return looks


def test_a_still_reflection_is_drawn_still_with_the_same_rings():
    steady = Steady()
    drawn = [steady.add(t, look) for t, look in _wobbling(40)]
    settled = drawn[10:]
    steps = [
        math.hypot((a.x - b.x) * 1.5, a.y - b.y) for a, b in zip(settled, settled[1:])
    ]
    raw = [look for _, look in _wobbling(40)][10:]
    raw_steps = [math.hypot((a.x - b.x) * 1.5, a.y - b.y) for a, b in zip(raw, raw[1:])]
    assert max(steps) < 0.0005 < max(raw_steps)
    # Every ring, the faint one too, all the while.
    assert {len(look.radii) for look in settled} == {6}


def test_a_reflection_that_moves_is_drawn_where_it_went_at_once():
    steady = Steady()
    for t, look in _wobbling(15):
        steady.add(t, look)
    moved = Sighting(True, 0.55 + 0.012 / 1.5, 0.45, (0.3, 0.6), 1.5, 33.0)
    # One look out could be just that; the next one there says it moved.
    held = steady.add(3.0, moved)
    assert abs(held.x - 0.55) < 0.002
    again = steady.add(3.2, moved)
    assert again.x == pytest.approx(moved.x) and again.radii == pytest.approx(moved.radii)


def test_one_stray_look_does_not_throw_away_the_rest():
    steady = Steady()
    looks = _wobbling(20)
    for t, look in looks[:15]:
        before = steady.add(t, look)
    stray = Sighting(True, 0.55 + 0.008 / 1.5, 0.45, (0.3, 0.6), 1.5, 33.0)
    steady.add(3.0, stray)
    after = steady.add(*looks[16])
    assert math.hypot((after.x - before.x) * 1.5, after.y - before.y) < 0.0005


def test_a_reflection_creeping_slowly_is_followed_within_a_second():
    steady = Steady()
    for t, look in _wobbling(15):
        steady.add(t, look)
    # Creeping down at half a per cent of the height a second.
    drawn = None
    for n in range(10):
        t = 3.0 + 0.2 * n
        drawn = steady.add(t, Sighting(True, 0.55, 0.45 + 0.005 * (t - 2.8), (0.3, 0.6), 1.5))
    assert drawn is not None
    assert abs(drawn.y - (0.45 + 0.005 * (4.8 - 2.8))) < 0.004


def test_a_look_without_rings_draws_none_and_forgets_nothing():
    steady = Steady()
    looks = _wobbling(20)
    for t, look in looks[:15]:
        steady.add(t, look)
    before = steady.add(*looks[15])
    hidden = Sighting(False, 0.2, 0.7, (), 1.5)
    assert steady.add(3.2, hidden) is hidden
    after = steady.add(3.4, looks[16][1])
    assert math.hypot((after.x - before.x) * 1.5, after.y - before.y) < 0.0005
    steady.reset()
    assert steady.add(4.0, looks[17][1]) == looks[17][1]


# -- the whole thing, through the worker -------------------------------------

WIDE, TALL = 320, 212
FRAME = (6016, 4016)


class _MirrorRig:
    """A body over a mirror on a tiltable platform.

    The lens's reflection sits where the platform's tilt puts it, and is as
    soft as the optics are far from its focus -- which is a long way from the
    film's. The lens has ends to its travel and play in its gearing, live
    view runs a frame behind it, and the body can end live view by itself.
    """

    live_view_active = True
    exposure_preview = True

    def __init__(self, start=1500, peak=4300, centre=(0.53, 0.46), play=40,
                 soft=0.012, noise=1.5, high=6000):
        self.position = float(start)
        self.optics = float(start)
        self.peak = peak
        self.centre = centre
        self.play = play
        self.soft = soft
        self.noise = noise
        self.low, self.high = 0, high
        self.zoom = 0
        self.zooms: "list[int]" = []
        self.af = (FRAME[0] // 2, FRAME[1] // 2)
        self._shown = [self.optics, self.optics]
        self._rng = np.random.default_rng(11)
        self._cache: "dict[tuple, np.ndarray]" = {}
        self.ends_after: "int | None" = None
        self.ended = False
        self.restarts = 0
        self.drives = 0

    def _in_live_view(self, what: str) -> None:
        if self.ended:
            raise CameraError(f"{what} can only be done in live view")

    def drive_focus(self, steps: int) -> bool:
        self._in_live_view("drive focus")
        if (steps < 0 and self.position <= self.low) or (steps > 0 and self.position >= self.high):
            return False
        self.drives += 1
        self.position = min(max(self.position + int(steps), self.low), self.high)
        self.optics = min(max(self.optics, self.position - self.play), self.position)
        return True

    def set_zoom_level(self, level: int) -> None:
        self._in_live_view("zoom")
        self.zoom = int(level)
        self.zooms.append(int(level))

    def zoom_level(self) -> int:
        return self.zoom

    def set_af_area(self, x: int, y: int) -> None:
        self._in_live_view("move the focus point")
        self.af = (int(x), int(y))

    def autofocus(self, timeout: float = 8.0) -> bool:
        self._in_live_view("autofocus")
        return True

    def stop_live_view(self) -> None:
        self.live_view_active = False

    def restart_live_view(self) -> None:
        self.restarts += 1
        self.ended = False
        self.live_view_active = True
        self.zoom = 0

    def set_exposure_preview(self, enabled: bool) -> None:
        self.exposure_preview = enabled

    def live_view_frame(self) -> LiveViewFrame:
        if self.ends_after is not None:
            self.ends_after -= 1
            if self.ends_after <= 0:
                self.ended, self.ends_after = True, None
        if self.ended:
            raise CameraError("live view has ended")
        self._shown.append(self.optics)
        optics = self._shown[-2]
        magnification = {0: 1.0, 2: 2.35, 3: 3.13, 4: 4.7, 5: 6.27, 6: 9.4, 7: 18.8}[self.zoom]
        w, h = int(FRAME[0] / magnification), int(FRAME[1] / magnification)
        cx = min(max(self.af[0], w // 2), FRAME[0] - w // 2) if self.zoom else FRAME[0] // 2
        cy = min(max(self.af[1], h // 2), FRAME[1] - h // 2) if self.zoom else FRAME[1] // 2
        pixels = self.picture(optics) + self._rng.normal(0, self.noise, (TALL, WIDE))
        return LiveViewFrame(
            jpeg=_jpeg(pixels), width=WIDE, height=TALL, image_width=FRAME[0],
            image_height=FRAME[1], crop_width=w, crop_height=h, crop_center_x=cx,
            crop_center_y=cy, af_width=324, af_height=270, af_x=self.af[0], af_y=self.af[1],
        )

    def picture(self, optics: float) -> np.ndarray:
        """The reflection, softened by how far the optics are from its focus."""
        blur = min(int(round(self.soft * abs(optics - self.peak))), 40)
        key = (self.centre, blur)
        if key not in self._cache:
            sharp = self._cache.get((self.centre, -1))
            if sharp is None:
                sharp = _lens(WIDE, TALL, self.centre[0] * WIDE - 0.5,
                              self.centre[1] * TALL - 0.5, size=TALL * 0.9, noise=0.0)
                self._cache[(self.centre, -1)] = sharp
            self._cache[key] = _box(sharp, blur)
        return self._cache[key]


@pytest.fixture
def worker():
    from scanny.ui.worker import CameraWorker

    return CameraWorker()


def _aligned(worker, rig, *, limit: int = 3000):
    """Start an alignment and grab until its focus search is done."""
    worker._camera = rig
    for _ in range(3):
        worker._grab()
    seen: "list[Sighting | None]" = []
    running: "list[bool]" = []
    worker.alignmentSeen.connect(seen.append)
    worker.alignmentChanged.connect(running.append)
    worker.start_alignment(1000, 250, 50)
    for _ in range(limit):
        if worker._alignment is None or worker._alignment.search is None:
            break
        worker._grab()
    return seen, running


def test_an_alignment_focuses_on_the_reflection_and_finds_its_centre(worker):
    rig = _MirrorRig(start=1500, peak=4300, centre=(0.53, 0.46))
    seen, running = _aligned(worker, rig)
    assert running == [True]
    assert worker._alignment is not None and worker._alignment.search is None
    assert abs(rig.optics - 4300) <= 100, f"focus left at {rig.optics:.0f}"
    last = [one for one in seen if one is not None][-1]
    assert last.found
    assert (last.x, last.y) == pytest.approx((0.53, 0.46), abs=0.002)
    # Far from square, and the advice says the reflection is right and above.
    advice = advise(last, 0.005)
    assert not advice.aligned
    assert "right" in advice.action and "above" in advice.action


def test_once_focused_it_follows_the_reflection_as_the_platform_is_tilted(worker):
    rig = _MirrorRig(start=4200, peak=4300, centre=(0.53, 0.46))
    seen, _running = _aligned(worker, rig)
    drives = rig.drives
    rig.centre = (0.5005, 0.4998)
    for _ in range(60):
        worker._grab()
    import time

    time.sleep(0.25)
    for _ in range(10):
        worker._grab()
    last = seen[-1]
    assert last is not None and last.found
    assert (last.x, last.y) == pytest.approx((0.5005, 0.4998), abs=0.002)
    assert advise(last, 0.005).aligned
    assert rig.drives == drives, "following moves no focus"


def test_an_alignment_starts_at_the_whole_frame(worker):
    rig = _MirrorRig(start=4200)
    rig.zoom = 6
    worker._camera = rig
    worker._zoom_level = 6
    worker._grab()
    worker.start_alignment(1000, 250, 50)
    assert rig.zoom == 0 and worker._zoom_level == 0


def test_taking_the_focus_by_hand_stops_the_search_but_not_the_following(worker):
    rig = _MirrorRig(start=1500)
    worker._camera = rig
    worker._grab()
    worker.start_alignment(1000, 250, 50)
    for _ in range(3):
        worker._grab()
    worker.drive_focus(100)
    assert worker._alignment is not None, "still following the rings"
    assert worker._alignment.search is None, "but no longer focusing"


def test_focusing_again_runs_a_whole_new_search(worker):
    rig = _MirrorRig(start=4250)
    _aligned(worker, rig)
    worker.refocus_alignment()
    assert worker._alignment.search is not None
    for _ in range(3000):
        if worker._alignment.search is None:
            break
        worker._grab()
    assert worker._alignment.search is None
    assert abs(rig.optics - 4300) <= 100


def test_stopping_says_so_and_clears_the_marks(worker):
    rig = _MirrorRig(start=4200)
    seen, running = _aligned(worker, rig)
    worker.stop_alignment()
    assert worker._alignment is None
    assert running == [True, False]
    assert seen[-1] is None


def test_live_view_going_off_in_the_middle_of_the_search_is_got_over(worker):
    rig = _MirrorRig(start=1500, peak=4300)
    worker._camera = rig
    worker._grab()
    worker.start_alignment(1000, 250, 50)
    for _ in range(4):
        worker._grab()
    rig.ends_after = 3
    for _ in range(3000):
        if worker._alignment is None or worker._alignment.search is None:
            break
        worker._grab()
    assert rig.restarts >= 1
    assert worker._alignment is not None
    assert abs(rig.optics - 4300) <= 100


def test_a_fine_tune_or_a_calibration_takes_over_from_it(worker):
    rig = _MirrorRig(start=4200)
    _aligned(worker, rig)
    worker.set_sharpness(True)
    worker.fine_tune(6)
    assert worker._alignment is None


# -- the window's side -------------------------------------------------------


@pytest.fixture(scope="module")
def app():
    made = QApplication.instance() or QApplication([])
    QApplication.setOrganizationName("scanny-tests")
    QApplication.setApplicationName("scanny-tests")
    QSettings().clear()
    yield made
    QSettings().clear()


@pytest.fixture
def window(app, monkeypatch):
    monkeypatch.setattr(mw.MainWindow, "_start_worker", lambda self: None)
    QSettings().clear()
    made = mw.MainWindow()
    made.show()
    QApplication.processEvents()
    yield made
    made.hide()
    made.deleteLater()
    QApplication.processEvents()


def _show_a_frame(window) -> None:
    frame = _frame(jpeg=_jpeg(_lens(WIDE, TALL, 170.0, 98.0, size=190.0)), width=WIDE, height=TALL)
    window.view.show_frame(frame, QImage.fromData(frame.jpeg, "JPG"))
    window.view.resize(640, 424)
    window.view.repaint()


def test_starting_sends_the_three_coarsest_increments(window):
    asked = []
    window.requestAlignment.connect(lambda *steps: asked.append(steps))
    window._focus_steps["coarse"].setValue(1200)
    window._focus_steps["medium"].setValue(300)
    window._focus_steps["fine"].setValue(40)
    window.align_button.click()
    assert asked == [(1200, 300, 40)]


def test_while_running_the_button_stops_it(window):
    stopped = []
    window.requestAlignmentStop.connect(lambda: stopped.append(True))
    window._on_alignment_changed(True)
    assert window.align_button.text() == "Stop alignment"
    assert window.align_refocus_button.isEnabled()
    window.align_button.click()
    assert stopped == [True]
    window._on_alignment_changed(False)
    assert window.align_button.text() == "Align with a mirror"
    assert window.view.alignment is None


def test_square_shows_green_and_off_centre_says_what_to_do(window):
    _show_a_frame(window)
    window._on_alignment_changed(True)
    window._on_alignment_seen(Sighting(True, 0.52, 0.5, (0.2, 0.3), 1.5))
    assert "off centre" in window.align_result.text()
    assert "#e8962e" in window.align_result.styleSheet()
    assert "Lower the platform's side at the right" in window.align_action.text()
    marks = window.view.alignment
    assert marks is not None and not marks.aligned
    window.view.repaint()

    # Seen there twice: one look far from the rest could be just that one.
    for _ in range(2):
        window._on_alignment_seen(Sighting(True, 0.5008, 0.4996, (0.2, 0.3), 1.5))
    assert window.align_result.text().startswith("Square")
    assert "#2e9e4f" in window.align_result.styleSheet()
    assert window.view.alignment.aligned
    window.view.repaint()


def test_the_advice_follows_the_view_when_it_is_mirrored(window):
    window._on_alignment_changed(True)
    window._on_alignment_seen(Sighting(True, 0.52, 0.5, (0.2, 0.3), 1.5))
    assert "side at the right" in window.align_action.text()
    window._flip_view(False)
    assert "side at the left" in window.align_action.text()


def test_the_tolerance_decides_square_and_is_remembered(window):
    window._on_alignment_changed(True)
    window._on_alignment_seen(Sighting(True, 0.505, 0.5, (0.2, 0.3), 1.5))
    assert not window.view.alignment.aligned
    window.align_tolerance.setValue(1.0)
    assert window.view.alignment.aligned
    assert float(QSettings().value("alignment/tolerance")) == pytest.approx(1.0)


def test_while_focusing_the_badge_says_so(window):
    _show_a_frame(window)
    window._on_alignment_changed(True)
    window._on_alignment_progress("sweeping, one way: 3 looks")
    assert "Focusing on the reflection" in window.view.alignment.badge
    assert not window.align_refocus_button.isEnabled()
    assert "sweeping" in window.align_progress.text()
    window.view.repaint()
    window._on_alignment_progress("")
    assert window.align_refocus_button.isEnabled()


def test_the_marks_are_drawn_on_the_picture(window):
    """Painted for real: the rings and the arrow land on the pixels."""
    _show_a_frame(window)
    window._on_alignment_changed(True)
    window._on_alignment_seen(Sighting(True, 0.53, 0.46, (0.2, 0.3), 1.5))
    shown = window.view.grab().toImage()
    marked = window.view._on_sensor(0.53, 0.46)
    # Along the arm of the cross on the centre, the brightest of a few
    # pixels: the line is antialiased, so its edge pixels are half halo.
    arm = [
        shown.pixelColor(int(marked.x()) + dx, int(marked.y()) + dy)
        for dx in (3, 4, 5, 6)
        for dy in (-1, 0, 1)
    ]
    reddest = max(arm, key=lambda colour: colour.red() - colour.blue())
    assert reddest.red() > 200 and reddest.blue() < 120, "the orange cross on the centre"
