"""Plan shallow trench routes from measured surface observations."""

from __future__ import annotations

from collections import Counter
import math
from statistics import mean

from ..recognition.recognition import _soil_anomalies
from ..recognition.recognition_geophysics import detect_geophysical_anomalies
from ..recognition.recognition_spatial import index_points, nearest_point, survey_radius
from .geophysical_observations import GEOPHYSICAL_TABLES
from .observation_tools import surface_grid_shape


def _xy(row):
    return row["x_m"], row["y_m"]


def _soil_direction(point, neighbors):
    """Estimate the normal to an elongated group of soil anomalies."""
    points = [_xy(row) for row in neighbors if row["analyte"] == point["analyte"]
              and row["unit"] == point["unit"]]
    if len(points) < 3:
        return None
    mx, my = map(mean, zip(*points))
    xx = sum((x - mx)**2 for x, _ in points)
    yy = sum((y - my)**2 for _, y in points)
    xy = sum((x - mx) * (y - my) for x, y in points)
    if math.hypot(xx - yy, 2 * xy) <= (xx + yy) / 3:
        return None
    strike = 0.5 * math.atan2(2 * xy, xx - yy)
    return -math.sin(strike), math.cos(strike)


def _fit_route(position, direction, length, extent):
    """Keep the observation on the route and shift the midpoint to fit the map."""
    low, high = -math.inf, math.inf
    for coord, velocity, limit in zip(position, direction, extent):
        if abs(velocity) < 1e-12:
            continue
        a, b = sorted((-coord / velocity, (limit - coord) / velocity))
        low, high = max(low, a), min(high, b)
    if high - low < length - 1e-9:
        return None
    half = length / 2
    center = max(low + half, min(0., high - half))
    return tuple(tuple(max(0., min(limit, coord + distance * velocity))
                       for coord, velocity, limit in zip(position, direction, extent))
                 for distance in (center - half, center + half))


def _route_midpoint(route):
    return tuple((left + right) / 2 for left, right in zip(*route))


def plan_trenches(dimensions, settings, tables, regular_paths):
    """Keep the regular plan's count and maximum feasible route length."""
    extent = dimensions["width_m"], dimensions["height_m"]
    width, height = extent
    radius = max(dimensions["cell_size_m"], survey_radius(dimensions, max(
        1, len(tables["terrain_observations"]), *(len(tables[t]) for t in GEOPHYSICAL_TABLES.values()))))
    contact_radius = 2 * radius
    angle = math.radians(settings.get("azimuth_deg", 90))
    default_direction = math.sin(angle), math.cos(angle)
    regular = [((row["start_x_m"], row["start_y_m"]), (row["end_x_m"], row["end_y_m"])) for row in regular_paths]
    length = max(math.dist(*route) for route in regular)

    def inside(row):
        x, y = _xy(row)
        return 0 <= x < width and 0 <= y < height

    outcrops = sorted(filter(inside, tables["outcrop_observations"]), key=lambda row: row["observation_id"])
    outcrop_grid = index_points(outcrops, contact_radius)
    soil_rows = tables["surface_geochemistry"]
    _, anomalies = _soil_anomalies(soil_rows, {}, Counter())
    soil = [{**row, "x_m": row["center_xyz_m"][0], "y_m": row["center_xyz_m"][1],
             "observation_id": row["site_id"]} for row in anomalies]
    soil = sorted(filter(inside, soil), key=lambda row: (row["analyte"], row["site_id"]))
    soil_radius = max(contact_radius, 2 * survey_radius(dimensions, max(1, len({r["sample_id"] for r in soil_rows}))))
    soil_grid = index_points(soil, soil_radius)
    channels = {method: tables[table] for method, table in GEOPHYSICAL_TABLES.items()}
    geophysics, _ = detect_geophysical_anomalies(channels, spread_multiplier=2, uncertainty_multiplier=2)
    geophysics_grid = {
        method: index_points((r for r in geophysics if r["method"] == method and inside(r)), contact_radius)
        for method in GEOPHYSICAL_TABLES
    }
    terrain = index_points((row for row in tables["terrain_observations"] if row.get("slope_deg") is not None), contact_radius)

    def support(position):
        return {
            "outcrop": nearest_point(outcrop_grid, position, contact_radius),
            "soil": nearest_point(soil_grid, position, soil_radius),
            **{name: nearest_point(grid, position, contact_radius) for name, grid in geophysics_grid.items()},
        }

    candidates = [(_xy(row), None, "outcrop") for row in outcrops]
    mapped_contacts = [row for row in tables.get("surface_contacts", ()) if inside(row)]
    for row in mapped_contacts:
        strike = row.get("strike_deg")
        angle = math.radians((row["trace_azimuth_deg"] if strike is None else strike) + 90)
        candidates.append((_xy(row), (math.sin(angle), math.cos(angle)), "mapped_contact"))
    mapped_grid = index_points(mapped_contacts, contact_radius)
    for row in outcrops:
        other = nearest_point(outcrop_grid, _xy(row), contact_radius,
                              lambda r: r["observed_rock_id"] != row["observed_rock_id"] and _xy(r) != _xy(row))
        if other:
            distance, neighbor = other
            a, b = _xy(row), _xy(neighbor)
            midpoint = _route_midpoint((a, b))
            if not nearest_point(mapped_grid, midpoint, contact_radius):
                candidates.append((midpoint, tuple((v - u) / distance for u, v in zip(a, b)), "contact"))
    for row in soil:
        x, y = _xy(row)
        cell_x, cell_y = math.floor(x / soil_radius), math.floor(y / soil_radius)
        neighbors = [r for i in range(cell_x - 1, cell_x + 2) for j in range(cell_y - 1, cell_y + 2)
                     for r in soil_grid.get((i, j), ()) if math.dist((x, y), _xy(r)) <= soil_radius]
        candidates.append(((x, y), _soil_direction(row, neighbors), "soil"))

    def route_at(position, direction=None):
        if direction is not None:
            route = _fit_route(position, direction, length, extent)
            if route is not None:
                return route
        return _fit_route(position, default_direction, length, extent)

    def slope_penalty(route):
        points = (*route, _route_midpoint(route))
        observed = [nearest_point(terrain, p, contact_radius) for p in points]
        return min(1., max((row["slope_deg"] for _, row in filter(None, observed)), default=0.) / 30)

    ranked = []
    for center, direction, reason in candidates:
        route = route_at(center, direction)
        if route is None:
            continue
        nearby = support(center)
        score = {"mapped_contact": 2.2, "contact": 1.5}.get(reason, 0.)
        if nearby["outcrop"]:
            score += 1 - 0.5 * nearby["outcrop"][0] / contact_radius
        if nearby["soil"]:
            distance, row = nearby["soil"]
            score += min(3., row["peak_result"] / row["threshold"]) * (1 - 0.7 * distance / soil_radius)
        score += 0.5 * bool(nearby["gamma"]) + 0.25 * bool(nearby["magnetic"]) - slope_penalty(route)
        ranked.append((score, route, center, direction, reason))
    ranked.sort(key=lambda item: (-item[0], item[2], item[4]))
    cols, rows = surface_grid_shape(dimensions, 64)
    coverage = [route_at((width * (i + 0.5) / cols, height * (j + 0.5) / rows))
                for i in range(cols) for j in range(rows)]

    def background_rank(route):
        checks = [support(tuple(a + (b - a) * f for a, b in zip(*route))) for f in (0., .25, .5, .75, 1.)]
        signals = sum(weight * bool(nearby[name]) for nearby in checks
                      for name, weight in (("soil", 3), ("gamma", 2), ("magnetic", 2), ("outcrop", 1)))
        distance = min((math.dist(_route_midpoint(route), item[2]) for item in ranked), default=0.)
        return signals, slope_penalty(route), -distance

    limit = len(regular_paths)
    if not ranked:
        control = min(range(limit), key=lambda i: background_rank(regular[i])) if limit > 1 else None
        return [{**row, "placement": "background" if i == control else "coverage"}
                for i, row in enumerate(regular_paths)]

    background = min(filter(None, coverage), key=background_rank) if limit > 1 else None
    separation = min(max(contact_radius, length / 3), min(extent) / 3)
    chosen = []
    occupied = [_route_midpoint(background)] if background else []

    def add(route, reason, min_distance=separation):
        if route is None or len(chosen) >= limit - bool(background):
            return
        midpoint = _route_midpoint(route)
        if all(math.dist(midpoint, point) >= min_distance for point in occupied):
            chosen.append((route, reason))
            occupied.append(midpoint)
            return True

    distinct_zones = []
    zone_spacing = min(2 * separation, min(extent) / 2)
    for _, route, center, normal, reason in ranked:
        if add(route, reason, zone_spacing):
            distinct_zones.append((center, normal, reason))
        if len(chosen) >= limit - bool(background):
            break
    # When a zone has a measurable direction, sample it again further along strike.
    for center, normal, reason in distinct_zones:
        if len(chosen) >= limit - bool(background):
            break
        if normal is None or reason not in {"contact", "mapped_contact", "soil"}:
            continue
        for sign in (-1, 1):
            x = center[0] - sign * normal[1] * separation * 1.25
            y = center[1] + sign * normal[0] * separation * 1.25
            if 0 <= x < width and 0 <= y < height:
                nearby = support((x, y))
                if (nearest_point(mapped_grid, (x, y), contact_radius) if reason == "mapped_contact"
                        else nearby["soil" if reason == "soil" else "outcrop"]):
                    add(route_at((x, y), normal), "follow_up")
    for _, route, _, _, reason in ranked:
        add(route, reason)
        if len(chosen) >= limit - bool(background):
            break
    for route in regular:
        add(route, "coverage")
    if background:
        chosen.append((background, "background"))
    for route in regular:
        if len(chosen) == limit:
            break
        midpoint = _route_midpoint(route)
        if midpoint not in occupied:
            chosen.append((route, "coverage"))
            occupied.append(midpoint)

    return [{"trench_id": f"TR-{i:03d}", "start_x_m": start[0], "start_y_m": start[1],
             "end_x_m": end[0], "end_y_m": end[1], "placement": reason}
            for i, ((start, end), reason) in enumerate(chosen, 1)]
