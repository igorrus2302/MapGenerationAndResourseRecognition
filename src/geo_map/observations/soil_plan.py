"""Densify the soil survey around measured groups of elevated assays."""

from __future__ import annotations

from collections import Counter, defaultdict
import math

from ..recognition.recognition import _soil_anomalies
from ..recognition.recognition_spatial import add_indexed_point, index_points, nearest_point
from .observation_tools import surface_grid_shape


def supported_soil_anomalies(rows, dimensions, point_count):
    columns, bands = surface_grid_shape(dimensions, point_count)
    spacing = dimensions["width_m"] / columns, dimensions["height_m"] / bands
    radius = 1.15 * math.hypot(*spacing)
    _, anomalies = _soil_anomalies(rows, {}, Counter())
    groups = defaultdict(list)
    for row in anomalies:
        x, y, _ = row["center_xyz_m"]
        groups[row["analyte"], row["unit"]].append({
            "observation_id": row["site_id"], "method": "soil", "x_m": x, "y_m": y,
            "deviation": row["peak_result"], "deviation_threshold": row["threshold"],
        })
    supported = []
    for signals in groups.values():
        grid = index_points(signals, radius)
        for row in signals:
            nearby = nearest_point(grid, (row["x_m"], row["y_m"]), radius,
                                   lambda other: other["observation_id"] != row["observation_id"])
            if nearby:
                supported.append((row, nearby[1]))
    supported.sort(key=lambda pair: (-pair[0]["deviation"] / pair[0]["deviation_threshold"], pair[0]["observation_id"]))
    return supported, spacing


def infill_soil_points(base_points, rows, dimensions, limit):
    supported, (dx, dy) = supported_soil_anomalies(rows, dimensions, len(base_points))
    separation = min(dx, dy) / 3
    occupied = index_points(({**row, "observation_id": row["sample_id"]} for row in base_points), separation)
    results = []
    offsets = [(0., 0.), (dx / 2, 0), (-dx / 2, 0), (0, dy / 2), (0, -dy / 2)]
    for ox, oy in offsets:
        for base, neighbor in supported:
            x = (base["x_m"] + neighbor["x_m"]) / 2 if not ox and not oy else base["x_m"] + ox
            y = (base["y_m"] + neighbor["y_m"]) / 2 if not ox and not oy else base["y_m"] + oy
            if not (0 <= x < dimensions["width_m"] and 0 <= y < dimensions["height_m"]):
                continue
            if nearest_point(occupied, (x, y), separation):
                continue
            identifier = f"SG-I{len(results) + 1:04d}"
            results.append({"sample_id": identifier, "x_m": x, "y_m": y})
            add_indexed_point(occupied, {**results[-1], "observation_id": identifier}, separation)
            if len(results) == limit:
                return results
    return results
