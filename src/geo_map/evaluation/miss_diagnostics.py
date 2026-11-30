"""Retrospective diagnostics of ordinary deposits in synthetic benchmarks.

Only the evaluator calls this module. Recorded (possibly noisy) sampling positions
are compared with synthetic geometry; a lack of overlap is not proof of absence.
No result is fed into recognition or used to plan measurements.
"""
from __future__ import annotations

from collections import defaultdict
import math

from ..geology.boreholes import point as borehole_point
from ..recognition.evidence_assessment import duplicate_quality, sample_quality
from ..recognition.prospect_profiles import is_ordinary_rule

REASON_LABELS = {
    'matched': 'Есть пространственное совпадение',
    'no_intersecting_samples': 'По записанным координатам нет проб в пределах залежи',
    'no_quantified_samples': 'Нет пригодных количественных анализов пересекающих проб',
    'below_direct_threshold': 'Пригодные анализы ниже порога прямого распознавания',
    'positive_without_overlap': 'Есть положительный анализ, но нет пространственного совпадения',
    'observations_unavailable': 'Наблюдения для диагностики недоступны',
}


def hypothesis_label(row):
    sources = []
    if row['matching_surface_hypothesis']:
        sources.append('Поверхностная проекция')
    if row['matching_subsurface_hypothesis']:
        sources.append('Скважинный интервал')
    return ' / '.join(sources) if sources else 'Нет совпадения'


def _finite(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def _union(intervals):
    merged = []
    for lo, hi in sorted(intervals):
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def _clip(a, b, bounds):
    """Whether a positive-length segment intersects an axis-aligned box."""
    if a == b:
        return False
    lo, hi = 0., 1.
    for start, end, (left, right) in zip(a, b, bounds):
        delta = end - start
        if abs(delta) < 1e-12:
            if not left <= start < right:
                return False
            continue
        t1, t2 = sorted(((left-start)/delta, (right-start)/delta))
        lo, hi = max(lo, t1), min(hi, t2)
        if hi-lo <= 1e-10:
            return False
    return True


def _columns(a, b, step, nx, ny):
    for x in range(max(0, math.floor(min(a[0], b[0])/step)), min(nx, math.floor(max(a[0], b[0])/step)+1)):
        for y in range(max(0, math.floor(min(a[1], b[1])/step)), min(ny, math.floor(max(a[1], b[1])/step)+1)):
            bounds = ((x*step, (x+1)*step), (y*step, (y+1)*step))
            if _clip(a[:2], b[:2], bounds) or (a[:2] == b[:2] and all(lo <= v < hi for v, (lo, hi) in zip(a, bounds))):
                yield x, y, bounds


def diagnose_deposits(truth, model, catalog, observations):
    """Return per-deposit evidence and spatial-match status, not a causal certainty."""
    from .evaluation import _overlaps

    rules = {r['id']: r for r in catalog['minerals'] if is_ordinary_rule(r)}
    key_to_id = {(r['mineral'], r['grade']['unit']): mid for mid, r in rules.items()}
    deposit_types = {d['id']: d.get('mineral_id') for d in truth.get('deposits', [])}
    td, rd = truth['dimensions'], model['dimensions']
    ts, tx, ty = td['cell_size_m'], td['width_cells'], td['height_cells']
    dx, dy, dz = rd['cell_size_x_m'], rd['cell_size_y_m'], rd['depth_step_m']
    nx, ny, nz = rd['width_cells'], rd['height_cells'], rd['depth_cells']
    plane, top = nx*ny, rd['top_elevation_m']
    zones = defaultdict(set)
    for zone in model.get('mineral_zones', []):
        if zone['mineral_id'] in rules:
            zones[zone['mineral_id']].update(i for i, _ in zone['cells'])
    prospect_columns = defaultdict(set)
    for area in model.get('prospective_areas', []):
        mid = area.get('hypothesis', {}).get('mineral_id')
        if mid in rules:
            prospect_columns[mid].update(area['surface_cells'])
    fusion = model.get('prospect_fusion', {})
    profiles = set(fusion.get('supported_mineral_ids', []))
    hypotheses = defaultdict(set)
    for item in fusion.get('subsurface_hypotheses', []):
        if item['mineral_id'] in rules:
            hypotheses[item['mineral_id']].add(item['cell_index'])
    records, indexed = {}, defaultdict(list)
    for cell in truth['cells']:
        x, y = cell['x_index'], cell['y_index']
        by_deposit = defaultdict(list)
        for row in cell.get('mineralization', []):
            did = row.get('deposit_id')
            mid = deposit_types.get(did) or key_to_id.get((row['mineral'], row['grade_unit']))
            if not did or mid not in rules or key_to_id.get((row['mineral'], row['grade_unit'])) != mid:
                continue
            by_deposit[did, mid].append((row['from_depth_m'], row['to_depth_m']))
        for (did, mid), intervals in by_deposit.items():
            result = records.setdefault(did, {'deposit_id': did, 'mineral_id': mid, 'name': rules[mid]['name'],
                'truth_volume_m3': 0., 'matched_volume_m3': 0., 'profile_available': mid in profiles,
                'matching_surface_hypothesis': False, 'matching_subsurface_hypothesis': False})
            cols = [(iy*nx+ix, w*h) for ix, w in _overlaps(x*ts,(x+1)*ts,dx,nx)
                    for iy, h in _overlaps(y*ts,(y+1)*ts,dy,ny)]
            result['matching_surface_hypothesis'] |= any(i in prospect_columns[mid] for i, _ in cols)
            for lo, hi in _union(intervals):
                indexed[x,y].append((did, mid, lo, hi, cell.get('surface_elevation_m', 0.)))
                result['truth_volume_m3'] += ts*ts*(hi-lo)
                for z, length in _overlaps(lo+top, hi+top, dz, nz):
                    for col, area in cols:
                        index = z*plane+col
                        if index in zones[mid]:
                            result['matched_volume_m3'] += length*area
                        if index in hypotheses[mid]:
                            result['matching_subsurface_hypothesis'] = True

    evidence = defaultdict(lambda: {'intersecting': set(), 'quantified': set(), 'positive': set()})
    available = observations is not None and not observations.get('recognition_stale')
    if available:
        tables = observations['tables']
        qc = duplicate_quality(tables.get('quality_control', []))
        holes = {r['hole_id']: r for r in tables.get('borehole_collars', [])}
        trenches = {r['trench_id']: r for r in tables.get('trenches', [])}
        for table, sites, site_key in [('borehole_assays', holes, 'hole_id'), ('trench_samples', trenches, 'trench_id')]:
            for row in tables.get(table, []):
                mid = key_to_id.get((row.get('analyte'), row.get('unit')))
                site = sites.get(row.get(site_key))
                start, end = row.get('from_m'), row.get('to_m')
                if (not mid or not site or not row.get('sample_id') or row.get('qc_type', 'primary') != 'primary'
                        or not _finite(start) or not _finite(end) or end <= start):
                    continue
                if table == 'borehole_assays':
                    elevation = site.get('collar_elevation_m')
                    if not _finite(elevation):
                        continue
                    a, b = borehole_point(site, start), borehole_point(site, end)
                    a, b = (a[0], a[1], a[2]-elevation), (b[0], b[1], b[2]-elevation)
                else:
                    length = site.get('surveyed_length_m')
                    low, high = row.get('sampling_depth_from_m'), row.get('sampling_depth_to_m')
                    if (not _finite(length) or length <= 0 or not _finite(low) or not _finite(high) or high <= low):
                        continue
                    def point(distance):
                        f = distance/length
                        return tuple(site['start_'+axis+'_m']+f*(site['end_'+axis+'_m']-site['start_'+axis+'_m']) for axis in ('x','y'))
                    a, b = point(start), point(end)
                intersected = set()
                for x, y, bounds in _columns(a, b, ts, tx, ty):
                    for did, kind, lo, hi, surface in indexed[x,y]:
                        if kind != mid:
                            continue
                        if table == 'borehole_assays':
                            hit = _clip(a,b,(*bounds,(lo,hi)))
                        else:
                            hit = min(hi,high-surface) > max(lo,low-surface)
                        if hit:
                            intersected.add(did)
                token = (table, row['sample_id'])
                value = row.get('result_value')
                quantified = (sample_quality(row,qc) != 'fail' and row.get('result_qualifier') in (None,'','eq')
                              and _finite(value) and value >= 0)
                for did in intersected:
                    e = evidence[did]; e['intersecting'].add(token)
                    if quantified:
                        e['quantified'].add(token)
                        if value >= rules[mid]['grade']['display_threshold']:
                            e['positive'].add(token)
    for did, result in records.items():
        e = evidence[did]
        result.update({name+'_sample_count': len(values) if available else None for name,values in e.items()})
        result['recall'] = min(1.,result['matched_volume_m3']/result['truth_volume_m3'])
        if result['matched_volume_m3'] > 1e-8:
            reason = 'matched'
        elif not available:
            reason = 'observations_unavailable'
        elif not e['intersecting']:
            reason = 'no_intersecting_samples'
        elif not e['quantified']:
            reason = 'no_quantified_samples'
        elif not e['positive']:
            reason = 'below_direct_threshold'
        else:
            reason = 'positive_without_overlap'
        result['reason'] = reason
    return sorted(records.values(), key=lambda r: (r['mineral_id'],r['deposit_id']))
