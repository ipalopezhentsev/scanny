"""A knob, drawn as seen from above, with how far and which way to turn it.

The knob guide says "Knob 2: 1⅜ turns clockwise"; this says the same in a
picture that can be read from across the room, with a hand on the knob: the
knob with its number on it, a ring round it for every whole turn, and an arc
for the part of a turn left over, ending in an arrowhead the way to turn.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

__all__ = ["KnobDial", "FIND", "TURN", "SQUARE", "STUCK"]

#: The colours of a turn to find a knob by, one to bring the reflection in,
#: of no turn at all because the platform is square, and of none because the
#: knobs go no further.
FIND = QColor(70, 150, 235)
TURN = QColor(232, 150, 46)
SQUARE = QColor(46, 158, 79)
STUCK = QColor(214, 84, 70)
_KNOB = QColor(60, 60, 66)
_KNOB_EDGE = QColor(140, 140, 148)
_INK = QColor(250, 250, 252)
_FAINT = QColor(150, 150, 158)

#: The most whole turns drawn as rings; more are said in the middle.
_MOST_RINGS = 4


class KnobDial(QWidget):
    """One knob and the turn asked of it -- or nothing, or a tick when square."""

    def __init__(self, parent: "QWidget | None" = None) -> None:
        super().__init__(parent)
        self._knob = 0
        self._turns = 0.0
        self._colour = TURN
        self._square = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(150)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt naming
        return QSize(200, 150)

    # -- what to show ----------------------------------------------------

    def show_turn(self, knob: int, turns: float, colour: QColor = TURN) -> None:
        """Knob number *knob* (from one), *turns* to go, clockwise positive."""
        self._knob, self._turns, self._colour, self._square = knob, turns, colour, False
        self.update()

    def show_square(self) -> None:
        self._knob, self._turns, self._square = 0, 0.0, True
        self.update()

    def clear(self) -> None:
        self._knob, self._turns, self._square = 0, 0.0, False
        self.update()

    @property
    def knob(self) -> int:
        return self._knob

    @property
    def turns(self) -> float:
        return self._turns

    # -- drawing ---------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        side = min(self.width(), self.height()) - 8
        centre = QPointF(self.width() / 2, self.height() / 2)
        if self._square:
            self._draw_tick(painter, centre, side)
            return
        if not self._knob:
            return
        whole = int(abs(self._turns))
        part = abs(self._turns) - whole
        rings = min(whole, _MOST_RINGS)
        # The knob in the middle, the turn round it: the part-turn arc
        # outermost, the whole turns as rings inside it.
        gap = max(5.0, side * 0.055)
        outer = side / 2 - 10
        arc_radius = outer
        knob_radius = max(18.0, outer - gap * (rings + 1) - 6)

        painter.setPen(QPen(_KNOB_EDGE, 2))
        painter.setBrush(_KNOB)
        painter.drawEllipse(centre, knob_radius, knob_radius)
        # Grip ridges round the knob's edge, as a knob has.
        painter.setPen(QPen(_KNOB_EDGE, 1.5))
        for tooth in range(24):
            a = tooth * math.tau / 24
            inner = knob_radius - 5
            painter.drawLine(
                QPointF(centre.x() + inner * math.cos(a), centre.y() + inner * math.sin(a)),
                QPointF(centre.x() + knob_radius * math.cos(a),
                        centre.y() + knob_radius * math.sin(a)),
            )
        font = QFont(self.font())
        font.setBold(True)
        font.setPixelSize(int(knob_radius * 0.9))
        painter.setFont(font)
        painter.setPen(_INK)
        painter.drawText(
            QRectF(centre.x() - knob_radius, centre.y() - knob_radius,
                   2 * knob_radius, 2 * knob_radius),
            Qt.AlignmentFlag.AlignCenter,
            str(self._knob),
        )

        clockwise = self._turns >= 0
        pen_width = max(4.0, gap * 0.6)
        for ring in range(rings):
            radius = knob_radius + 6 + gap * (ring + 0.5)
            painter.setPen(QPen(self._colour, pen_width * 0.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(centre, radius, radius)
        if whole > _MOST_RINGS:
            small = QFont(self.font())
            small.setBold(True)
            small.setPixelSize(max(10, int(gap * 1.6)))
            painter.setFont(small)
            painter.setPen(self._colour)
            painter.drawText(
                QRectF(0, 0, self.width(), gap * 2.2),
                Qt.AlignmentFlag.AlignCenter,
                f"{whole} whole turns",
            )
        if part < 1e-6 and whole:
            # Whole turns only: the last ring carries the arrowhead.
            part = 1.0
            arc_radius = knob_radius + 6 + gap * (rings - 0.5)
        sweep = 360.0 * part
        self._draw_arc(painter, centre, arc_radius, sweep, clockwise, pen_width)

    def _draw_arc(
        self, painter: QPainter, centre: QPointF, radius: float, sweep: float,
        clockwise: bool, width: float,
    ) -> None:
        """An arc from twelve o'clock, *sweep* degrees round, with a head."""
        rect = QRectF(centre.x() - radius, centre.y() - radius, 2 * radius, 2 * radius)
        # Qt counts angles anticlockwise from three o'clock.
        start = 90.0
        span = -sweep if clockwise else sweep
        path = QPainterPath()
        path.arcMoveTo(rect, start)
        path.arcTo(rect, start, span)
        pen = QPen(self._colour, width)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        # A tick at twelve o'clock: where the turn starts from.
        painter.setPen(QPen(_FAINT, 2))
        painter.drawLine(
            QPointF(centre.x(), centre.y() - radius - width),
            QPointF(centre.x(), centre.y() - radius + width),
        )
        # The head, at the end of the arc, pointing along it.
        end = math.radians(start + span)
        tip = QPointF(centre.x() + radius * math.cos(end), centre.y() - radius * math.sin(end))
        along = end - math.pi / 2 if clockwise else end + math.pi / 2
        dx, dy = math.cos(along), -math.sin(along)
        size = width * 2.2
        back = QPointF(tip.x() - dx * size, tip.y() - dy * size)
        normal = (-dy, dx)
        head = QPolygonF(
            [
                QPointF(tip.x() + dx * size * 0.6, tip.y() + dy * size * 0.6),
                QPointF(back.x() + normal[0] * size * 0.8, back.y() + normal[1] * size * 0.8),
                QPointF(back.x() - normal[0] * size * 0.8, back.y() - normal[1] * size * 0.8),
            ]
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._colour)
        painter.drawPolygon(head)

    def _draw_tick(self, painter: QPainter, centre: QPointF, side: float) -> None:
        radius = side / 2 - 10
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SQUARE)
        painter.drawEllipse(centre, radius, radius)
        pen = QPen(_INK, max(4.0, radius * 0.16))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        r = radius * 0.5
        painter.drawPolyline(
            QPolygonF(
                [
                    QPointF(centre.x() - r, centre.y()),
                    QPointF(centre.x() - r * 0.25, centre.y() + r * 0.7),
                    QPointF(centre.x() + r, centre.y() - r * 0.6),
                ]
            )
        )
