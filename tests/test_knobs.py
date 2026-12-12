"""Squaring the platform by its three knobs, one guided turn at a time."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from knob_rig import KNOB_MOVES, LOOK, Hand, Platform
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from scanny.ui import main_window as mw
from scanny.ui.alignment import Sighting
from scanny.ui.knobdial import FIND, TURN
from scanny.ui.knobs import KnobGuide, Knobs, Travel, Watch, describe_turns, quantise

KNOWN = Knobs(tuple(tuple(move) for move in KNOB_MOVES))


# -- telling a platform left alone from one being handled ----------------------


def _looks(watch: Watch, positions, *, start=0.0, seed=1, noise=(0.0025, 0.001), score=33.0):
    """Feed *watch* one look per position, LOOK apart; the time after."""
    rng = np.random.default_rng(seed)
    t = start
    for x, y in positions:
        watch.add(t, True, x + rng.normal(0, noise[0]), y + rng.normal(0, noise[1]),
                  score + rng.normal(0, 0.25))
        t += LOOK
    return t - LOOK


def test_a_reflection_left_alone_is_still_once_it_has_held_long_enough():
    watch = Watch()
    now = _looks(watch, [(0.07, -0.05)] * 10)
    assert watch.still(now) is None, "two seconds is not long enough"
    now = _looks(watch, [(0.07, -0.05)] * 10, start=now + LOOK)
    still = watch.still(now)
    assert still is not None
    assert (still.x, still.y) == pytest.approx((0.07, -0.05), abs=0.0012)


def test_a_knob_turned_slowly_is_not_still():
    """A third of a per cent a second, as a slow hand turns a real knob."""
    watch = Watch()
    now = _looks(watch, [(0.07, -0.05)] * 50)
    moving = [(0.07, -0.05 - 0.003 * LOOK * i) for i in range(40)]
    calls = 0
    rng = np.random.default_rng(4)
    for i, (x, y) in enumerate(moving):
        now += LOOK
        watch.add(now, True, x + rng.normal(0, 0.0025), y + rng.normal(0, 0.001), 33.0)
        if i >= 15 and watch.still(now) is not None:
            calls += 1
    assert calls == 0


def test_the_noise_is_each_axis_s_own_and_a_slow_move_does_not_raise_it():
    watch = Watch()
    now = _looks(watch, [(0.07, -0.05)] * 60, noise=(0.0025, 0.0008))
    across, down = watch.noise_xy
    assert across == pytest.approx(0.0025, rel=0.3)
    assert down == pytest.approx(0.0008, rel=0.3)
    _looks(watch, [(0.07, -0.05 - 0.002 * LOOK * i) for i in range(60)], start=now + LOOK,
           noise=(0.0025, 0.0008))
    assert watch.noise_xy[1] < 0.0012


def test_a_hand_over_the_mirror_is_not_taken_and_breaks_a_still_stretch():
    watch = Watch()
    now = _looks(watch, [(0.07, -0.05)] * 20)
    assert watch.still(now) is not None
    # Rings of the hand's own: found, somewhere else, and faint.
    assert not watch.add(now + LOOK, True, -0.6, 0.17, 0.0)
    assert not watch.add(now + 2 * LOOK, True, -0.6, 0.17, 12.0)
    assert watch.still(now + 2 * LOOK) is None
    now = _looks(watch, [(0.07, -0.05)] * 10, start=now + 3 * LOOK)
    assert watch.still(now) is None, "not until the stretch is all after it"
    now = _looks(watch, [(0.07, -0.05)] * 8, start=now + LOOK)
    assert watch.still(now) is not None


def test_a_jumpy_score_is_a_hand_near_the_mirror():
    watch = Watch()
    rng = np.random.default_rng(2)
    t = 0.0
    for i in range(30):
        watch.add(t, True, 0.07, -0.05, 33.0 + (6.0 if i % 3 == 0 else 0.0) + rng.normal(0, 0.2))
        t += LOOK
    assert watch.still(t - LOOK) is None


# -- what the knobs do ----------------------------------------------------------


def test_turns_are_said_the_way_a_hand_turns_them():
    assert quantise(0.07) == 0.0625
    assert quantise(0.2) == 0.25
    assert quantise(-1.31) == -1.25
    assert quantise(0.02) == 0.0
    assert describe_turns(0.5) == "½ turn clockwise (180°)"
    assert describe_turns(-1.25) == "1¼ turns anticlockwise"
    assert describe_turns(2.0) == "2 turns clockwise"
    assert describe_turns(1 / 16).startswith("1/16 turn clockwise")


def test_the_plan_turns_the_pair_needing_least_and_the_bigger_move_first():
    knobs = Knobs(((0.01, 0.0), (0.0, 0.01), (-0.01, -0.01)))
    # Right and a little down: knobs 1 and 2 would take four turns between
    # them, 2 and 3 five, and 1 and 3 three -- knob 1 back two, which moves
    # it the further, then knob 3 on one.
    knob, turns = knobs.plan((0.03, 0.01))
    assert (knob, turns) == (0, -2.0)
    # Square on knob 3's line: knob 3 alone.
    knob, turns = knobs.plan((0.02, 0.02))
    assert (knob, turns) == (2, 2.0)


def test_a_plan_follows_the_knob_it_names_to_the_centre():
    for start in ((0.075, -0.055), (-0.04, 0.09), (0.01, 0.002)):
        position = np.array(start)
        for _ in range(4):
            plan = KNOWN.plan(tuple(position))
            if plan is None:
                break
            knob, turns = plan
            position = position + np.array(KNOB_MOVES[knob]) * turns
        assert math.hypot(*position) < 0.002, start


def test_no_turn_a_hand_can_make_is_no_plan():
    assert KNOWN.plan((0.0002, 0.0001)) is None
    assert Knobs().plan((0.05, 0.0)) is None


def test_a_big_way_off_is_taken_a_few_turns_at_a_time():
    knob, turns = KNOWN.plan((0.5, 0.0))
    assert abs(turns) <= 4.0


def test_a_knob_at_its_end_is_made_up_for_by_the_other_two():
    knobs = Knobs(((0.01, 0.0), (0.0, 0.01), (-0.01, -0.01)))
    # Knob 1 goes no further anticlockwise, and the plan above wanted it back
    # two: knobs 2 and 3 on instead, two and three turns -- the same tilt,
    # with the platform higher at them rather than lower at knob 1.
    travel = Travel().stopped(0, -1.0)
    turns = knobs.turns_for((0.03, 0.01), travel)
    assert turns == pytest.approx((0.0, 2.0, 3.0), abs=1e-9)
    assert knobs.plan((0.03, 0.01), travel) == (2, 3.0)
    # Turned back one since: it goes a little short of the one again.
    travel = Travel(((math.inf, 1.0), (math.inf, math.inf), (math.inf, math.inf)))
    turns = knobs.turns_for((0.03, 0.01), travel)
    assert turns[0] == pytest.approx(-0.875)
    assert turns[1] - turns[0] == pytest.approx(2.0) and turns[2] - turns[0] == pytest.approx(3.0)
    # And knob 3 at its end the other way too: no way left to the left at
    # all, and the nearest is straight across from the centre -- knob 2
    # back one, all the way up.
    both = Travel().stopped(0, -1.0).stopped(2, 1.0)
    assert knobs.reachable((0.03, 0.01), both) == pytest.approx((0.03, 0.0), abs=1e-9)
    assert knobs.plan((0.03, 0.01), both) == (1, -1.0)
    # Square wants knob 1 three turns lower than knob 3 -- whatever the
    # platform's height -- and that is three turns past where they stop.
    assert knobs.shortfall((0.03, 0.01), both) == pytest.approx(3.0)
    assert knobs.shortfall((0.03, 0.01), travel) == pytest.approx(0.0)
    assert knobs.shortfall((0.03, 0.01)) == 0.0


def test_knobs_that_do_not_add_up_are_planned_with_as_if_they_did():
    # Knob 3 found at half what it does: the three are out by half of it.
    true = Knobs(((0.01, 0.0), (0.0, 0.01), (-0.01, -0.01)))
    found = Knobs(((0.01, 0.0), (0.0, 0.01), (-0.005, -0.005)))
    assert found.closure() > 0.3
    levelled = found.levelled()
    assert levelled.closure() == pytest.approx(0.0, abs=1e-12)
    # The big knobs take more of what is out, as their turns miscounted
    # would be out by more.
    # (Sizes squared 1, 1 and ½: knob 3 takes a fifth of the 0.5% out.)
    assert levelled.vectors[2] == pytest.approx((-0.006, -0.006), abs=1e-9)
    assert levelled.vectors[0] == pytest.approx((0.008, -0.002), abs=1e-9)
    # And raising the platform is one turn of each: a knob at its end is
    # made up for by turning the other two by as much as it would have gone
    # -- which tilts the real platform not at all, however the knobs were
    # found. Unlevelled, the mix was not one of each, and it did.
    travel = Travel().stopped(0, -1.0)
    free = np.array(found.turns_for((0.03, 0.01)))
    detour = np.array(found.turns_for((0.03, 0.01), travel)) - free
    assert detour == pytest.approx(np.full(3, detour[0]), abs=1e-9)
    assert abs(detour[0]) > 0.5
    real = np.array(true.vectors).T
    assert math.hypot(*(real @ detour)) < 1e-12


def test_learning_keeps_the_knobs_adding_up():
    knobs = KNOWN.levelled().learned(0, (0.015, -0.002), 0.5)
    assert knobs.closure() == pytest.approx(0.0, abs=1e-12)
    # Knob 1 took most of it.
    assert knobs.vectors[0][0] > KNOWN.levelled().vectors[0][0] + 0.001


def test_travel_is_counted_from_where_a_knob_stopped():
    travel = Travel()
    assert not travel.limited and travel.ends() == []
    assert travel.turned(1, 3.0) == travel, "endless either way until a knob stops"
    # Stopped clockwise two thirds of the way through one and a half turns.
    travel = travel.stopped(1, 1.0, 1.0)
    assert travel.limited and travel.ends() == [(1, 1.0)]
    assert travel.allowed(1) == (0.0, math.inf)
    # Turned back half a turn: three eighths of it can be asked for again.
    travel = travel.turned(1, -0.5)
    assert travel.room[1] == (0.5, math.inf)
    assert travel.allowed(1) == (0.375, math.inf)
    assert travel.ends() == []


def test_the_knobs_are_kept_and_anything_unreadable_is_not_known():
    knobs = Knobs(((0.01, -0.002), None, (-0.015, 0.02)), identify_turns=0.5)
    assert Knobs.from_dict(json.loads(json.dumps(knobs.to_dict()))) == knobs
    assert Knobs.from_dict("rubbish") == Knobs()
    assert Knobs.from_dict({"vectors": [["a", 1], None]}).found == 0
    assert Knobs.from_dict({"vectors": [], "identify_turns": -3}).identify_turns == 1.0


def test_three_posts_of_one_platform_add_up_to_nothing():
    assert KNOWN.closure() < 0.1
    assert Knobs(((0.01, 0.0), (0.01, 0.0), (0.0, 0.01))).closure() > 1.0
    assert Knobs().closure() is None


# -- the guide against a made-up platform -----------------------------------------


def _guided(platform: Platform, knobs: "Knobs | None" = None, **hand) -> "tuple[KnobGuide, Hand]":
    guide = KnobGuide(knobs, tolerance=0.005)
    person = Hand(platform, guide, **hand)
    return guide, person


@pytest.mark.parametrize("seed", range(4))
def test_from_nothing_known_it_finds_the_knobs_then_squares_the_platform(seed):
    platform = Platform(seed=seed)
    guide, person = _guided(platform, seed=seed + 10)
    person.follow()
    assert guide.phase == "square"
    assert math.hypot(*platform.offset) <= 0.005 * 1.25
    found = [text for kind, text in guide.news if kind == "found"]
    assert len(found) == 3
    assert person.turns_made <= 9
    # And what it learned of each knob is near enough what it does.
    for learned, true in zip(guide.knobs.vectors, KNOB_MOVES):
        error = math.hypot(learned[0] - true[0], learned[1] - true[1])
        assert error < 0.35 * math.hypot(*true)


def test_with_the_knobs_known_it_goes_straight_to_turning_them():
    platform = Platform(seed=2)
    guide, person = _guided(platform, KNOWN, seed=7)
    person.follow()
    assert guide.phase == "square"
    assert not [kind for kind, _ in guide.news if kind == "found"]
    assert person.turns_made <= 4


def test_nothing_is_measured_until_the_platform_has_been_touched():
    platform = Platform(seed=2)
    guide, person = _guided(platform, KNOWN, seed=7)
    person.wait(4.0)
    step = guide.step
    assert step is not None and step.purpose == "correct"
    person.wait(30.0)
    assert guide.step is step
    assert guide.turns_measured == 0


def test_a_platform_turned_round_under_the_camera_has_its_knobs_found_again():
    platform = Platform(seed=1)
    platform.rotate(90)
    guide, person = _guided(platform, KNOWN, seed=2)
    person.follow(most_turns=1)
    assert guide.phase == "identifying"
    assert guide.can_carry_on
    assert "wrong way" in " ".join(text for _kind, text in guide.news)
    person.follow()
    assert guide.phase == "square"
    assert not guide.can_carry_on, "found again in full: nothing to go back to"
    assert math.hypot(*platform.offset) <= 0.005 * 1.25


def test_a_wrong_knob_turned_can_be_carried_on_from():
    platform = Platform(seed=1)
    guide, person = _guided(platform, KNOWN, seed=2)
    person.wait(4.0)
    asked = guide.step
    person.mistake = ((asked.knob + 1) % 3, 1.0)
    person.follow(most_turns=1)
    assert guide.phase == "identifying" and guide.can_carry_on
    assert "Carry on" in guide.notice
    guide.carry_on()
    assert guide.knobs == KNOWN and not guide.notice
    person.follow()
    assert guide.phase == "square"
    assert not [kind for kind, _ in guide.news if kind == "found"]


def test_a_turn_in_three_grips_with_pauses_is_measured_whole():
    platform = Platform(seed=4)
    guide, person = _guided(platform, seed=4, grips=3, pause=4.0, hide=True, error=0.0)
    person.follow()
    assert guide.phase == "square"
    for learned, true in zip(guide.knobs.vectors, KNOB_MOVES):
        assert math.hypot(*learned) == pytest.approx(math.hypot(*true), rel=0.15)


def test_a_turn_that_loses_the_reflection_is_withdrawn_and_found_again_with_less():
    platform = Platform(start=(0.25, 0.0), moves=[(0.06, 0.0), (0.0, 0.05), (-0.05, -0.05)],
                        seed=4)
    guide, person = _guided(platform, seed=4, error=0.0)
    person.wait(4.0)
    assert guide.step.turns == 1.0
    person.turn(guide.step.knob, guide.step.turns)
    person.wait(6.0)
    assert guide.lost and guide.step is None, "not asked for again while it is lost"
    assert "back anticlockwise" in guide.detail
    person.follow()
    assert guide.phase == "square"
    notes = " ".join(text for _kind, text in guide.news)
    assert "out of sight; finding it again with ½ turn" in notes


def test_done_measures_a_turn_too_small_to_be_seen_happening():
    platform = Platform(seed=3)
    guide, person = _guided(platform, KNOWN, seed=3)
    person.wait(4.0)
    step = guide.step
    # A turn so gentle that it neither pushes the platform nor shows moving.
    platform.turned[step.knob] += step.turns
    person.wait(4.0)
    if guide.step is step:
        guide.done()
        person.wait(4.0)
    assert guide.step is not step
    assert guide.turns_measured == 1


def test_square_stays_square_until_the_platform_is_knocked():
    platform = Platform(seed=5, start=(0.001, -0.001))
    guide, person = _guided(platform, KNOWN, seed=5)
    person.wait(5.0)
    assert guide.phase == "square" and guide.step is None
    person.wait(20.0)
    assert guide.step is None
    platform.start = platform.start + np.array([0.02, 0.0])
    person.wait(5.0)
    assert guide.step is not None and guide.phase == "guiding"


def test_while_a_turn_is_measured_it_says_how_long_it_has_held_still():
    platform = Platform(seed=6)
    guide, person = _guided(platform, seed=6)
    person.wait(4.0)
    step = guide.step
    assert step.purpose == "identify" and guide.target is None
    person.turn(step.knob, step.turns)
    person.wait(4.5)
    assert guide.measuring
    assert 0.5 < guide.held < guide.patience
    assert guide.step is step, "a knob being found waits the whole while"
    # And the turn is still said, for whoever looks up mid-turn to see how far.
    assert guide.headline == step.shown
    assert guide.detail.startswith("Turning.")


# -- knobs at the ends of their threads ----------------------------------------------

INF = math.inf


@pytest.mark.parametrize("seed", range(3))
def test_a_knob_that_will_not_turn_as_far_as_asked_is_made_up_for(seed):
    # Squaring wants knob 3 on two and a half turns, and it has one.
    platform = Platform(seed=seed, limits=[(-INF, INF), (-INF, INF), (-INF, 1.0)])
    guide, person = _guided(platform, KNOWN, seed=seed + 20)
    person.follow()
    assert person.stops == 1
    assert guide.phase == "square"
    assert math.hypot(*platform.offset) <= 0.005 * 1.25
    assert platform.turned[2] == pytest.approx(1.0)
    assert guide.travel.ends() == [(2, 1.0)]
    stopped = [text for kind, text in guide.news if kind == "warning"]
    assert stopped and stopped[0].startswith("Knob 3 goes no further clockwise")
    # It never asked knob 3 clockwise again, and learned nothing from the
    # turn it could not finish.
    asked = [text for kind, text in guide.news if kind == "step"]
    assert asked[0].startswith("Knob 3:") and " clockwise" in asked[0]
    assert not any(t.startswith("Knob 3:") and " clockwise" in t for t in asked[1:])
    learned, true = guide.knobs.vectors[2], KNOB_MOVES[2]
    assert math.hypot(learned[0] - true[0], learned[1] - true[1]) < 0.1 * math.hypot(*true)


def test_a_knob_at_its_end_while_it_is_found_is_found_the_other_way():
    platform = Platform(seed=4, limits=[(-INF, 0.5), (-INF, INF), (-INF, INF)])
    guide, person = _guided(platform, seed=14)
    person.follow()
    assert person.stops == 1
    assert guide.phase == "square"
    asked = [text for kind, text in guide.news if kind == "step"]
    assert asked[0] == "Knob 1: 1 turn clockwise"
    assert asked[1] == "Knob 1: 1 turn anticlockwise"
    learned, true = guide.knobs.vectors[0], KNOB_MOVES[0]
    assert math.hypot(learned[0] - true[0], learned[1] - true[1]) < 0.35 * math.hypot(*true)


def test_out_of_travel_it_says_so_and_can_forget_where_the_knobs_stop():
    # Knob 3 is to go on two and a half and has one; knobs 1 and 2 are to
    # make up for it the other way, and knob 2 has half a turn that way.
    platform = Platform(seed=1, limits=[(-INF, INF), (-0.5, INF), (-INF, 1.0)])
    guide, person = _guided(platform, KNOWN, seed=21)
    person.follow()
    assert guide.phase == "stuck" and guide.step is None
    assert guide.headline == "The knobs have run out of travel"
    assert "knob 2 as far anticlockwise as it goes" in guide.detail
    assert "knob 3 as far clockwise as it goes" in guide.detail
    assert "turns past their ends" in guide.detail
    # Written down with where it was and what the knobs were taken to do.
    stuck = [text for kind, text in guide.news if text.startswith("Out of travel")]
    assert stuck and "across" in stuck[0] and "Knobs (a turn clockwise)" in stuck[0]
    # Nearer than it began, all the same: as far as the knobs go.
    assert math.hypot(*platform.offset) < 0.5 * math.hypot(0.075, -0.055)
    guide.forget_limits()
    assert not guide.travel.limited and guide.phase == "waiting"
    person.wait(4.0)
    assert guide.step is not None and guide.phase == "guiding"


def test_said_to_stop_it_measures_where_it_stopped_and_says_so():
    platform = Platform(seed=2)
    guide, person = _guided(platform, KNOWN, seed=7)
    person.wait(4.0)
    step = guide.step
    guide.cannot_turn()
    assert guide.stopping and guide.measuring
    assert guide.headline == f"Knob {step.knob + 1}: at its end, hands off"
    person.wait(5.0)
    assert guide.step is not step and not guide.stopping
    way = 1.0 if step.turns > 0 else -1.0
    assert (step.knob, way) in guide.travel.ends()
    assert "as far" in guide.notice and "the other knobs" in guide.notice
    assert guide.step is not None and not (
        guide.step.knob == step.knob and guide.step.turns * way > 0
    )


# -- the window's side -----------------------------------------------------------------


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


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _feed(window, platform: Platform, clock: _Clock, seconds: float) -> None:
    """Sightings of *platform* into the window, as the worker sends them."""
    for _ in range(int(round(seconds / LOOK))):
        found, x, y, score = platform.look()
        window._on_alignment_seen(
            Sighting(found, 0.5 + x / 1.5, 0.5 + y, (0.2, 0.3), 1.5, score)
        )
        clock.now += LOOK


def _show_a_frame(window) -> None:
    from scanny.camera.nikon import LiveViewFrame

    image = QImage(640, 424, QImage.Format.Format_RGB32)
    image.fill(0x303030)
    frame = LiveViewFrame(
        jpeg=b"", width=640, height=424, image_width=6016, image_height=4016,
        crop_width=6016, crop_height=4016, crop_center_x=3008, crop_center_y=2008,
        af_width=324, af_height=270, af_x=3008, af_y=2008,
    )
    window.view.show_frame(frame, image)
    window.view.resize(960, 636)


@pytest.fixture
def clock(monkeypatch):
    made = _Clock()
    monkeypatch.setattr(mw.time, "monotonic", made)
    return made


def test_the_guide_waits_for_focus_and_stops_with_the_alignment(window, clock):
    assert not window.knob_button.isEnabled()
    window._on_alignment_changed(True)
    window._on_alignment_progress("sweeping, one way: 3 looks")
    assert not window.knob_button.isEnabled(), "not while focusing"
    window._on_alignment_progress("")
    assert window.knob_button.isEnabled()
    assert not window.knob_dial.isVisibleTo(window)
    window.knob_button.click()
    assert window._guide is not None
    assert window.knob_button.text() == "Stop guiding"
    assert window.knob_dial.isVisibleTo(window)
    window._on_alignment_changed(False)
    assert window._guide is None
    assert not window.knob_dial.isVisibleTo(window)


def test_the_first_turn_finds_knob_one_and_the_dial_shows_it(window, clock):
    _show_a_frame(window)
    platform = Platform(seed=1)
    window._on_alignment_changed(True)
    window.knob_button.click()
    _feed(window, platform, clock, 4.0)
    assert window.knob_dial.knob == 1 and window.knob_dial.turns == 1.0
    assert window.knob_headline.text() == "Knob 1: 1 turn clockwise"
    marks = window.view.alignment
    assert marks.badge == "Knob 1: 1 turn clockwise"
    assert marks.guide_colour == FIND
    assert marks.landing is None, "nothing to aim at while a knob is being found"
    window.view.repaint()
    assert any("Knobs: Knob 1: 1 turn clockwise" in line for line in window.activity.lines)
    # Mid-turn, the hand on the platform: how far is still there to look up at.
    platform.push = np.array([0.02, 0.01])
    platform.turned[0] += 0.4
    _feed(window, platform, clock, 1.0)
    assert window._guide.measuring
    assert window.knob_headline.text() == "Knob 1: 1 turn clockwise"
    assert window.knob_dial.turns == 1.0 and window.knob_dial._colour == FIND
    assert window.view.alignment.badge == "Knob 1: 1 turn clockwise"
    assert window.knob_detail.text().startswith("Turning.")
    assert "Not still yet" not in window.knob_detail.text(), "no hurrying a hand on a knob"


def test_found_knobs_are_kept_shown_and_aimed_with(window, clock):
    _show_a_frame(window)
    platform = Platform(seed=2)
    window._on_alignment_changed(True)
    window.knob_button.click()
    guide = window._guide
    person = Hand(platform, guide, seed=3)
    # Drive the window, not just the guide: each look goes in through it.
    person.see = lambda: (_feed(window, platform, clock, LOOK), setattr(person, "t", clock.now - 1000.0))
    person.follow(most_turns=3)
    assert guide.knobs.complete
    kept = Knobs.from_dict(json.loads(QSettings().value("alignment/knobs")))
    assert kept.complete
    assert "A turn clockwise moves the reflection: 1 →" in window.knob_summary.text()
    _feed(window, platform, clock, 4.0)
    step = guide.step
    assert step is not None and step.purpose == "correct"
    assert window.knob_dial.turns == step.turns
    marks = window.view.alignment
    assert marks.guide_colour == TURN and marks.knob == step.knob + 1
    assert len(marks.scope.moves) == 3 and marks.scope.knob == step.knob + 1
    assert marks.scope.target == pytest.approx(guide.target)
    target = guide.target
    assert marks.landing == pytest.approx((0.5 + target[0] / 1.5, 0.5 + target[1]))
    # Painted for real: the target's ring lands on the picture.
    window.view.repaint()
    shown = window.view.grab().toImage()
    spot = window.view._on_sensor(*marks.landing)
    radius = max(10.0, marks.tolerance * window.view._height_on_screen())
    ring = [
        shown.pixelColor(int(spot.x() + radius * math.cos(a)), int(spot.y() + radius * math.sin(a)))
        for a in np.linspace(0, 2 * math.pi, 16, endpoint=False)
    ]
    assert sum(colour.red() > 180 and colour.blue() < 120 for colour in ring) >= 8
    # And the close-up in the corner: dark, with the turn in the guide's colour.
    corner = [
        shown.pixelColor(x, y)
        for x in range(shown.width() - 330, shown.width() - 20, 3)
        for y in range(shown.height() - 330, shown.height() - 20, 3)
    ]
    dark = sum(c.red() < 40 and c.green() < 40 and c.blue() < 40 for c in corner)
    orange = sum(c.red() > 200 and 110 < c.green() < 180 and c.blue() < 90 for c in corner)
    assert dark > 0.6 * len(corner) and orange > 20


def test_knobs_found_before_are_used_and_finding_again_forgets_them(window, clock):
    QSettings().setValue("alignment/knobs", json.dumps(KNOWN.to_dict()))
    window._knobs = window._stored_knobs()
    platform = Platform(seed=4)
    window._on_alignment_changed(True)
    window.knob_button.click()
    _feed(window, platform, clock, 4.0)
    assert window._guide.step.purpose == "correct"
    window.knob_again_button.click()
    assert not window._guide.knobs.found
    assert not Knobs.from_dict(json.loads(QSettings().value("alignment/knobs"))).found
    _feed(window, platform, clock, 4.0)
    assert window._guide.step.purpose == "identify"


def test_a_wrong_way_offers_carry_on_and_says_why(window, clock):
    QSettings().setValue("alignment/knobs", json.dumps(KNOWN.to_dict()))
    window._knobs = window._stored_knobs()
    platform = Platform(seed=1)
    platform.rotate(120)
    window._on_alignment_changed(True)
    window.knob_button.click()
    guide = window._guide
    person = Hand(platform, guide, seed=2)
    person.see = lambda: (_feed(window, platform, clock, LOOK), setattr(person, "t", clock.now - 1000.0))
    person.follow(most_turns=1)
    assert window.knob_carry_on_button.isVisibleTo(window)
    assert window.knob_notice.isVisibleTo(window)
    assert "wrong" in window.knob_notice.text() or "away from where" in window.knob_notice.text()
    window.knob_carry_on_button.click()
    assert not window.knob_carry_on_button.isVisibleTo(window)
    assert window._guide.knobs == KNOWN


def test_a_knob_that_will_not_turn_further_is_said_from_the_panel(window, clock):
    _show_a_frame(window)
    QSettings().setValue("alignment/knobs", json.dumps(KNOWN.to_dict()))
    window._knobs = window._stored_knobs()
    platform = Platform(seed=2)
    window._on_alignment_changed(True)
    window.knob_button.click()
    _feed(window, platform, clock, 4.0)
    step = window._guide.step
    assert window.knob_stuck_button.isVisibleTo(window)
    assert window.knob_stuck_button.text() == f"Knob {step.knob + 1} won't turn further"
    assert not window.knob_limits_button.isVisibleTo(window)
    window.knob_stuck_button.click()
    assert not window.knob_stuck_button.isEnabled() and not window.knob_done_button.isEnabled()
    assert window.knob_headline.text() == f"Knob {step.knob + 1}: at its end, hands off"
    _feed(window, platform, clock, 5.0)
    way = 1.0 if step.turns > 0 else -1.0
    named = "clockwise" if way > 0 else "anticlockwise"
    assert window.knob_notice.isVisibleTo(window)
    assert f"Knob {step.knob + 1} is as far {named}" in window.knob_summary.text()
    assert window.knob_limits_button.isVisibleTo(window)
    assert any(f"goes no further {named}" in line for line in window.activity.lines)
    # Drawn crossed out at the close-up's rim.
    assert window.view.alignment.scope.ends == ((step.knob + 1, way),)
    window.view.repaint()
    # Kept when the guide is started again, until forgotten.
    window.knob_button.click()
    window.knob_button.click()
    assert window._guide.travel.ends() == [(step.knob, way)]
    window.knob_limits_button.click()
    assert not window._guide.travel.limited and not window._knob_travel.limited
    assert not window.knob_limits_button.isVisibleTo(window)


def test_the_rings_are_drawn_steady_while_the_guide_has_every_look(window, clock):
    platform = Platform(seed=3)
    window._on_alignment_changed(True)
    window.knob_button.click()
    _feed(window, platform, clock, 4.0)
    drawn = window.view.alignment.sighting
    latest = window._guide.watch._looks[-1]
    # The guide judges the noise from the looks themselves...
    assert window._guide.watch.noise_xy[0] > 0.001
    # ...while what is drawn is the pooled one, nearer where it really is.
    assert latest[2] != pytest.approx(drawn.offset[0], abs=1e-9)
    assert math.hypot(drawn.offset[0] - 0.075, drawn.offset[1] + 0.055) < 0.0015


def test_the_dial_draws_every_kind_of_turn(app):
    from scanny.ui.knobdial import KnobDial

    dial = KnobDial()
    dial.resize(220, 150)
    for knob, turns, colour in ((1, 1.0, FIND), (2, -0.375, TURN), (3, 2.625, TURN), (1, 6.0, TURN)):
        dial.show_turn(knob, turns, colour)
        picture = dial.grab().toImage()
        assert not picture.isNull()
    dial.show_square()
    picture = dial.grab().toImage()
    middle = picture.pixelColor(110, 75 - 40)
    assert middle.green() > middle.red()


# -- however often the reflection is looked at ------------------------------------


@pytest.mark.parametrize("every", [0.36, 1.45])
def test_with_frames_integrated_the_looks_come_seldom_and_it_still_works(every):
    """16 frames integrated into each picture is a look every 0.36 s, and 64
    is one every 1.45 s -- which once kept it saying "hold still" for ever."""
    platform = Platform(seed=3, noise=(0.0015, 0.0006))
    guide, person = _guided(platform, seed=3, every=every)
    person.wait(12.0)
    assert guide.step is not None, "a platform left alone is seen to be still"
    person.follow(most_seconds=1500.0)
    assert guide.phase == "square"
    assert math.hypot(*platform.offset) <= 0.005 * 1.25


def test_a_still_stretch_of_slow_looks_reaches_back_for_enough_of_them():
    watch = Watch()
    rng = np.random.default_rng(8)
    t = 0.0
    for _ in range(8):
        watch.add(t, True, 0.07 + rng.normal(0, 0.0015), -0.05 + rng.normal(0, 0.0006), 33.0)
        t += 1.45
    assert watch.still(t - 1.45) is not None


def test_while_it_is_not_still_it_says_why(window, clock):
    platform = Platform(seed=2)
    window._on_alignment_changed(True)
    window.knob_button.click()
    platform.hidden = True
    _feed(window, platform, clock, 2.0)
    platform.hidden = False
    _feed(window, platform, clock, 1.0)
    assert "Not still yet: a look without the rings" in window.knob_detail.text()
    # Nudged about all the while: written down for later, every so often.
    for _ in range(100):
        platform.start = platform.start + np.array([0.0, 0.0006])
        _feed(window, platform, clock, LOOK)
    assert any("still waiting for the reflection to hold still: drifting" in line
               for line in window.activity.lines)
