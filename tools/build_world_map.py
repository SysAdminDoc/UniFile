"""Turn Natural Earth's outlines into the small map file that the photo map draws.

Save the files in LAYERS from SOURCE to a folder, then run:

    python tools/build_world_map.py <that folder>

Natural Earth is in the public domain: https://www.naturalearthdata.com/about/terms-of-use/
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unifile.photo_map import MAP_FILE, project  # noqa: E402

VERSION = "5.1.2"
SOURCE = f"https://github.com/nvkelso/natural-earth-vector/tree/v{VERSION}/geojson"
LAYERS = {
    "land": "ne_50m_land.geojson",
    "lakes": "ne_50m_lakes.geojson",
    "countries": "ne_50m_admin_0_boundary_lines_land.geojson",
    "states": "ne_50m_admin_1_states_provinces_lines.geojson",
}
PLACES = "ne_10m_populated_places_simple.geojson"
UNITS = 1 << 17  # steps around the equator, about 1,000 feet each


def _features(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["features"]


def _lines(geometry: dict) -> list[list]:
    kind, coordinates = geometry["type"], geometry["coordinates"]
    if kind == "LineString":
        return [coordinates]
    return [line for part in coordinates for line in part] if kind == "MultiPolygon" else coordinates


def _steps(lon: float, lat: float) -> tuple[int, int]:
    x, y = project(lat, lon)
    return UNITS if lon >= 180 else round(x * UNITS), round(y * UNITS)


def _packed(line: list) -> list[int]:
    """Return a line as its first point followed by the step to each next point."""
    packed, last = [], (0, 0)
    for lon, lat, *_ in line:
        point = _steps(lon, lat)
        if not packed or point != last:
            packed += [point[0] - last[0], point[1] - last[1]]
            last = point
    return packed


def build(folder: Path) -> bytes:
    data: dict = {"source": f"Natural Earth {VERSION}, public domain, {SOURCE}", "units": UNITS}
    for layer, name in LAYERS.items():
        shapes = [[_packed(line) for line in _lines(feature["geometry"])] for feature in _features(folder / name)]
        data[layer] = [[line for line in shape if len(line) > 2] for shape in shapes]
    places = []
    for feature in _features(folder / PLACES):
        about = feature["properties"]
        places.append([about["min_zoom"], *_steps(about["longitude"], about["latitude"]), about["name"]])
    data["places"] = sorted(places)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return gzip.compress(text.encode("utf-8"), 9, mtime=0)


if __name__ == "__main__":
    packed = build(Path(sys.argv[1]))
    Path(MAP_FILE).write_bytes(packed)
    print(f"{MAP_FILE}: {len(packed):,} bytes")
