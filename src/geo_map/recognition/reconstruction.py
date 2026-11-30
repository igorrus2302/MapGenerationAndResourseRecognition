"""Reconstruct a bounded voxel model from public expedition records only.

The grid uses a common elevation datum, not distances along inclined holes.
A positive assay locates a mineralized intersection, not a proven block of ore.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from itertools import combinations
from statistics import median
from typing import Any

from ..geology.boreholes import point as borehole_point
from .evidence_assessment import zone_assessment, load_settings, sample_quality, duplicate_quality
from ..observations.geophysical_observations import geophysical_rows
from .recognition_geometry import forecast_extensions
from .recognition_boundaries import reconstruct_boundaries, connected_to_measurements
from .prospect_profiles import is_ordinary_rule
from .resource_estimates import (CoreDensities, estimate_zone_resources, reference_densities, summarize_resources,
    load_resource_settings, reference_density_ranges, estimate_local_density, reference_density_estimate, estimate_partial_zone_resources)


@dataclass(frozen=True)
class Grid:
    width: float
    height: float
    top: float
    bottom: float
    nx: int
    ny: int
    nz: int

    @property
    def steps(self):
        return self.width / self.nx, self.height / self.ny, (self.top - self.bottom) / self.nz

    @property
    def size(self):
        return self.nx * self.ny * self.nz

    def index(self, x, y, z):
        dx, dy, dz = self.steps
        if not (0 <= x <= self.width and 0 <= y <= self.height and 0 <= z <= self.top - self.bottom):
            return None
        return self.flat(min(int(x / dx), self.nx - 1), min(int(y / dy), self.ny - 1), min(int(z / dz), self.nz - 1))

    def flat(self, x, y, z):
        return (z * self.ny + y) * self.nx + x

    def axes(self, index):
        return index % self.nx, (index // self.nx) % self.ny, index // (self.nx * self.ny)

    def center(self, index):
        return tuple((i + .5) * step for i, step in zip(self.axes(index), self.steps))

    def segment(self, a, b):
        """Split a measured straight interval at every grid boundary."""
        cuts = {0., 1.}
        for start, end, step in zip(a, b, self.steps):
            if start == end:
                continue
            low, high = sorted((start, end))
            for k in range(math.floor(low / step) + 1, math.ceil(high / step)):
                t = (k * step - start) / (end - start)
                if 0 < t < 1:
                    cuts.add(t)
        cuts = sorted(cuts)
        for lo, hi in zip(cuts, cuts[1:]):
            mid = tuple(x + (y - x) * (lo + hi) / 2 for x, y in zip(a, b))
            index = self.index(*mid)
            if index is not None:
                yield index, mid, math.dist(a, b) * (hi - lo)

    def neighbors(self, index):
        x, y, z = self.axes(index)
        for xx, yy, zz in ((x-1,y,z),(x+1,y,z),(x,y-1,z),(x,y+1,z),(x,y,z-1),(x,y,z+1)):
            if 0 <= xx < self.nx and 0 <= yy < self.ny and 0 <= zz < self.nz:
                yield self.flat(xx, yy, zz)


def _field_points(rows, field):
    return [(r['x_m'], r['y_m'], r[field]) for r in rows if r.get(field) is not None]


def _radius(width, height, count):
    return 1.5 * math.sqrt(width * height / max(1, count))


def _interpolate(points, x, y, radius):
    nearest = sorted(((math.hypot(px-x, py-y), value) for px, py, value in points), key=lambda p: p[0])[:4]
    if not nearest or nearest[0][0] > radius:
        return None
    if nearest[0][0] < 1e-7:
        return round(nearest[0][1], 4)
    weighted = [(1 / max(d, 1e-7)**2, v) for d, v in nearest if d <= radius]
    return round(sum(w*v for w,v in weighted) / sum(w for w,v in weighted), 4)


def _bracketed(xyz, positive_points, corridor, max_gap=math.inf):
    """Avoid expanding a body beyond the interval between two positive sites."""
    for a, b in combinations(positive_points, 2):
        direction = tuple(v-u for u,v in zip(a,b))
        squared_length = sum(v*v for v in direction)
        if squared_length < 1e-12 or squared_length > max_gap**2:
            continue
        fraction = sum((p-u)*v for p,u,v in zip(xyz,a,direction)) / squared_length
        if 0 <= fraction <= 1:
            projection = tuple(u+fraction*v for u,v in zip(a,direction))
            if math.dist(xyz, projection) <= corridor:
                return True
    return False


def _interpolation_limits(entries, grid, radius, corridor):
    """Adapt horizontal interpolation to observed spacing at this elevation.

    Two distinct sites must bracket a prediction. Cap the gap and corridor
    independently so clustered points and large unobserved areas cannot create
    unbounded extensions. Small campaigns retain the conservative legacy limits.
    """
    sites = defaultdict(list)
    for position, site, *_ in entries:
        sites[site].append(position[:2])
    if len(sites) < 4:
        return radius, corridor, math.inf
    centers = [tuple(sum(p[k] for p in points) / len(points) for k in (0, 1))
               for points in sites.values()]
    spacing = median(min(math.dist(p, q) for j, q in enumerate(centers) if i != j)
                     for i, p in enumerate(centers))
    nominal = math.sqrt(grid.width * grid.height / len(centers))
    spacing = max(nominal * .5, min(nominal * 1.25, spacing))
    step = max(grid.steps[:2])
    search = max(radius, min(8 * step, 1.25 * spacing))
    width = max(corridor, min(2 * step, .32 * spacing))
    gap = max(2 * radius, min(12 * step, 1.8 * spacing))
    return search, width, gap


def _valid_assay(row, failed):
    return (row.get('qc_type', 'primary') == 'primary' and row.get('qc_flag') != 'fail'
            and (row['sample_id'], row['analyte'], row['unit']) not in failed
            and row.get('result_qualifier') in (None, '', 'eq', 'lt'))


def _summarize_deposit_estimates(zones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Count distinct reconstructed components by mineral, not observations."""
    by_mineral = defaultdict(list)
    for zone in zones:
        by_mineral[zone['mineral_id']].append(zone)

    estimates = []
    for mineral_id, mineral_zones in sorted(by_mineral.items()):
        first = mineral_zones[0]
        multi_site_count = sum(len(zone['sites']) >= 2 for zone in mineral_zones)
        estimates.append({
            'mineral_id': mineral_id,
            'name': first['name'],
            'analyte': first['analyte'],
            'color': first['color'],
            'estimated_deposit_count': len(mineral_zones),
            'multi_site_zone_count': multi_site_count,
            'single_site_zone_count': len(mineral_zones) - multi_site_count,
            'zone_ids': [zone['zone_id'] for zone in mineral_zones],
            'resources': summarize_resources([zone['resources'] for zone in mineral_zones]),
        })
    return estimates


def reconstruct_map(observations: dict[str, Any], targets: list[dict[str, Any]],
                    mineral_catalog: dict[str, Any], *,
                    rock_catalog: dict[str, Any] | None = None, assessment_settings: dict | None = None,
                    resource_settings: dict | None = None) -> dict[str, Any]:
    """Build a spatial result without reading the generator configuration or true map."""
    settings = load_settings(assessment_settings)
    resource_settings = load_resource_settings(resource_settings)
    campaign, tables = observations['campaign'], observations['tables']
    width, height = campaign['width_m'], campaign['height_m']
    holes = {r['hole_id']: r for r in tables.get('borehole_collars', [])}
    trenches = {r['trench_id']: r for r in tables.get('trenches', [])}
    terrain = _field_points(tables.get('terrain_observations', []), 'surface_elevation_m')
    outcrops = tables.get('outcrop_observations', [])
    # The published collar and outcrop elevations also constrain the surface.
    elevation_points = terrain + _field_points(holes.values(), 'collar_elevation_m') + _field_points(outcrops, 'surface_elevation_m')
    for method in ('magnetic', 'gamma'):
        if not terrain:
            elevation_points += _field_points(geophysical_rows(tables, method), 'surface_elevation_m')
    surface_radius = _radius(width, height, len(elevation_points))
    def surface(x, y):
        return _interpolate(elevation_points, x, y, surface_radius)

    def collar(h):
        return h.get('collar_elevation_m') if h.get('collar_elevation_m') is not None else (surface(h['x_m'], h['y_m']) or 0.)

    # Establish vertical coverage from actual survey elevations and drilled paths.
    elevations = [p[2] for p in elevation_points] or [0.]
    top = math.ceil(round(max(elevations), 8) / 10) * 10
    lower = elevations + [collar(h) - borehole_point(h, h['total_depth_m'])[2] for h in holes.values()]
    lower += [min(elevations) - t.get('depth_m', 2.) for t in trenches.values()]
    bottom = min(top - 10, math.floor(round(min(lower), 8) / 10) * 10)
    nx = max(1, min(60, max(4, math.ceil(width / 25))))
    ny = max(1, min(60, max(4, math.ceil(height / 25))))
    nz = max(1, min(100, math.ceil((top-bottom) / 10)))
    grid = Grid(width, height, top, bottom, nx, ny, nz)
    dx, dy, dz = grid.steps
    plane = nx * ny
    surface_values = [surface(*grid.center(i)[:2]) for i in range(plane)]
    # With no elevation observations, missing terrain stays unknown, not zero.
    fields = {}
    for method, field, unit in [('magnetic', 'magnetic_anomaly_nt', 'нТл'), ('gamma', 'gamma_count_rate_cps', 'имп/с')]:
        points = _field_points(geophysical_rows(tables, method), field)
        fields[method] = {'unit': unit, 'values': [_interpolate(points, *grid.center(i)[:2], _radius(width, height, len(points))) for i in range(plane)]}

    def path_point(source, site, distance, depth=None):
        if source == 'borehole':
            x, y, z = borehole_point(site, distance)
            return x, y, top - collar(site) + z
        f = distance / site['surveyed_length_m']
        x = site['start_x_m'] + f * (site['end_x_m'] - site['start_x_m'])
        y = site['start_y_m'] + f * (site['end_y_m'] - site['start_y_m'])
        return x, y, top - (surface(x, y) or 0.) + (site.get('depth_m', 2.) if depth is None else depth)

    def pieces(source, site, start, end, depth=None):
        # Short pieces follow the interpolated terrain for horizontal trenches.
        count = math.ceil((end-start) / max(1, min(dx,dy)/2)) if source == 'trench' else 1
        for k in range(max(1, count)):
            a = path_point(source, site, start+(end-start)*k/count, depth)
            b = path_point(source, site, start+(end-start)*(k+1)/count, depth)
            yield from grid.segment(a, b)

    paths = [('borehole', holes, 'hole_id', 'borehole_lithology', 'borehole_assays'),
             ('trench', trenches, 'trench_id', 'trench_intervals', 'trench_samples')]
    rocks = {r['id']: r for r in observations.get('rock_catalog', [])}
    logs_by_slice = defaultdict(list)
    direct_logs = defaultdict(Counter)
    # Each point represents an actual logged path portion in this voxel.
    for source, sites, site_key, log_table, _ in paths:
        for row in tables.get(log_table, []):
            site = sites.get(row[site_key])
            if site is None or row['to_m'] <= row['from_m']:
                continue
            rock = row['observed_rock_id']
            rocks.setdefault(rock, {'id': rock, 'name': row.get('observed_rock_name') or rock, 'color': '#9ca3af'})
            for index, position, length in pieces(source, site, row['from_m'], row['to_m']):
                direct_logs[index][rock] += length
                logs_by_slice[index//plane].append((position, (source, row[site_key]), rock))
    for row in outcrops:
        rock = row['observed_rock_id']
        rocks.setdefault(rock, {'id': rock, 'name': row.get('observed_rock_name') or rock, 'color': '#9ca3af'})
        elevation = row.get('surface_elevation_m')
        if elevation is None:
            elevation = surface(row['x_m'], row['y_m'])
        if elevation is None:
            continue
        p = (row['x_m'], row['y_m'], top-elevation+1e-7)
        index = grid.index(*p)
        if index is not None:
            direct_logs[index][rock] += 1
            logs_by_slice[index//plane].append((p, ('outcrop', row['observation_id']), rock))

    rock_list = [rocks[key] for key in sorted(rocks)]
    rock_index = {r['id']: i+1 for i,r in enumerate(rock_list)}
    lithology, support = [0]*grid.size, [0]*grid.size
    geology_radius = min(max(width, height), max(2*max(dx,dy), _radius(width,height,len(holes)+len(trenches))))
    for index in range(grid.size):
        x,y,z = grid.center(index)
        elevation = surface_values[index%plane]
        if index in direct_logs:
            votes = direct_logs[index]
            rock = min(votes, key=lambda r: (-votes[r], r))
            lithology[index], support[index] = rock_index[rock], 2
            continue
        if elevation is not None and top-z > elevation:
            support[index] = -1  # above the estimated ground
            continue
        # One vote per independent source, with inverse-distance weighting.
        nearest = {}
        for p, site, rock in logs_by_slice[index//plane]:
            d = math.dist((x,y,z), p)
            if d <= geology_radius and (site not in nearest or d < nearest[site][0]):
                nearest[site] = (d, rock)
        if not nearest or (len(nearest) == 1 and next(iter(nearest.values()))[0] > geology_radius/2):
            continue
        votes = Counter()
        for d, rock in sorted(nearest.values(), key=lambda item: item[0])[:6]:
            votes[rock] += 1 / max(d, min(dx,dy,dz)/2)**2
        rock = min(votes, key=lambda r: (-votes[r], r))
        lithology[index], support[index] = rock_index[rock], 1

    # Density information comes only from the observation bundle and public rock catalog.
    core_densities = CoreDensities(tables.get('downhole_properties', []))
    public_rocks = observations.get('rock_catalog', []) + (rock_catalog or {}).get('rocks', [])
    density_catalog = reference_densities(public_rocks)
    density_ranges = reference_density_ranges(public_rocks)
    reference_density_by_cell = {
        index: density_catalog[rock_list[code - 1]['id']]
        for index, code in enumerate(lithology)
        if code and rock_list[code - 1]['id'] in density_catalog
    }
    cell_volume = dx * dy * dz
    mineral_rules = {r['id']: r for r in mineral_catalog['minerals']}
    positive_targets = defaultdict(list)
    for target in targets:
        if target['kind'] == 'mineralized_interval':
            positive_targets[target['mineral_id']].append(target)
    duplicate_qc = duplicate_quality(tables.get('quality_control',[]))
    failed = {key for key,flag in duplicate_qc.items() if flag=='fail'}
    zones = []
    mineral_radius = 2.5*max(dx,dy)
    # Actual core measurements are projected into the same common elevation grid.
    # For inferred blocks, use nearby same-rock data rather than the zone mean.
    density_points = defaultdict(list)
    def density_sample(row, length):
        error=row.get('density_error_g_cm3')
        sigma=error if isinstance(error,(int,float)) and math.isfinite(error) and error>=0 else 0.
        quality=settings['quality_factors'].get(row.get('qc_flag'),settings['quality_factors']['not_checked'])
        return row['density_g_cm3'],sigma,length*quality
    for hole_id, rows in core_densities.by_hole.items():
        hole=holes.get(hole_id)
        if hole is None:continue
        for row in rows:
            for index,position,length in pieces('borehole',hole,row['from_m'],row['to_m']):
                if lithology[index] and length>0:
                    sample=density_sample(row,length)
                    if sample[2]>0:density_points[index//plane,lithology[index]].append((position,hole_id,sample))
    density_cache={}
    def inferred_density(index):
        if index in density_cache:return density_cache[index]
        xyz=grid.center(index);code=lithology[index];nearest={}
        for position,hole_id,sample in density_points.get((index//plane,code),[]):
            distance=math.dist(xyz,position)
            if distance<=min(geology_radius,mineral_radius) and (hole_id not in nearest or distance<nearest[hole_id][0]):
                nearest[hole_id]=(distance,sample)
        samples=[(v,sigma,weight/max(distance,min(dx,dy,dz)/2)**2)
                 for distance,(v,sigma,weight) in sorted(nearest.values(),key=lambda item:item[0])[:6]]
        density=estimate_local_density(samples,'interpolated_core',resource_settings)
        if density is None and code:
            density=reference_density_estimate(density_ranges.get(rock_list[code-1]['id']))
        density_cache[index]=density
        return density
    corridor = math.hypot(dx,dy) / 2
    adaptive = settings.get('adaptive_interpolation', False)
    interpolation_limits = {}
    boundary_enabled = settings.get('boundary_reconstruction', False)
    boundary_diagnostics = {}
    for mineral_id, mineral_targets in sorted(positive_targets.items()):
        rule = mineral_rules[mineral_id]
        threshold = rule['grade']['display_threshold']
        target_by_sample = { (t['source'], t['site_id'], sample): t for t in mineral_targets for sample in t['sample_ids'] }
        # Store only matching, usable analyses. Non-detects above the cutoff are unknown.
        points_by_slice = defaultdict(list)
        positive_cells = defaultdict(set)
        positives_by_slice = defaultdict(list)
        anchors_by_target = defaultdict(list)
        negative_cells = set()
        negative_entries = []
        direct_grade_totals = defaultdict(lambda: [0.0, 0.0, 0.0])
        sample_lengths = defaultdict(lambda: [0.,0.,0.,0.])
        positive_density_samples=defaultdict(list)
        direct_density_totals = defaultdict(lambda: [0.0, 0.0])
        for source, sites, site_key, _, assay_table in paths:
            for row in tables.get(assay_table, []):
                if (row['analyte'], row['unit']) != (rule['mineral'], rule['grade']['unit']) or not _valid_assay(row, failed):
                    continue
                site = sites.get(row[site_key])
                if site is None or row['to_m'] <= row['from_m']:
                    continue
                target = target_by_sample.get((source, row[site_key], row['sample_id']))
                censored = row.get('result_qualifier') == 'lt'
                if censored and row.get('detection_limit', row['result_value']) >= threshold:
                    continue
                grade = row.get('detection_limit', row['result_value']) if censored else row['result_value']
                quality = settings['quality_factors'][sample_quality(row,duplicate_qc)]
                depth = (row['sampling_depth_from_m']+row['sampling_depth_to_m'])/2 if source == 'trench' else None
                sample_density = (
                    core_densities.overlap(row[site_key], row['from_m'], row['to_m'])
                    if target and source == 'borehole' else (0.0, 0.0)
                )
                if target and source=='borehole':
                    for lo,hi,measurement in core_densities.intersections(row[site_key],row['from_m'],row['to_m']):
                        for index,_,length in pieces('borehole',site,lo,hi):
                            if length>0:positive_density_samples[index].append(density_sample(measurement,length))
                for index, position, length in pieces(source, site, row['from_m'], row['to_m'], depth):
                    if length <= 0:
                        continue
                    entry = (position, (source,row[site_key]), grade, target['target_id'] if target else None, quality)
                    points_by_slice[index//plane].append(entry)
                    sample_lengths[index][0]+=length
                    sample_lengths[index][1]+=length*quality
                    if target:
                        sample_lengths[index][2]+=length
                        sample_lengths[index][3]+=length*quality
                        anchors_by_target[target['target_id']].append((index, position, grade))
                        positive_cells[index].add(target['target_id'])
                        positives_by_slice[index//plane].append(entry)
                        direct_grade_totals[index][0] += grade * length
                        direct_grade_totals[index][1] += length
                        direct_grade_totals[index][2] += grade**2*length
                        # Allocate the composite's measured density evidence in proportion
                        # to the part of the actual sample intersecting this model block.
                        portion = length / (row['to_m'] - row['from_m'])
                        direct_density_totals[index][0] += sample_density[0] * portion
                        direct_density_totals[index][1] += sample_density[1] * portion
                    else:
                        negative_cells.add(index)
                        negative_entries.append((index, position))
        predicted = {index: (2, set(ids)) for index, ids in positive_cells.items()}
        grades_by_cell = {
            index: total / length
            for index, (total, length, _) in direct_grade_totals.items()
        }
        grade_spread_by_cell={index:math.sqrt(max(0.,square/length-grades_by_cell[index]**2))
            for index,(_,length,square) in direct_grade_totals.items()}
        fill_evidence={};fill_details={}
        for index in positive_cells:
            length,weighted,positive,positive_weighted=sample_lengths[index]
            ratio=positive_weighted/weighted if weighted>0 else 0.
            quality=weighted/length if length>0 else 0.
            fill_evidence[index]=ratio*(.8+.2*quality)
            fill_details[index]={'valid_path_length_m':length,'positive_path_length_m':positive,
                                 'weighted_positive_fraction':ratio,'mean_sample_quality':quality}
        for layer, positives in positives_by_slice.items():
            if len({p[1] for p in positives}) < 2:
                continue  # Interpolation requires at least two independent sites.
            if not positives:
                continue
            local_radius, local_corridor, max_gap = (
                _interpolation_limits(points_by_slice[layer], grid, mineral_radius, corridor)
                if adaptive and is_ordinary_rule(rule) else (mineral_radius, corridor, math.inf)
            )
            interpolation_limits.setdefault(mineral_id, []).append((local_radius, local_corridor))
            for index in range(layer*plane, (layer+1)*plane):
                if index in predicted or index in negative_cells or support[index] == -1:
                    continue
                xyz = grid.center(index)
                if all(math.dist(xyz,p[0]) > local_radius for p in positives):
                    continue
                nearest = {}
                for p, site, grade, target_id, quality in points_by_slice[layer]:
                    distance = math.dist(xyz,p)
                    if distance <= local_radius and (site not in nearest or distance < nearest[site][0]):
                        nearest[site] = distance,grade,target_id,p,quality
                yes = [entry for entry in nearest.values() if entry[2] and entry[4]>=settings['quality_factors']['not_checked']*.75]
                if len(yes) < 2 or not _bracketed(xyz, [entry[3] for entry in yes], local_corridor, max_gap):
                    continue
                # Nearby measured negative intervals prevent bridging over them.
                if any(d <= min(p[0] for p in yes) for d,_,tid,_,_ in nearest.values() if tid is None):
                    continue
                weights = [max(1e-9,q)/max(d,min(dx,dy,dz)/2)**2 for d,_,_,_,q in nearest.values()]
                grade = sum(w*entry[1] for w,entry in zip(weights,nearest.values()))/sum(weights)
                if grade >= threshold:
                    predicted[index] = (1,{p[2] for p in yes})
                    grades_by_cell[index] = grade
                    grade_spread_by_cell[index]=math.sqrt(sum(w*(entry[1]-grade)**2 for w,entry in zip(weights,nearest.values()))/sum(weights))
                    positive_signal=sum(w*fill_evidence.get(grid.index(*entry[3]),0.) for w,entry in zip(weights,nearest.values()) if entry[2])/sum(weights)
                    near=min(entry[0] for entry in yes)
                    fill_evidence[index]=positive_signal*(.65+.35*max(0.,1-near/local_radius))
                    fill_details[index]={'weighted_positive_support':positive_signal,'nearest_positive_distance_m':near,
                                         'interpolation_radius_m':local_radius}
        target_lookup = {t['target_id']: t for t in mineral_targets}
        # Distinguish bounded shape hypotheses (3) from multi-site interpolation (1)
        # and actual positive intersections (2). Mixed coarse blocks retain direct evidence.
        negative_by_slice = defaultdict(list)
        for index, position in negative_entries:
            if index not in positive_cells:
                negative_by_slice[index//plane].append(position)
        forecast_details = {}
        survey_spacing = math.sqrt(width*height / max(1, len(holes)+len(trenches)))
        for target in mineral_targets:
            tid = target['target_id']
            candidates, details = forecast_extensions(
                grid, target, rule, anchors_by_target[tid], lithology, support, rock_index,
                negative_cells, negative_by_slice, survey_spacing,
                adaptive=settings.get('adaptive_forecast', False) and len(holes) >= 4 and is_ordinary_rule(rule))
            if details and candidates:
                forecast_details[tid] = details
            for index, grade in candidates.items():
                xyz=grid.center(index)
                anchor=min(anchors_by_target[tid],key=lambda a:math.dist(xyz,a[1]))
                distance=math.dist(xyz,anchor[1]);floor=resource_settings['forecast_minimum_distance_factor']
                decay=floor+(1-floor)*max(0.,1-distance/(4*max(dx,dy,dz)))
                signal=fill_evidence[anchor[0]]*decay
                if index not in predicted:
                    predicted[index] = (3, {tid})
                    grades_by_cell[index] = grade
                    fill_evidence[index]=signal
                    fill_details[index]={'anchor_cell':anchor[0],'nearest_positive_distance_m':distance,'distance_factor':decay}
                elif predicted[index][0] == 3:
                    predicted[index][1].add(tid)
                    if grade>grades_by_cell[index] or (grade==grades_by_cell[index] and signal>fill_evidence[index]):
                        grades_by_cell[index]=grade;fill_evidence[index]=signal
                        fill_details[index]={'anchor_cell':anchor[0],'nearest_positive_distance_m':distance,'distance_factor':decay}
        # Estimate the inside/outside contact in 3D from independent valid
        # borehole sections. Unlike a shape envelope this field includes barren
        # samples and can both extend and trim inferred regions.
        if boundary_enabled and len(holes) >= 4 and is_ordinary_rule(rule):
            contour, excluded = reconstruct_boundaries(
                grid, points_by_slice, predicted, negative_cells, support, threshold,
                survey_spacing, settings['quality_factors']['not_checked']*.75)
            added = set(contour)-set(predicted)
            for index in excluded:
                predicted.pop(index, None)
            for index,(status,ids,grade,spread,signal,details) in contour.items():
                predicted[index] = (status,ids)
                grades_by_cell[index] = grade
                grade_spread_by_cell[index] = spread
                fill_evidence[index] = signal
                fill_details[index] = details
            reachable = connected_to_measurements(grid,predicted) if contour or excluded else set(predicted)
            islands = set(predicted)-reachable
            for index in islands:
                predicted.pop(index)
            boundary_diagnostics[mineral_id] = {
                'contour_supported_cells': len(set(contour)&reachable),
                'added_cells': len(added&reachable),
                'excluded_cells': len(excluded), 'disconnected_cells_removed':len(islands)}
        # Connected regions, with the same measured interval joining diagonal cells.
        by_target = defaultdict(set)
        for index,(status,ids) in predicted.items():
            if status == 2:
                for tid in ids:
                    by_target[tid].add(index)
        remaining = set(predicted)
        while remaining:
            first = min(remaining); remaining.remove(first)
            queue, component, ids = deque([first]), [], set()
            while queue:
                index = queue.popleft(); component.append(index)
                status, tids = predicted[index]; ids.update(tids)
                adjacent = set(grid.neighbors(index))
                if status == 2:
                    for tid in tids:
                        adjacent.update(by_target.pop(tid, ()))
                for other in sorted(adjacent & remaining):
                    remaining.remove(other); queue.append(other)
            evidence = [target_lookup[tid] for tid in sorted(ids)]
            component_set = set(component)
            axes = [grid.axes(i) for i in component]
            bounds = [(round(min(p[k] for p in axes)*step,4), round((max(p[k] for p in axes)+1)*step,4))
                      for k,step in enumerate(grid.steps)]
            observed = sum(predicted[i][0] == 2 for i in component)
            interpolated = sum(predicted[i][0] == 1 for i in component)
            forecast = len(component)-observed-interpolated
            mixed = sum(i in positive_cells and i in negative_cells for i in component)
            assessment = zone_assessment(evidence, observed, interpolated, forecast, mixed, settings)
            full_block_reference = estimate_zone_resources(
                cells=component,
                observed_count=observed,
                forecast_count=forecast,
                cell_volume_m3=cell_volume,
                grades_by_cell=grades_by_cell,
                density_evidence_by_cell=direct_density_totals,
                reference_density_by_cell=reference_density_by_cell,
                grade_unit=rule['grade']['unit'],
            )
            local_density={};underground_fractions={}
            for index in component:
                density=estimate_local_density(positive_density_samples.get(index,[]),'measured_core',resource_settings)
                local_density[index]=density if density is not None else inferred_density(index)
                # Estimate underground fraction without discarding a measured intersection
                # when the interpolated surface is itself inconsistent with the sample.
                elevation=surface_values[index%plane];z0=grid.axes(index)[2]*dz
                rock_fraction=max(0.,min(1.,(z0+dz-max(z0,top-elevation))/dz)) if elevation is not None else 1.
                if rock_fraction==0 and predicted[index][0]==2:
                    fill_details[index]['surface_conflict']=True;rock_fraction=1.
                fill_details[index]['estimated_underground_fraction']=rock_fraction
                underground_fractions[index]=rock_fraction
            resources=estimate_partial_zone_resources(cells=component,cell_volume_m3=cell_volume,
                status_by_cell={i:predicted[i][0] for i in component},grades_by_cell=grades_by_cell,
                grade_spread_by_cell=grade_spread_by_cell,fill_evidence_by_cell=fill_evidence,density_by_cell=local_density,underground_fraction_by_cell=underground_fractions,
                grade_unit=rule['grade']['unit'],full_block_reference=full_block_reference,settings=resource_settings)
            for block in resources['block_estimates']:
                block['fill_basis']=fill_details[block['cell_index']]
            zones.append({'zone_id': f'ZONE-{len(zones)+1:04d}', 'mineral_id': mineral_id,
                          'name': rule['name'], 'analyte': rule['mineral'], 'color': rule['color'],
                          'unit': rule['grade']['unit'], 'threshold': threshold,
                          'peak_measured_grade': max(t['peak_result'] for t in evidence),
                          'target_ids': sorted(ids), 'sites': sorted({t['site_id'] for t in evidence}),
                          'sample_count': len({(t['source'],t['site_id'],s) for t in evidence for s in t['sample_ids']}),
                          'measured_intervals': [{key: t[key] for key in
                                                  ('target_id', 'source', 'site_id', 'from_m', 'to_m',
                                                   'sample_ids', 'peak_result', 'supporting_signals', 'assessment', 'assay_evidence',
                                                   'qc_warning_sample_ids', 'laboratory_alerts')}
                                                 for t in evidence],
                          'signals': sorted({s for t in evidence for s in t['supporting_signals']}),
                          'bounds_m': {'x': bounds[0], 'y': bounds[1], 'elevation': [top-bounds[2][1],top-bounds[2][0]]},
                          'boundary_model': {'surface_cell_count': sum(
                              len(tuple(grid.neighbors(i))) < 6 or any(n not in component_set for n in grid.neighbors(i))
                              for i in component),
                              'contour_supported_cell_count': sum(fill_details[i].get('method') == 'three_dimensional_assay_indicator_contour' for i in component),
                              'resolution_m': list(grid.steps), 'estimated_not_measured': True},
                          'observed_cell_count': observed, 'interpolated_cell_count': interpolated,
                          'forecast_cell_count': forecast,
                          'forecast_models': [{**forecast_details[tid], 'forecast_cell_count': sum(
                              predicted[i][0] == 3 and tid in predicted[i][1] for i in component)}
                              for tid in sorted(ids) if tid in forecast_details and any(
                                  predicted[i][0] == 3 and tid in predicted[i][1] for i in component)],
                          'resources': resources,
                          'assessment': assessment,
                          'cells': [[i,predicted[i][0]] for i in sorted(component)]})

    for rank, zone in enumerate(sorted(zones,key=lambda z:(-z['assessment']['score'],z['zone_id'])),1):
        zone['assessment']['rank']=rank
    deposit_estimates = _summarize_deposit_estimates(zones)
    return {'data_kind': 'reconstructed_geological_map', 'schema_version': '1.3', 'campaign': campaign,
            'dimensions': {'width_m': width,'height_m': height,'top_elevation_m': top,'bottom_elevation_m': bottom,
                           'width_cells': nx,'height_cells': ny,'depth_cells': nz,'cell_size_x_m': dx,'cell_size_y_m': dy,'depth_step_m': dz},
            'grid_order': 'z_y_x', 'vertical_reference': 'common_observed_elevation_datum',
            'rock_catalog': rock_list, 'lithology': lithology, 'lithology_support': support,
            'surface_elevation_m': surface_values, 'geophysical_fields': fields,
            'mineral_zones': zones, 'mineral_deposit_estimates': deposit_estimates,
            'soil_anomalies': [t for t in targets if t['kind']=='soil_anomaly'],
            'parameters': {'resource_assessment':resource_settings, 'geology_radius_m': geology_radius,'mineral_radius_m': mineral_radius,
                           'adaptive_interpolation': adaptive,
                           'boundary_reconstruction': boundary_enabled,
                           'boundary_method': 'three_dimensional_assay_indicator_contour',
                           'boundary_diagnostics_by_mineral': boundary_diagnostics,
                           'adaptive_forecast': settings.get('adaptive_forecast', False),
                           'interpolation_limits_by_mineral': {mid: {'maximum_radius_m': max(v[0] for v in limits),
                               'maximum_corridor_m': max(v[1] for v in limits)} for mid, limits in interpolation_limits.items()},
                           'minimum_interpolation_sites': 2, 'mineral_corridor_m': corridor, 'rock_codes': '0=unknown; 1-based index into rock_catalog',
                           'support_codes': '-1=above_surface; 0=unknown; 1=interpolated; 2=intersects_observation',
                           'mineral_support_codes': '0=unclassified; 1=multi_site_interpolation; 2=positive_intersection; 3=shape_hypothesis',
                           'forecast_method': 'bounded_catalog_shape_with_lithology_and_negative_assay_constraints'},
            'summary': {'cell_count': grid.size,'observed_lithology_cells': support.count(2),
                        'interpolated_lithology_cells': support.count(1),'unknown_cells': support.count(0),
                        'above_surface_cells': support.count(-1),'mineral_zone_count': len(zones),
                        'estimated_deposit_count': len(zones), 'mineral_types': len(deposit_estimates),
                        'unplaced_target_count': len({t['target_id'] for group in positive_targets.values() for t in group} - {target for z in zones for target in z['target_ids']}),
                        'observed_mineral_cells': sum(z['observed_cell_count'] for z in zones),
                        'interpolated_mineral_cells': sum(z['interpolated_cell_count'] for z in zones),
                        'forecast_mineral_cells': sum(z['forecast_cell_count'] for z in zones)}}
