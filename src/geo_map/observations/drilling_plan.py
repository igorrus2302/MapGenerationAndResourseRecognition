"""Place additional boreholes near anomalies in the measured surface survey."""

from __future__ import annotations

import math

from ..geology.boreholes import collar_bounds, direction, TerrainTrajectoryError
from ..geology.geophysics import CHANNELS
from ..recognition.recognition_geophysics import detect_geophysical_anomalies
from ..recognition.recognition_spatial import add_indexed_point, index_points, nearest_point, survey_radius


DEFAULT_RANDOM_FRACTION = 0.4


def _strength(row):
    return abs(row["deviation"]) / row["deviation_threshold"]


def _select_centers(anomalies, radius, target_count):
    by_channel = {
        channel: sorted((row for row in anomalies if row["method"] == channel),
                        key=lambda row: (-_strength(row), row["observation_id"]))
        for channel in (*CHANNELS, "soil")
    }
    # Start with the strongest channel, then give each channel a turn.
    channels = sorted((rows for rows in by_channel.values() if rows), key=lambda rows: -_strength(rows[0]))
    pending = [(iter(rows), index_points((), radius)) for rows in channels]
    limit = min(target_count, max(len(channels), math.ceil(target_count / 3)))
    centers = []
    while pending and len(centers) < limit:
        for rows, selected in pending[:]:
            center = next((row for row in rows if nearest_point(selected, (row["x_m"], row["y_m"]), radius) is None), None)
            if center is None:
                pending.remove((rows, selected))
                continue
            centers.append(center)
            add_indexed_point(selected, center, radius)
            if len(centers) == limit:
                break
    return centers


def target_boreholes(holes, bounds, dimensions, channels, random_fraction, soil_anomalies=(), surface_contacts=()):
    """Keep the first random holes and replace feasible later placements using measured anomalies."""
    if len(holes) < 2:
        return
    random_count = min(len(holes) - 1, max(1, math.floor(len(holes) * random_fraction + 0.5)))
    anomalies, _ = detect_geophysical_anomalies(channels, spread_multiplier=2, uncertainty_multiplier=2)
    anomalies.extend(soil_anomalies)
    anomalies = [row for row in anomalies
                 if 0 <= row["x_m"] < dimensions["width_m"] and 0 <= row["y_m"] < dimensions["height_m"]]
    if not anomalies:
        return
    radius = 1.5 * survey_radius(dimensions, max(len(soil_anomalies), 1, *(len(rows) for rows in channels.values())))
    contacts = index_points(surface_contacts, radius)
    centers = _select_centers(anomalies, radius, len(holes) - random_count)
    # Visit all centers first, then progressively fill their neighborhoods with nearby sites.
    offsets = sorted(((x, y) for x in range(-3, 4) for y in range(-3, 4) if x*x + y*y <= 9),
                     key=lambda offset: (offset[0]**2 + offset[1]**2, offset))
    candidates = [(center["x_m"] + x * radius / 3, center["y_m"] + y * radius / 3, center)
                  for x, y in offsets for center in centers]

    def feasible_sites(limits):
        (xmin, xmax), (ymin, ymax) = limits
        return ((x, y, center) for x, y, center in candidates
                if xmin <= x <= xmax and ymin <= y <= ymax
                and x < dimensions["width_m"] and y < dimensions["height_m"])

    by_bounds = {limits: feasible_sites(limits) for limits in set(bounds)}
    separation = radius / 4
    # Reserve the random locations so a later fallback also stays clear of targeted holes.
    occupied = index_points(({**hole, "observation_id": hole["hole_id"]} for hole in holes), separation)
    for index in range(random_count, len(holes)):
        sites = by_bounds[bounds[index % len(bounds)]]
        site = next((site for site in sites if nearest_point(occupied, site[:2], separation) is None), None)
        if site is None:
            continue
        x, y, center = site
        hole = holes[index]
        hole.update(x_m=x, y_m=y, target={"observation_id": center["observation_id"], "method": center["method"]})
        if hole["dip_deg"] != -90:
            nearby = nearest_point(contacts, (x, y), radius)
            if nearby:
                _, contact = nearby
                strike = contact.get("strike_deg")
                normal = ((contact["trace_azimuth_deg"] if strike is None else strike) + 90) % 360
                azimuths = (normal, (normal + 180) % 360)
                for azimuth in sorted(azimuths, key=lambda a: -((contact["x_m"] - x) * math.sin(math.radians(a))
                                                                 + (contact["y_m"] - y) * math.cos(math.radians(a)))):
                    candidate = {**hole, "azimuth_deg": azimuth}
                    try:
                        (xmin, xmax), (ymin, ymax) = collar_bounds(dimensions, candidate["depth_m"], candidate)
                    except ValueError:
                        continue
                    if xmin <= x <= xmax and ymin <= y <= ymax:
                        hole["azimuth_deg"] = azimuth
                        hole["target"]["contact_observation_id"] = contact["observation_id"]
                        break
        add_indexed_point(occupied, {**hole, "observation_id": hole["hole_id"]}, separation)



def _repair_candidates(hole, surface):
    """Enumerate nearby feasible collar positions using only the surface grid.

    Existing orientations and lengths remain fixed. Candidate order is deterministic
    and favors the original column and surrounding columns, not geophysical data.
    """
    dims=surface.dimensions;step=dims['cell_size_m'];origin=(hole['x_m'],hole['y_m'])
    (xmin,xmax),(ymin,ymax)=collar_bounds(dims,hole['depth_m'],hole)
    x0,y0=math.floor(origin[0]/step),math.floor(origin[1]/step)
    columns=[]
    for ix,iy in surface.elevations:
        lo_x,hi_x=max(xmin,ix*step),min(xmax,(ix+1)*step)
        lo_y,hi_y=max(ymin,iy*step),min(ymax,(iy+1)*step)
        if hi_x<=lo_x or hi_y<=lo_y:continue
        # Keep candidates within the interior of their column and map bounds.
        distance=math.hypot(max(lo_x-origin[0],0.,origin[0]-hi_x),max(lo_y-origin[1],0.,origin[1]-hi_y))
        columns.append((0 if (ix,iy)==(x0,y0) else 1,distance,ix,iy,lo_x,hi_x,lo_y,hi_y))
    def axis_positions(lo,hi,original):
        margin=min((hi-lo)/4,max(1e-7,step*1e-6))
        return {max(lo+margin,min(hi-margin,original)),lo+margin,(lo+hi)/2,hi-margin}
    for _,_,_,_,lo_x,hi_x,lo_y,hi_y in sorted(columns):
        candidates={(x,y) for x in axis_positions(lo_x,hi_x,origin[0]) for y in axis_positions(lo_y,hi_y,origin[1])}
        yield from sorted(candidates,key=lambda xy:(math.dist(xy,origin),xy))


def validate_or_repair_holes(holes, surface, *, manual=False):
    """Repair only geometrically invalid automatic plans before collecting data."""
    adjustments=[]
    occupied={(round(h['x_m'],6),round(h['y_m'],6)) for h in holes}
    for hole in holes:
        try:
            surface.validate(hole)
            continue
        except TerrainTrajectoryError as error:
            if manual:
                # A manually specified trajectory must not be silently altered.
                raise
            reason=str(error)
        old=(hole['x_m'],hole['y_m'])
        for x,y in _repair_candidates(hole,surface):
            if (round(x,6),round(y,6)) in occupied:continue
            candidate={**hole,'x_m':x,'y_m':y}
            try:surface.validate(candidate)
            except TerrainTrajectoryError:continue
            occupied.discard((round(old[0],6),round(old[1],6)))
            occupied.add((round(x,6),round(y,6)))
            # A shifted automatic collar is no longer the original target placement.
            targeted=hole.pop('target',None) is not None
            hole.update(x_m=x,y_m=y)
            adjustments.append({'hole_id':hole['hole_id'],'original_x_m':old[0],'original_y_m':old[1],
                'adjusted_x_m':x,'adjusted_y_m':y,'shift_m':math.dist(old,(x,y)),'reason':reason,
                'originally_targeted':targeted})
            break
        else:
            raise TerrainTrajectoryError(f"{hole['hole_id']}: не найдено допустимое устье при заданной длине и наклоне")
    return adjustments


def finish_at_bottom(holes, surface, *, manual=False):
    """Complete an already planned synthetic trajectory at the common bottom.

    Keep collars and azimuths, and increase inclination only when the original
    automatic geometry would cross the side of the model or emerge into air.
    This operation uses terrain geometry only, not mineral data.
    """
    adjustments = []
    for hole in holes:
        original_dip = hole['dip_deg']
        collar_depth = surface.collar_depth(hole)
        vertical_span = surface.dimensions['depth_m'] - collar_depth
        if vertical_span <= 0:
            raise TerrainTrajectoryError(f"{hole['hole_id']}: нет породы между устьем и дном карты")
        dips = [original_dip] if manual else [original_dip, *range(math.ceil(original_dip)-1, -91, -1)]
        failure = None
        for dip in dips:
            candidate = {**hole, 'dip_deg': dip}
            candidate['depth_m'] = vertical_span / direction(candidate)[2]
            try:
                surface.validate(candidate)
            except ValueError as exc:
                failure = exc
                continue
            hole.update(dip_deg=dip, depth_m=candidate['depth_m'])
            if dip != original_dip:
                adjustments.append({'hole_id': hole['hole_id'], 'original_dip_deg': original_dip,
                                    'adjusted_dip_deg': dip, 'reason': 'Геометрия границ карты и рельефа'})
            break
        else:
            raise TerrainTrajectoryError(f"{hole['hole_id']}: нет допустимой траектории до дна") from failure
    return adjustments
