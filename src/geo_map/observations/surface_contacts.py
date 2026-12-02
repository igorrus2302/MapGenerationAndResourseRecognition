"""Survey exposed rock contacts and estimate orientation from their local traces."""

from __future__ import annotations

from collections import defaultdict
from itertools import pairwise
import math


TABLE_NAME = "surface_contacts"
FIELDS = ("campaign_id observation_id x_m y_m start_x_m start_y_m end_x_m end_y_m "
          "start_elevation_m end_elevation_m rock_a_id rock_b_id trace_azimuth_deg "
          "strike_deg dip_deg dip_direction_deg position_uncertainty_m observation_method survey_date").split()


def survey_patches(dimensions, survey_points):
    step = dimensions["cell_size_m"]
    width, height = dimensions["width_cells"], dimensions["height_cells"]
    patches = set()
    for point in survey_points:
        x, y = (math.floor(v / step) for v in point["position"])
        patches.update((iy, ix) for iy in range(max(0, y - 1), min(height - 1, y + 2))
                       for ix in range(max(0, x - 1), min(width - 1, x + 2)))
    return sorted(patches)


def _orientation(points, step):
    x0, y0, z0 = (sum(axis) / len(points) for axis in zip(*points))
    centered = [(x - x0, y - y0, z - z0) for x, y, z in points]
    xx = sum(x*x for x, _, _ in centered)
    yy = sum(y*y for _, y, _ in centered)
    xy = sum(x*y for x, y, _ in centered)
    determinant = xx*yy - xy*xy
    blank = dict(strike_deg=None, dip_deg=None, dip_direction_deg=None)
    if determinant <= max(1e-12, .015 * (xx + yy)**2):
        return blank
    xz = sum(x*z for x, _, z in centered)
    yz = sum(y*z for _, y, z in centered)
    gx, gy = (yy*xz - xy*yz) / determinant, (xx*yz - xy*xz) / determinant
    if max(abs(z - gx*x - gy*y) for x, y, z in centered) > max(.25, .05 * step):
        return blank
    dip = math.degrees(math.atan(math.hypot(gx, gy)))
    if dip < 3:
        return blank
    direction = round(math.degrees(math.atan2(-gx, -gy)) % 360, 3) % 360
    return dict(strike_deg=round((direction - 90) % 360, 3) % 360,
                dip_deg=round(dip, 3), dip_direction_deg=direction)


def survey_surface_contacts(sampler, patches, cover, survey_date, append):
    step = sampler.dimensions["cell_size_m"]
    segments, junctions = [], defaultdict(set)
    for iy, ix in patches:
        corners = [(ix, iy), (ix + 1, iy), (ix + 1, iy + 1), (ix, iy + 1)]
        crossings = []
        for a, b in pairwise([*corners, corners[0]]):
            left, right = sampler.cells[a], sampler.cells[b]
            rocks = tuple(sorted((left["intervals"][0]["rock_id"], right["intervals"][0]["rock_id"])))
            if rocks[0] == rocks[1] or cover in rocks:
                continue
            x, y = ((u + v + 1) * step / 2 for u, v in zip(a, b))
            z = (left.get("surface_elevation_m", 0.) + right.get("surface_elevation_m", 0.)) / 2
            crossings.append((rocks, (x, y, z)))
        if len(crossings) == 2 and crossings[0][0] == crossings[1][0]:
            rocks = crossings[0][0]
            a, b = sorted(point for _, point in crossings)
            segments.append((rocks, a, b))
            junctions[rocks, a].add(b)
            junctions[rocks, b].add(a)
    for index, (rocks, a, b) in enumerate(segments, 1):
        points = sorted(junctions[rocks, a] | junctions[rocks, b] | {a, b})
        angles = _orientation(points, step)
        trace = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 180
        append(TABLE_NAME, observation_id=f"SC-{index:04d}",
               x_m=(a[0] + b[0]) / 2, y_m=(a[1] + b[1]) / 2,
               start_x_m=a[0], start_y_m=a[1], end_x_m=b[0], end_y_m=b[1],
               start_elevation_m=a[2], end_elevation_m=b[2], rock_a_id=rocks[0], rock_b_id=rocks[1],
               trace_azimuth_deg=round(trace, 3) % 180, **angles, position_uncertainty_m=step / 2,
               observation_method="surface_contact_survey", survey_date=survey_date)
