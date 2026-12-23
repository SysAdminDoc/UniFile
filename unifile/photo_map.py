"""UniFile — Photo map: geotagged photos on a world map that Qt draws by itself, without a network.

The outlines and city names in world_map.json.gz are from Natural Earth 5.1.2, which is in the public
domain (https://www.naturalearthdata.com). tools/build_world_map.py makes that file.
"""
import gzip
import json
import math
import os
from functools import cache
from html import escape
from itertools import accumulate, pairwise
from typing import NamedTuple

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from unifile.config import get_active_theme
from unifile.folder_rules.fileops import StepError, open_file
from unifile.plain_text import QLabel, plain

MAP_FILE = os.path.join(os.path.dirname(__file__), 'world_map.json.gz')
MAX_LAT = math.degrees(math.atan(math.sinh(math.pi)))  # where the square world map ends, about 85 degrees
MAX_ZOOM = 15       # about 15 feet to a pixel. The map has no streets, so closer up there's nothing to see.
START_ZOOM = 7      # as close as "Fit all" goes, so that a few towns or a coast show where that is
CLUSTER_PX = 46     # photos nearer than this share a marker
EDGE_PX = 58        # room kept free around the photos that are shown
WHEEL_STEP = 0.5
NO_PHOTOS = ("No photos to show here",
             "The map shows photos that say where they were taken. Many cameras and shared copies leave that out.")


def project(lat: float, lon: float) -> tuple[float, float]:
    """Return where a place is on a square world map (Web Mercator), from 0 to 1 going east and south."""
    lat = max(-MAX_LAT, min(MAX_LAT, lat))
    return (lon + 180) / 360 % 1, 0.5 - math.asinh(math.tan(math.radians(lat))) / math.tau


def photo_position(item) -> tuple[float, float] | None:
    """Return the latitude and longitude in an item's metadata, or None without a usable one."""
    metadata = getattr(item, 'metadata', None) or {}
    try:
        lat, lon = float(metadata['gps_lat']), float(metadata['gps_lon'])
    except (KeyError, TypeError, ValueError):
        return None
    # A camera that couldn't find its position writes 0, 0.
    if not (abs(lat) <= 90 and abs(lon) <= 180) or lat == lon == 0:
        return None
    return lat, lon


def _apart(x: float, other: float) -> float:
    """Return how far east *x* is of *other*, the short way around the world."""
    return (x - other + 0.5) % 1 - 0.5


class Group(NamedTuple):
    """Photos that share a marker."""
    x: float
    y: float
    photos: list[int]


def group_photos(points: list[tuple[float, float]], reach: float) -> list[Group]:
    """Group the points that are closer than *reach* (a part of the world's width). No two groups are that close."""
    columns = max(1, int(1 / reach))
    cells: dict[int, list[int]] = {}    # numbered row by row
    for index, (x, y) in enumerate(points):
        cells.setdefault(int(y * columns) * columns + int(x * columns), []).append(index)
    centers = {cell: (sum(points[i][0] for i in photos) / len(photos), sum(points[i][1] for i in photos) / len(photos))
               for cell, photos in cells.items()}
    groups = []
    # The fullest cells take in what's near them first.
    for cell in sorted(cells, key=lambda cell: len(cells[cell]), reverse=True):
        photos = cells.pop(cell, None)
        if photos is None:
            continue
        x, y = centers[cell]
        row, column = divmod(cell, columns)
        for beside in ((column - 1) % columns, column, (column + 1) % columns):
            for near in ((row - 1) * columns + beside, row * columns + beside, (row + 1) * columns + beside):
                if near in cells and math.hypot(_apart(centers[near][0], x), centers[near][1] - y) < reach:
                    photos += cells.pop(near)
        groups.append(Group(x, y, photos))
    return groups


class _Shape(NamedTuple):
    bounds: QRectF
    fill: QPainterPath
    outline: QPainterPath


def _shape(lines: list[list[int]], units: int, detail: int) -> _Shape:
    """Turn packed lines (a first point, then steps) into paths, leaving out bends smaller than *detail*."""
    fill, outline = QPainterPath(), QPainterPath()
    for line in lines:
        points: list[QPointF] = []
        left = line[0], line[1]
        for x, y in zip(accumulate(line[::2]), accumulate(line[1::2]), strict=True):
            if not points or abs(x - left[0]) + abs(y - left[1]) >= detail or x in (0, units) or y == units:
                points.append(QPointF(x, y))
                left = x, y
        fill.addPolygon(QPolygonF(points))
        # Land is cut where the map ends. That cut isn't a coast.
        run = [points[0]]
        for a, b in pairwise(points):
            if a.x() == b.x() in (0, units) or a.y() == b.y() == units:
                outline.addPolygon(QPolygonF(run))
                run = []
            run.append(b)
        outline.addPolygon(QPolygonF(run))
    return _Shape(fill.boundingRect(), fill, outline)


@cache
def load_world() -> dict:
    """Read the map: its width in ``units``, the lines of each layer, and ``places`` as (zoom, x, y, name)."""
    with gzip.open(MAP_FILE, 'rt', encoding='utf-8') as f:
        return json.load(f)


@cache
def layer_shapes(layer: str, detail: int = 1) -> list[_Shape]:
    """Return the shapes of a layer, without the ones smaller than *detail*."""
    world = load_world()
    shapes = [_shape(lines, world['units'], detail) for lines in world[layer]]
    return [shape for shape in shapes if max(shape.bounds.width(), shape.bounds.height()) >= detail]


def _ink(fill: QColor) -> QColor:
    """Return black or white, whichever is easier to read on *fill*."""
    red, green, blue = (part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4
                        for part in (fill.redF(), fill.greenF(), fill.blueF()))
    return QColor('black' if 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.179 else 'white')


class PhotoMapWidget(QWidget):
    """World map with a marker for each geotagged photo, or for a group of them."""

    problem = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(320, 360)
        self._items: list = []
        self._points: list[tuple[float, float]] = []
        self._groups: dict[int, list[Group]] = {}   # by whole zoom level
        self._x, self._y, self._zoom = 0.5, 0.4, 1.0
        self._fitted = True                         # until someone moves the map, a new size fits all photos again
        self._current: int | None = None            # a photo of the marker the keyboard is on
        self._hovered: Group | None = None
        self._pressed: QPointF | None = None
        self._dragging = False
        self._base: QPixmap | None = None           # the painted map, without its markers
        self._shown: list[tuple[Group, QPointF]] | None = None

        self.btn_zoom_in = self._button("+", "Zoom in", "Shows a smaller area of the map in more detail")
        self.btn_zoom_out = self._button("\u2212", "Zoom out", "Shows a larger area of the map")
        self.btn_fit = self._button("Fit all", "Fit all", "Moves the map so that every photo is in view")
        self.btn_zoom_in.clicked.connect(lambda: self.zoom_by(1))
        self.btn_zoom_out.clicked.connect(lambda: self.zoom_by(-1))
        self.btn_fit.clicked.connect(self.fit_all)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        buttons.addStretch()
        for button in (self.btn_zoom_in, self.btn_zoom_out, self.btn_fit):
            buttons.addWidget(button)

        # Photos taken at one spot, which no zoom can tell apart
        self.spot_panel = QFrame()
        self.spot_panel.setObjectName("map_spot")
        self.lbl_spot = QLabel()
        self.btn_close_spot = self._button("Close", "Close the list", "Closes the list of photos and goes back to the map")
        self.btn_close_spot.clicked.connect(self._close_spot)
        self.lst_spot = QListWidget()
        self.lst_spot.setAccessibleName("Photos taken here")
        self.lst_spot.setAccessibleDescription("Press Enter or click a photo to open it")
        self.lst_spot.setUniformItemSizes(True)
        self.lst_spot.itemActivated.connect(lambda item: self._open(item.data(Qt.ItemDataRole.UserRole)))
        spot_head = QHBoxLayout()
        spot_head.addWidget(self.lbl_spot, 1)
        spot_head.addWidget(self.btn_close_spot)
        spot = QVBoxLayout(self.spot_panel)
        spot.setContentsMargins(8, 8, 8, 8)
        spot.addLayout(spot_head)
        spot.addWidget(self.lst_spot, 1)
        self.spot_panel.setFixedWidth(300)
        self.spot_panel.setCursor(Qt.CursorShape.ArrowCursor)
        self.spot_panel.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)  # to the map under it
        self.spot_panel.hide()

        self.lbl_notice = QLabel()
        self.lbl_notice.setObjectName("map_notice")
        self.lbl_notice.setWordWrap(True)
        self.lbl_notice.hide()
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(self.lbl_notice.hide)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        lay.addLayout(buttons)
        lay.addWidget(self.spot_panel, 1, Qt.AlignmentFlag.AlignRight)
        lay.addStretch()
        lay.addWidget(self.lbl_notice)
        self.apply_theme(get_active_theme())
        self._describe()

    @staticmethod
    def _button(text: str, name: str, description: str) -> QPushButton:
        button = QPushButton(text)
        button.setAccessibleName(name)
        button.setAccessibleDescription(description)
        button.setToolTip(description)
        button.setAutoDefault(True)     # Enter presses it
        button.setCursor(Qt.CursorShape.ArrowCursor)
        return button

    def apply_theme(self, theme: dict):
        """Color the map and its controls from a theme palette."""
        self._water, self._land = QColor(theme['header_bg']), QColor(theme['btn_bg'])
        self._line, self._text = QColor(theme['muted']), QColor(theme['fg'])
        self._marker, self._ring = QColor(theme['accent']), QColor(theme['fg_bright'])
        self._marker_text = _ink(self._marker)
        self.setStyleSheet(
            f"QPushButton {{ background: {theme['bg']}; color: {theme['fg']}; border: 1px solid {theme['muted']};"
            " border-radius: 6px; min-height: 26px; min-width: 14px; padding: 0 9px; font-size: 13px; font-weight: 600; }"
            f"QPushButton:hover {{ background: {theme['btn_hover']}; color: {theme['fg_bright']}; }}"
            f"QPushButton:focus {{ border: 2px solid {theme['accent_hover']}; padding: 0 8px; }}"
            f"QFrame#map_spot {{ background: {theme['bg']}; border: 1px solid {theme['border']}; border-radius: 8px; }}"
            f"QLabel {{ color: {theme['fg']}; font-size: 12px; font-weight: 600; background: transparent; }}"
            f"QLabel#map_notice {{ background: {theme['danger_bg']}; color: {theme['danger_fg']};"
            f" border: 1px solid {theme['danger_border']}; border-radius: 6px; padding: 6px 10px; }}"
            f"QListWidget {{ background: {theme['bg']}; color: {theme['fg']}; border: none;"
            " activate-on-singleclick: 1; }")
        self._changed()

    # ── Photos ───────────────────────────────────────────────────────────────
    def has_gps_items(self, items: list) -> bool:
        """Check if any items have a position."""
        return any(photo_position(item) for item in items)

    def load_markers(self, items: list):
        """Show the items that have a position in their metadata, and fit them all in view."""
        placed = [(item, position) for item in items if (position := photo_position(item))]
        self._items = [item for item, _ in placed]
        self._points = [project(*position) for _, position in placed]
        self._groups.clear()
        self._current = self._hovered = None
        self._close_spot()
        self.lbl_notice.hide()
        self.fit_all()

    def groups(self) -> list[Group]:
        """Return the markers at the current zoom, on screen or not."""
        level = math.floor(self._zoom)
        if level not in self._groups:
            self._groups[level] = group_photos(self._points, CLUSTER_PX / (256 * 2 ** level))
        return self._groups[level]

    def _path(self, photo: int) -> str:
        """Return where a photo is now, which is its new place once it has been moved."""
        item = self._items[photo]
        moved = item.status == "Done" and os.path.exists(item.full_dst)     # a dry run and an undo leave "Done" too
        return item.full_dst if moved else item.full_src

    def _open(self, photo: int):
        path = self._path(photo)
        try:
            if not os.path.exists(path):
                raise StepError("It isn't there anymore.")
            open_file(path)
        except StepError as exc:
            text = f"Can't open {path}. {exc}"
            self.lbl_notice.setText(text)
            self.lbl_notice.show()
            self._notice_timer.start(8000)
            self.problem.emit(text)

    # ── View ─────────────────────────────────────────────────────────────────
    def _size(self) -> float:
        """Return the width of the whole world in pixels."""
        return 256 * 2 ** self._zoom

    def place(self, x: float, y: float) -> QPointF:
        """Return where a point of the world is in the widget."""
        size = self._size()
        return QPointF(self.width() / 2 + _apart(x, self._x) * size, self.height() / 2 + (y - self._y) * size)

    def _in_view(self, x: float, y: float, margin: int = 0) -> bool:
        size = self._size()
        return (abs(_apart(x, self._x)) * size <= self.width() / 2 + margin
                and abs(y - self._y) * size <= self.height() / 2 + margin)

    def on_screen(self) -> list[tuple[Group, QPointF]]:
        """Return the markers in view and where they are."""
        if self._shown is None:
            self._shown = [(group, self.place(group.x, group.y)) for group in self.groups()
                           if self._in_view(group.x, group.y, 24)]
        return self._shown

    def _look_at(self, x: float, y: float, zoom: float):
        """Move the view, staying on the map."""
        smallest = math.log2(max(1, min(self.width(), self.height())) / 256)
        self._zoom = max(smallest, min(MAX_ZOOM, zoom))
        half = min(0.5, self.height() / 2 / self._size())
        self._x, self._y = x % 1, max(half, min(1 - half, y))
        self._hovered = None
        self._changed()

    def _changed(self):
        self._base = self._shown = None
        self.update()

    def zoom_by(self, steps: float, at: QPointF | None = None):
        """Zoom in or out. The place under *at* stays where it is."""
        self._fitted = False
        at = at or QPointF(self.width() / 2, self.height() / 2)
        dx, dy = at.x() - self.width() / 2, at.y() - self.height() / 2
        x, y, size = self._x, self._y, self._size()
        self._look_at(x, y, self._zoom + steps)
        moved = 1 / size - 1 / self._size()
        self._look_at(x + dx * moved, y + dy * moved, self._zoom)

    def _show(self, photos, closest: float, least: float = -math.inf):
        """Fit these photos in view."""
        xs = sorted(self._points[photo][0] for photo in photos)
        ys = [self._points[photo][1] for photo in photos]
        # The widest gap between them is what to leave out, so photos on both sides of the date line stay together.
        gap, west = max((b - a, b) for a, b in pairwise([*xs, xs[0] + 1]))
        width, height = 1 - gap, max(ys) - min(ys)
        room_x, room_y = (side - 2 * min(EDGE_PX, side / 6) for side in (self.width(), self.height()))
        fit = min(math.log2(room / 256 / span) if span > 0 else math.inf
                  for room, span in ((room_x, width), (room_y, height)))
        self._look_at(west + width / 2, min(ys) + height / 2, max(least, min(closest, fit)))

    def fit_all(self):
        """Bring every photo into view."""
        self._fitted = True
        if self._points:
            self._show(range(len(self._points)), START_ZOOM)
        else:
            self._look_at(0.5, 0.4, math.log2(max(self.width(), 256) / 256))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fitted:
            self.fit_all()
        else:
            self._look_at(self._x, self._y, self._zoom)

    # ── Markers ──────────────────────────────────────────────────────────────
    @staticmethod
    def _radius(group: Group) -> float:
        return 7 if len(group.photos) == 1 else 12 + 2 * len(str(len(group.photos)))

    def _group_at(self, spot: QPointF) -> Group | None:
        def distance(group):
            offset = self.place(group.x, group.y) - spot
            return math.hypot(offset.x(), offset.y())

        nearest = min((group for group, _ in self.on_screen()), key=distance, default=None)
        return nearest if nearest and distance(nearest) <= self._radius(nearest) + 3 else None

    def _current_group(self) -> Group | None:
        if self._current is None:
            return None
        return next(group for group in self.groups() if self._current in group.photos)

    def _select(self, group: Group | None):
        self._current = group.photos[0] if group else None
        if group and not self.rect().adjusted(20, 20, -20, -20).contains(self.place(group.x, group.y).toPoint()):
            self._fitted = False
            self._look_at(group.x, group.y, self._zoom)
        self._describe()
        self.update()

    def _describe(self):
        """Tell a screen reader which marker the keyboard is on."""
        group = self._current_group()
        self.setAccessibleName("Photo map")
        if group:
            text = f"{self._label(group)}. {self._hint(group)}"
        elif self._points:
            text = "Press an arrow key to go from marker to marker, and Enter to open one"
        else:
            text = ". ".join(NO_PHOTOS)
        self.setAccessibleDescription(text)

    def _label(self, group: Group) -> str:
        if len(group.photos) > 1:
            return f"{len(group.photos):,} photos"
        path = self._path(group.photos[0])
        return f"{os.path.basename(path)}, {os.path.dirname(path)}"

    def _hint(self, group: Group) -> str:
        if len(group.photos) == 1:
            return "Opens the photo"
        return "Lists the photos" if self._is_spot(group) else "Zooms in"

    def _is_spot(self, group: Group) -> bool:
        """Whether the closest zoom can't tell these photos apart either."""
        if self._zoom >= MAX_ZOOM:
            return True
        reach = CLUSTER_PX / (256 * 2 ** MAX_ZOOM)
        return all(math.hypot(_apart(x, group.x), y - group.y) < reach / 2
                   for x, y in (self._points[photo] for photo in group.photos))

    def _activate(self, group: Group):
        """Open a photo, zoom in on a group, or list the photos that can't be told apart."""
        self._select(group)
        if len(group.photos) == 1:
            self._open(group.photos[0])
        elif self._is_spot(group):
            self._list(group)
        else:
            self._fitted = False
            self._show(group.photos, MAX_ZOOM, least=self._zoom + 1)
            self._describe()

    def _list(self, group: Group):
        self.lbl_spot.setText(f"{len(group.photos):,} photos taken here")
        self.lst_spot.clear()
        for photo in sorted(group.photos, key=lambda photo: os.path.basename(self._items[photo].full_src).casefold()):
            path = self._path(photo)
            row = QListWidgetItem(os.path.basename(path))
            row.setToolTip(self._tip(path))
            row.setData(Qt.ItemDataRole.UserRole, photo)
            self.lst_spot.addItem(row)
        self.lst_spot.setCurrentRow(0)
        self.spot_panel.show()
        self.lst_spot.setFocus()

    def _close_spot(self):
        if self.spot_panel.isVisibleTo(self):
            self.spot_panel.hide()
            self.setFocus()

    @staticmethod
    def _tip(path: str) -> str:
        return f"<p style='white-space:pre'><b>{escape(os.path.basename(path))}</b><br>{escape(os.path.dirname(path))}</p>"

    # ── Input ────────────────────────────────────────────────────────────────
    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            group = self._group_at(QPointF(event.pos()))
            if group is None:
                QToolTip.hideText()
            elif len(group.photos) == 1:
                QToolTip.showText(event.globalPos(), self._tip(self._path(group.photos[0])), self)
            else:
                QToolTip.showText(event.globalPos(), plain(f"{self._label(group)}\n{self._hint(group)}"), self)
            return True
        return super().event(event)

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 * WHEEL_STEP
        if steps:
            self.zoom_by(steps, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed, self._dragging = event.position(), False

    def mouseDoubleClickEvent(self, event):
        """Do nothing: the first click did it."""

    def mouseMoveEvent(self, event):
        spot = event.position()
        if self._pressed is None:
            hovered = self._group_at(spot)
            if hovered is not self._hovered:
                self._hovered = hovered
                self.setCursor(Qt.CursorShape.PointingHandCursor if hovered else Qt.CursorShape.ArrowCursor)
                self.update()
            return
        moved = spot - self._pressed
        if self._dragging or moved.manhattanLength() >= QApplication.startDragDistance():
            self._dragging, self._fitted, self._pressed = True, False, spot
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._look_at(self._x - moved.x() / self._size(), self._y - moved.y() / self._size(), self._zoom)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._pressed is None:
            return
        group = None if self._dragging else self._group_at(event.position())
        self._pressed, self._dragging = None, False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if group:
            self._activate(group)

    def leaveEvent(self, event):
        self._hovered = None
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event):
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        key = event.key()
        if key == Qt.Key.Key_Escape and self.spot_panel.isVisible():
            self._close_spot()
        elif not self.hasFocus():       # keys that the list and the buttons let through
            super().keyPressEvent(event)
        elif key in arrows:
            self._step(*arrows[key])
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._current is not None:
            self._activate(self._current_group())
        else:
            super().keyPressEvent(event)

    def _step(self, right: int, down: int):
        """Go to the nearest marker in a direction, or to the one nearest the middle to begin with."""
        here = self._current_group()
        x, y = (here.x, here.y) if here else (self._x, self._y)
        found = []
        for group in self.groups():
            dx, dy = _apart(group.x, x), group.y - y
            ahead, aside = dx * right + dy * down, abs(dx * down + dy * right)
            if here is None or (group is not here and ahead > 0 and aside <= ahead):
                found.append((math.hypot(dx, dy), group))
        if found:
            self._select(min(found)[1])

    # ── Painting ─────────────────────────────────────────────────────────────
    def paintEvent(self, event):
        if self._base is None:
            ratio = self.devicePixelRatioF()
            self._base = QPixmap(self.size() * ratio)
            self._base.setDevicePixelRatio(ratio)
            p = QPainter(self._base)
            self._draw_map(p)
            p.end()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._base)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._points:
            self._draw_markers(p)
        else:
            self._draw_empty(p)
        p.end()

    def _draw_markers(self, p: QPainter):
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(True)
        p.setFont(font)
        current = self._current_group() if self.hasFocus() else None
        for group, spot in self.on_screen():
            radius = self._radius(group)
            if group is current:
                p.setPen(QPen(self._ring, 2))
                p.setBrush(self._water)
                p.drawEllipse(spot, radius + 5, radius + 5)
            p.setPen(QPen(self._ring, 3 if group is self._hovered else 1.5))
            p.setBrush(self._marker)
            p.drawEllipse(spot, radius, radius)
            if len(group.photos) > 1:
                p.setPen(self._marker_text)
                p.drawText(QRectF(spot.x() - 30, spot.y() - 15, 60, 30), Qt.AlignmentFlag.AlignCenter,
                           f"{len(group.photos)}")

    def _draw_map(self, p: QPainter):
        world, size = load_world(), self._size()
        p.fillRect(self.rect(), self._water)
        scale = size / world['units']
        detail = 1 if scale > 1 / 32 else 24 if scale > 1 / 128 else 96
        west, north = self._x - self.width() / 2 / size, self._y - self.height() / 2 / size
        # Zoomed out, the world is narrower than the view and starts over.
        for turn in range(math.floor(west), math.floor(west + self.width() / size) + 1):
            p.save()
            p.translate((turn - west) * size, -north * size)
            p.scale(scale, scale)
            view = p.transform().inverted()[0].mapRect(QRectF(self.rect()))
            for layer, fill, strength in (('land', self._land, 1), ('lakes', self._water, 1),
                                          ('states', None, 0.35), ('countries', None, 0.8)):
                color = QColor(self._line)
                color.setAlphaF(strength)
                pen = QPen(color, 1)
                pen.setCosmetic(True)
                for shape in layer_shapes(layer, detail):
                    if not view.intersects(shape.bounds):
                        continue
                    if fill:
                        p.fillPath(shape.fill, fill)
                    p.setRenderHint(QPainter.RenderHint.Antialiasing)
                    p.strokePath(shape.outline, pen)
                    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            p.restore()
        # Each photo has one marker, so the repeated parts are dimmed.
        beside = (self.width() - size) / 2
        if beside > 0:
            shade = QColor(self._water)
            shade.setAlphaF(0.7)
            p.fillRect(QRectF(0, 0, beside, self.height()), shade)
            p.fillRect(QRectF(self.width() - beside, 0, beside, self.height()), shade)
        self._draw_places(p, world)
        self._draw_scale(p)

    def _draw_places(self, p: QPainter, world: dict):
        """Name the cities that this zoom has room for, without covering a marker."""
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        metrics = QFontMetricsF(font)
        area = QRectF(self.rect())
        taken = [QRectF(button.geometry()) for button in (self.btn_zoom_in, self.btn_zoom_out, self.btn_fit)]
        for group, spot in self.on_screen():
            radius = self._radius(group) + 3
            taken.append(QRectF(spot.x() - radius, spot.y() - radius, 2 * radius, 2 * radius))
        for zoom, x, y, name in world['places']:
            if zoom > self._zoom:
                break
            x, y = x / world['units'], y / world['units']
            if not self._in_view(x, y):
                continue
            spot = self.place(x, y)
            box = QRectF(0, 0, metrics.horizontalAdvance(name) + 12, metrics.height() + 4)
            for shift in (0, 28, -28):  # on the spot, or else below or above a marker
                box.moveCenter(spot + QPointF(0, shift))
                if area.contains(box) and not any(box.intersects(other) for other in taken):
                    break
            else:
                continue
            taken.append(box)
            p.setPen(self._land)
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                p.drawText(box.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, name)
            p.setPen(self._text)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, name)

    def _draw_scale(self, p: QPainter):
        """Draw how long some feet or miles are. Zoomed out, that isn't the same everywhere on the map."""
        if self._zoom < 5:
            return
        feet = 131_479_714 / self._size() / math.cosh((0.5 - self._y) * math.tau)   # in a pixel
        unit, name = (5280, 'mi') if feet * 120 >= 5280 else (1, 'ft')
        longest = feet * 120 / unit
        power = 10 ** math.floor(math.log10(longest))
        length = next(step * power for step in (5, 2, 1) if step * power <= longest)
        left, right, low = 12, 12 + length * unit / feet, self.height() - 12
        p.setPen(QPen(self._text, 1))
        p.drawPolyline(QPolygonF([QPointF(left, low - 5), QPointF(left, low), QPointF(right, low), QPointF(right, low - 5)]))
        p.drawText(QPointF(left + 5, low - 4), f"{length:,} {name}")

    def _draw_empty(self, p: QPainter):
        title, text = NO_PHOTOS
        font = QFont(self.font())
        font.setPixelSize(13)
        p.setFont(font)
        box = QRectF(0, 0, min(440, self.width() - 40), 96)
        box.moveCenter(QPointF(self.width() / 2, self.height() / 2))
        p.setPen(QPen(self._line, 1))
        p.setBrush(self._water)
        p.drawRoundedRect(box, 8, 8)
        p.setPen(self._text)
        p.drawText(box.adjusted(16, 10, -16, -10), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                   f"{title}\n\n{text}")
