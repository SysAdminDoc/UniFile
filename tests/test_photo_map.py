"""The photo map finds photos by the position a camera wrote, and draws without a web page or a network."""
import ast
import math
import os
import random
import re
import time
from pathlib import Path

import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QHelpEvent, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QListWidget, QPushButton, QToolTip

from unifile import photo_map
from unifile.config import THEMES
from unifile.models import FileItem
from unifile.photo_map import (
    CLUSTER_PX,
    MAX_ZOOM,
    PhotoMapWidget,
    group_photos,
    layer_shapes,
    load_world,
    project,
)

KANSAS = 38.5, -98.0
PARIS = 48.8566, 2.3522


def take_photo(path, position=None):
    """Save a picture that has its position in the EXIF block, the way a phone writes it."""
    def degrees(value):
        value = abs(value)
        return IFDRational(int(value)), IFDRational(int(value * 60 % 60)), IFDRational(round(value * 3600 % 60 * 100), 100)

    exif = Image.Exif()
    exif[0x010F] = "Camera"
    if position:
        lat, lon = position
        exif[0x8825] = {1: "N" if lat >= 0 else "S", 2: degrees(lat), 3: "E" if lon >= 0 else "W", 4: degrees(lon)}
    Image.new("RGB", (64, 48), "navy").save(path, exif=exif.tobytes())


def item(path, lat, lon):
    photo = FileItem()
    photo.name = photo.display_name = os.path.basename(path)
    photo.full_src = str(path)
    photo.metadata = {"gps_lat": lat, "gps_lon": lon}
    return photo


@pytest.fixture
def view(qtbot, monkeypatch):
    opened = []
    monkeypatch.setattr(photo_map, "open_file", opened.append)
    widget = PhotoMapWidget()
    widget.opened = opened
    qtbot.addWidget(widget)
    widget.resize(900, 600)
    widget.show()
    widget.activateWindow()
    widget.setFocus()
    qtbot.waitUntil(widget.hasFocus)
    return widget


@pytest.fixture
def photo(tmp_path):
    def make(name, lat, lon):
        path = tmp_path / name
        path.write_bytes(b"picture")
        return item(path, lat, lon)
    return make


def spot(view, lat, lon):
    return view.place(*project(lat, lon)).toPoint()


def click(view, group):
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=view.place(group.x, group.y).toPoint())


def roll(view, notches, at):
    place = QPointF(at)
    QApplication.sendEvent(view, QWheelEvent(
        place, view.mapToGlobal(place), QPoint(), QPoint(0, 120 * notches), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


# ── In the window, after a scan ──────────────────────────────────────────────
@pytest.fixture
def window(qapp, qtbot, monkeypatch):
    from unifile.main_window import UniFile

    monkeypatch.setattr("unifile.config._cached_font_size", 13)
    monkeypatch.setattr("unifile.win_properties.read_shell_properties", lambda _path: {})     # starts PowerShell
    window = UniFile()
    qtbot.addWidget(window)
    window.resize(1280, 690)
    window.show()
    window.cmb_op.setCurrentIndex(window.OP_FILES)
    window.chk_llm.setChecked(False)
    return window


def scan(qtbot, window, folder):
    window._content_stack.setCurrentIndex(0)
    window._hide_empty_state()
    window._scan_files(str(folder))
    with qtbot.waitSignal(window.worker.finished, timeout=60_000):
        pass
    qtbot.wait(50)


def names_on_map(window):
    return sorted(photo.name for photo in window.map_widget._items)


def test_scanned_photos_show_on_the_map_and_open(qtbot, window, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(photo_map, "open_file", opened.append)
    pictures = tmp_path / "pictures"
    pictures.mkdir()
    take_photo(pictures / "farm.jpg", KANSAS)
    take_photo(pictures / "reef.jpg", (-18.2861, 147.7))
    take_photo(pictures / "indoors.jpg")
    take_photo(pictures / "no signal.jpg", (0, 0))

    scan(qtbot, window, pictures)
    assert len(window.file_items) == 4
    assert window.btn_map_toggle.isVisible()
    window.btn_map_toggle.click()
    view = window.map_widget
    assert view.isVisible() and not window.tbl.isVisible()
    assert view.visibleRegion().boundingRect().height() == view.height() >= 360     # on a 1280 by 690 screen
    assert names_on_map(window) == ["farm.jpg", "reef.jpg"]
    for name, position in (("farm.jpg", KANSAS), ("reef.jpg", (-18.2861, 147.7))):
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=spot(view, *position))
        assert os.path.samefile(opened[-1], pictures / name)
    assert len(opened) == 2


def test_scanned_iphone_photos_show_on_the_map(qtbot, window, tmp_path):
    pytest.importorskip("pillow_heif")
    take_photo(tmp_path / "IMG_0001.HEIC", PARIS)
    scan(qtbot, window, tmp_path)
    window.btn_map_toggle.click()
    assert names_on_map(window) == ["IMG_0001.HEIC"]
    assert window.map_widget._points[0] == pytest.approx(project(*PARIS), abs=1e-6)


def test_an_open_map_follows_the_next_scan(qtbot, window, tmp_path):
    folders = {name: tmp_path / name for name in ("first", "second", "plain", "empty")}
    for folder in folders.values():
        folder.mkdir()
    take_photo(folders["first"] / "one.jpg", KANSAS)
    take_photo(folders["second"] / "two.jpg", PARIS)
    take_photo(folders["plain"] / "three.jpg")

    for without in ("plain", "empty"):
        scan(qtbot, window, folders["first"])
        window.btn_map_toggle.click()
        scan(qtbot, window, folders["second"])
        assert window.map_widget.isVisible() and names_on_map(window) == ["two.jpg"]
        scan(qtbot, window, folders[without])
        assert not window.btn_map_toggle.isVisible() and not window.btn_map_toggle.isChecked()
        assert not window.map_widget.isVisible() and window.tbl.isVisible()


def contrast(one, other):
    def light(color):
        parts = (part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4
                 for part in (color.redF(), color.greenF(), color.blueF()))
        return sum(part * weight for part, weight in zip(parts, (0.2126, 0.7152, 0.0722), strict=True))
    high, low = sorted((light(QColor(one)), light(QColor(other))), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_the_map_follows_a_theme_change_and_stays_readable(qapp, window):
    view = window.map_widget
    window.btn_map_toggle.show()
    window.file_items = [item(f"C:/photos/{number}.jpg", 38.5, -98 + number / 1000) for number in range(3)]
    window.btn_map_toggle.click()
    view._look_at(*project(38.5, -98), 7)
    for name, theme in THEMES.items():
        window._on_theme_changed(name)
        qapp.processEvents()
        shown = view.grab().toImage()
        ratio = shown.devicePixelRatio()
        marker = view.place(view.groups()[0].x, view.groups()[0].y)
        land = shown.pixelColor(((spot(view, 38.2, -98.9)).toPointF() * ratio).toPoint())
        assert land == QColor(theme["btn_bg"]), name
        edge = shown.pixelColor(((marker + QPointF(10, 0)) * ratio).toPoint())
        assert edge == QColor(theme["accent"]), name
        assert contrast(view._marker_text, edge) >= 4.5, name
        for ground in (land, view._water):
            assert contrast(view._text, ground) >= 4.5, name    # city names
            assert contrast(view._ring, ground) >= 3, name      # the line around a marker
        for button in (view.btn_zoom_in, view.btn_zoom_out, view.btn_fit):
            assert theme["bg"] in view.styleSheet() and contrast(theme["fg"], theme["bg"]) >= 4.5, button.text()


# ── Where things are ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("lat, lon", [(0, 0), KANSAS, (-54.8, -68.3), (71.0, 179.9), (-17.7, -179.9), (85, 12.5), (-85, -1)])
def test_a_projected_place_comes_back_as_itself(lat, lon):
    x, y = project(lat, lon)
    back = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y)))), x * 360 - 180     # the usual Web Mercator inverse
    assert back == pytest.approx((lat, lon), abs=1e-9)


def test_the_poles_stay_on_the_map(view, photo):
    assert project(90, 0) == pytest.approx((0.5, 0)) and project(-90, 0) == pytest.approx((0.5, 1))
    view.load_markers([photo("north.jpg", 90, 10), photo("south.jpg", -90, 10)])
    assert len(view.on_screen()) == 2
    for _, place in view.on_screen():
        assert QRectF(view.rect()).adjusted(-0.01, -0.01, 0.01, 0.01).contains(place)


@pytest.mark.parametrize("lat, lon", [
    (None, None), (12, None), ("north", "west"), (math.nan, 5), (5, math.nan), (math.inf, 5), (5, -math.inf),
    (90.1, 5), (-91, 5), (5, 180.5), (5, -181), (0, 0), (0.0, -0.0), ([1], {}),
])
def test_unusable_positions_are_left_out(view, photo, lat, lon):
    bad = photo("bad.jpg", lat, lon)
    assert not view.has_gps_items([bad])
    view.load_markers([bad, photo("good.jpg", *KANSAS)])
    assert [shown.name for shown in view._items] == ["good.jpg"]
    view.load_markers([bad])
    assert view.groups() == []
    view.grab()


def test_items_without_metadata_are_left_out(view, photo):
    plain = FileItem()
    plain.metadata = None
    assert not view.has_gps_items([]) and not view.has_gps_items([plain, FileItem()])
    assert view.has_gps_items([plain, photo("equator.jpg", 0, 9.45)])
    view.load_markers([])
    view.grab()
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Escape):
        QTest.keyClick(view, key)
    assert "No photos to show here" in view.accessibleDescription()


def test_photos_on_both_sides_of_the_date_line_are_neighbors(view, photo):
    view.load_markers([photo("west.jpg", -17, 179.5), photo("east.jpg", -17, -179.5)])
    west, east = spot(view, -17, 179.5), spot(view, -17, -179.5)
    assert view.rect().contains(west) and view.rect().contains(east)
    assert CLUSTER_PX < east.x() - west.x() < 700 and view._zoom > 6     # side by side and close up
    for _ in range(5):
        view.btn_zoom_out.click()
    assert [len(group.photos) for group in view.groups()] == [2]


def test_the_outlines_know_land_from_water():
    world = load_world()
    assert os.path.getsize(photo_map.MAP_FILE) < 1_000_000
    assert "Natural Earth 5.1.2, public domain" in world["source"]

    def inside(layer, lat, lon):
        x, y = project(lat, lon)
        return any(shape.fill.contains(QPointF(x * world["units"], y * world["units"])) for shape in layer_shapes(layer))

    for place in (KANSAS, PARIS, (-25, 134), (-1.3, 36.8), (65, 100), (-80, 90), (21.4, -157.95), (66.5, 179), (66.5, -179)):
        assert inside("land", *place), place
    for place in ((0, -150), (30, -45), (60, -86), (43, 34), (-40, 80), (80, -170)):
        assert not inside("land", *place), place
    assert inside("lakes", 47.7, -87.5) and not inside("lakes", *KANSAS)     # Lake Superior
    names = {name: (x / world["units"], y / world["units"]) for _, x, y, name in world["places"]}
    assert names["Paris"] == pytest.approx(project(*PARIS), abs=0.0005)


# ── Groups ───────────────────────────────────────────────────────────────────
def test_photos_near_each_other_share_a_marker_until_the_map_is_close_enough(view, photo):
    view.load_markers([photo("a.jpg", 38.50, -98), photo("b.jpg", 38.52, -98), photo("paris.jpg", *PARIS)])
    assert sorted(len(group.photos) for group in view.groups()) == [1, 2]
    together = next(group for group in view.groups() if len(group.photos) == 2)
    click(view, together)
    assert view.opened == [] and len(view.on_screen()) == 2      # zoomed in on the two
    assert [len(group.photos) for group in view.groups()] == [1, 1, 1]
    view.btn_fit.click()
    assert sorted(len(group.photos) for group, _ in view.on_screen()) == [1, 2]


@pytest.mark.parametrize("level", range(0, MAX_ZOOM + 1, 3))
def test_every_photo_is_in_one_group_and_markers_never_overlap(level):
    chance = random.Random(level)
    points = [project(chance.gauss(38, 12), (chance.gauss(175, 20) + 180) % 360 - 180) for _ in range(1500)]
    points += [project(38.5 + chance.gauss(0, 0.002), -98 + chance.gauss(0, 0.002)) for _ in range(500)]
    reach = CLUSTER_PX / (256 * 2 ** level)
    groups = group_photos(points, reach)
    assert sorted(index for group in groups for index in group.photos) == list(range(2000))
    for number, one in enumerate(groups):
        for other in groups[number + 1:]:
            across = abs(one.x - other.x)
            assert math.hypot(min(across, 1 - across), one.y - other.y) >= reach


def test_photos_from_one_spot_are_listed(view, photo):
    view.load_markers([photo(f"beach {number}.jpg", 27.3364, -82.5307) for number in (3, 1, 2)])
    click(view, view.groups()[0])
    rows = view.lst_spot
    assert view.spot_panel.isVisible() and rows.hasFocus() and view.lbl_spot.text() == "3 photos taken here"
    assert [rows.item(row).text() for row in range(rows.count())] == ["beach 1.jpg", "beach 2.jpg", "beach 3.jpg"]
    QTest.keyClick(rows, Qt.Key.Key_Down)
    assert rows.currentRow() == 1
    QTest.keyClick(rows, Qt.Key.Key_Return)
    assert rows.currentRow() == 1
    QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=rows.visualItemRect(rows.item(2)).center())
    assert [os.path.basename(path) for path in view.opened] == ["beach 2.jpg", "beach 3.jpg"]
    QTest.keyClick(rows, Qt.Key.Key_Escape)
    assert not view.spot_panel.isVisible() and view.hasFocus()
    QTest.keyClick(view, Qt.Key.Key_Return)     # the marker is still the current one
    assert view.spot_panel.isVisible()
    before = spot(view, 27.3364, -82.5307)
    QTest.mousePress(view.lbl_spot, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    QTest.mouseMove(view.lbl_spot, QPoint(65, 45))
    QTest.mouseRelease(view.lbl_spot, Qt.MouseButton.LeftButton, pos=QPoint(65, 45))
    assert spot(view, 27.3364, -82.5307) == before      # the map under the list stays put
    QTest.keyClick(view.btn_close_spot, Qt.Key.Key_Return)
    assert not view.spot_panel.isVisible()


# ── Opening ──────────────────────────────────────────────────────────────────
def test_a_double_click_opens_a_photo_once(view, photo):
    view.load_markers([photo("one.jpg", *KANSAS)])
    for part in (QTest.mousePress, QTest.mouseRelease, QTest.mouseDClick, QTest.mouseRelease):
        part(view, Qt.MouseButton.LeftButton, pos=spot(view, *KANSAS))
    assert view.opened == [view._items[0].full_src]


def test_a_moved_photo_opens_from_its_new_place(view, photo, tmp_path):
    moved = photo("one.jpg", *KANSAS)
    moved.full_dst = str(tmp_path / "Images" / "farm.jpg")
    moved.status = "Done"
    view.load_markers([moved])
    click(view, view.groups()[0])       # a preview says Done too, but moves nothing
    os.renames(moved.full_src, moved.full_dst)
    click(view, view.groups()[0])
    os.renames(moved.full_dst, moved.full_src)      # undone
    click(view, view.groups()[0])
    assert view.opened == [moved.full_src, moved.full_dst, moved.full_src]


def test_a_photo_that_is_gone_says_so(qtbot, view, photo):
    view.load_markers([photo("gone.jpg", *KANSAS)])
    os.remove(view._items[0].full_src)
    with qtbot.waitSignal(view.problem) as problem:
        click(view, view.groups()[0])
    assert view.opened == [] and "gone.jpg" in problem.args[0]
    assert view.lbl_notice.isVisible() and view.lbl_notice.text() == problem.args[0]


# ── Moving around ────────────────────────────────────────────────────────────
def test_the_wheel_zooms_around_the_pointer(view, photo):
    view.load_markers([photo("one.jpg", *KANSAS), photo("two.jpg", *PARIS)])
    pointer = spot(view, *KANSAS) + QPoint(3, 2)
    before = view.place(*project(38, -97)) - QPointF(pointer)
    roll(view, 2, pointer)
    after = view.place(*project(38, -97)) - QPointF(pointer)
    assert after.x() == pytest.approx(before.x() * 2, abs=0.01) and after.y() == pytest.approx(before.y() * 2, abs=0.01)


def test_dragging_moves_the_map_and_opens_nothing(view, photo):
    view.load_markers([photo("one.jpg", *KANSAS)])
    start = spot(view, *KANSAS)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    for step in (20, 60, 120):
        QTest.mouseMove(view, start + QPoint(step, -step // 2))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=start + QPoint(120, -60))
    assert view.opened == [] and (spot(view, *KANSAS) - start - QPoint(120, -60)).manhattanLength() <= 2
    view.resize(950, 620)       # a new size keeps the place that was picked
    assert view.place(*project(*KANSAS)).x() == pytest.approx(475 + 120, abs=2)


def test_zoom_and_pan_stop_at_the_ends_of_the_map(view, photo):
    view.load_markers([photo("one.jpg", *KANSAS)])
    for _ in range(40):
        view.btn_zoom_in.click()
    assert view._zoom == MAX_ZOOM and view.place(*project(*KANSAS)).toPoint() == view.rect().center() + QPoint(1, 1)
    view.grab()
    for _ in range(40):
        view.btn_zoom_out.click()
    assert view._size() == pytest.approx(600)       # the whole world, top to bottom
    view.btn_zoom_in.click()
    for _ in range(20):
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
        QTest.mouseMove(view, QPoint(400, 550))
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(400, 550))
    assert view.place(0.5, 0).y() == pytest.approx(0)
    view.grab()


def test_the_map_works_from_the_keyboard(view, photo):
    view.load_markers([photo("kansas.jpg", *KANSAS), photo("paris.jpg", *PARIS), photo("sydney.jpg", -33.9, 151.2)])
    visited = []
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Left, Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Right):
        QTest.keyClick(view, key)
        visited.append(view._items[view._current].name)
        assert visited[-1] in view.accessibleDescription()
    assert {"kansas.jpg", "paris.jpg"} <= set(visited)
    QTest.keyClick(view, Qt.Key.Key_Return)
    assert [os.path.basename(path) for path in view.opened] == [visited[-1]]
    order = []
    for _ in range(4):
        order.append(QApplication.focusWidget())
        QTest.keyClick(order[-1], Qt.Key.Key_Tab)
    assert order == [view, view.btn_zoom_in, view.btn_zoom_out, view.btn_fit]


def test_the_controls_have_names_and_descriptions(view):
    controls = [view, *view.findChildren(QPushButton), *view.findChildren(QListWidget)]
    assert len(controls) == 6
    for control in controls:
        assert control.accessibleName() and control.accessibleDescription(), control


def test_a_tooltip_gives_the_name_and_folder(view, photo, tmp_path):
    view.load_markers([photo("a & b.jpg", *KANSAS)])
    place = spot(view, *KANSAS)
    QApplication.sendEvent(view, QHelpEvent(QEvent.Type.ToolTip, place, view.mapToGlobal(place)))
    assert "a &amp; b.jpg</b>" in QToolTip.text() and str(tmp_path) in QToolTip.text()
    QToolTip.hideText()


def test_ten_thousand_photos_stay_quick(view):
    chance = random.Random(1)
    photos = [item(f"C:/photos/{number}.jpg", chance.gauss(38, 8), chance.gauss(-98, 15)) for number in range(10_000)]
    view.grab()     # reads the outlines, once
    start = time.process_time()
    view.load_markers(photos)
    for _ in range(8):
        view.zoom_by(1)
        view.grab()
    assert time.process_time() - start < 3
