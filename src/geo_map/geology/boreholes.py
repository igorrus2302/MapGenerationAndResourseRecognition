"""Straight boreholes in local coordinates; distances are measured along the core."""

from __future__ import annotations

import math
from typing import Any


def orientation(settings: dict[str, Any]) -> dict[str, float]:
    values = {"azimuth_deg": settings.get("azimuth_deg", 0), "dip_deg": settings.get("dip_deg", -90)}
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{key}: требуется конечное число")
    if not 0 <= values["azimuth_deg"] < 360:
        raise ValueError("azimuth_deg должен лежать в [0, 360)")
    if not -90 <= values["dip_deg"] < 0:
        raise ValueError("dip_deg должен лежать в [-90, 0): бурение направлено вниз")
    if math.radians(values["dip_deg"]) == 0:
        raise ValueError("dip_deg слишком мал для расчёта траектории")
    return values


def direction(hole: dict[str, Any]) -> tuple[float, float, float]:
    """Azimuth is clockwise from +Y (north), dip is negative below horizontal."""
    azimuth, dip = math.radians(hole.get("azimuth_deg", 0)), math.radians(hole.get("dip_deg", -90))
    horizontal = 0.0 if hole.get("dip_deg", -90) == -90 else math.cos(dip)
    x, y = horizontal * math.sin(azimuth), horizontal * math.cos(azimuth)
    # Cardinal directions must not drift into an adjacent column at its boundary.
    return (0.0 if abs(x) < 1e-15 else x, 0.0 if abs(y) < 1e-15 else y, -math.sin(dip))


def point(hole: dict[str, Any], measured_depth_m: float) -> tuple[float, float, float]:
    dx, dy, dz = direction(hole)
    return hole["x_m"] + dx * measured_depth_m, hole["y_m"] + dy * measured_depth_m, dz * measured_depth_m


def validate_trajectory(hole: dict[str, Any], dimensions: dict[str, Any], *, collar_depth: float = 0.) -> None:
    """Endpoints suffice to check a straight line against the rectangular map."""
    if not (0 <= hole["x_m"] < dimensions["width_m"] and 0 <= hole["y_m"] < dimensions["height_m"]):
        raise ValueError(f"{hole['hole_id']}: устье скважины выходит за границы карты")
    end = point(hole, hole["depth_m"])
    for coordinate, limit in zip(end[:2], (dimensions["width_m"], dimensions["height_m"])):
        if not -1e-9 <= coordinate <= limit + 1e-9:
            raise ValueError(f"{hole['hole_id']}: траектория скважины выходит за границы карты")
    if collar_depth + end[2] > dimensions["depth_m"] + 1e-9:
        raise ValueError(f"{hole['hole_id']}: траектория скважины выходит за границы карты")


def collar_bounds(dimensions: dict[str, Any], length: float, angles: dict[str, Any]) -> tuple[tuple[float, float], tuple[float, float]]:
    """Feasible collar rectangle for automatic placement, independent of geology."""
    dx, dy, dz = direction(angles)
    if dz * length > dimensions["depth_m"] + 1e-9:
        raise ValueError("Вертикальная глубина скважины превышает глубину истинной карты")
    bounds = []
    for delta, limit in ((dx * length, dimensions["width_m"]), (dy * length, dimensions["height_m"])):
        low, high = max(0.0, -delta), min(limit, limit - delta)
        if low >= high:
            raise ValueError("Для заданных длины и наклона скважины нет места в границах карты")
        bounds.append((low, high))
    return bounds[0], bounds[1]


def trace_edges(cuts: set[float]) -> list[float]:
    """Merge numerically simultaneous crossings without discarding thin intervals."""
    ordered = sorted(cuts)
    edges = [ordered[0]]
    for value in ordered[1:-1]:
        tolerance = 16 * max(math.ulp(value), math.ulp(edges[-1]), math.ulp(ordered[-1]))
        if value - edges[-1] > tolerance and ordered[-1] - value > tolerance:
            edges.append(value)
    return [*edges, ordered[-1]]


def horizontal_sections(hole: dict[str, Any], dimensions: dict[str, Any], from_m: float, to_m: float):
    """Exact intervals of the straight trajectory inside each horizontal column."""
    vx, vy, _ = direction(hole)
    step = dimensions['cell_size_m']
    cuts = {from_m, to_m}
    for origin, velocity in ((hole['x_m'], vx), (hole['y_m'], vy)):
        if velocity == 0:
            continue
        low, high = sorted((origin + from_m * velocity, origin + to_m * velocity))
        for index in range(math.floor(low / step) + 1, math.ceil(high / step)):
            crossing = (index * step - origin) / velocity
            if from_m < crossing < to_m:
                cuts.add(crossing)
    edges = trace_edges(cuts)
    for start, end in zip(edges, edges[1:]):
        x, y, _ = point(hole, (start + end) / 2)
        # Terminal or diagonal boundary crossings may round by a few ulps.
        x = min(math.nextafter(dimensions['width_m'], -math.inf), max(0., x))
        y = min(math.nextafter(dimensions['height_m'], -math.inf), max(0., y))
        yield start, end, (math.floor(x / step), math.floor(y / step))


class TerrainTrajectoryError(ValueError):
    """A rectangularly valid plan intersects air or extends below the model."""


class SurfaceGeometry:
    """Physical feasibility in the synthetic stepped terrain, with no ore inputs."""

    def __init__(self, dimensions: dict[str, Any], elevations: dict[tuple[int, int], float]):
        self.dimensions = dimensions
        self.elevations = elevations

    def collar_depth(self, hole):
        step = self.dimensions['cell_size_m']
        return -self.elevations[math.floor(hole['x_m']/step), math.floor(hole['y_m']/step)]

    def check_bottom(self, hole, collar_depth, to_m):
        if collar_depth + to_m * direction(hole)[2] > self.dimensions['depth_m'] + 1e-9:
            raise TerrainTrajectoryError(f"{hole['hole_id']}: траектория опускается ниже дна модели")

    def check_entry(self, hole, collar_depth, start, column):
        if collar_depth + start * direction(hole)[2] < -self.elevations[column] - 1e-9:
            raise TerrainTrajectoryError(f"{hole['hole_id']}: траектория выходит над поверхностью рельефа")

    def validate(self, hole):
        collar_depth = self.collar_depth(hole)
        self.check_bottom(hole, collar_depth, hole['depth_m'])
        validate_trajectory(hole, self.dimensions, collar_depth=collar_depth)
        # Depth increases monotonically. The shallowest point in each crossed
        # column suffices to check its constant surface elevation.
        for start, _, column in horizontal_sections(hole, self.dimensions, 0., hole['depth_m']):
            self.check_entry(hole, collar_depth, start, column)
