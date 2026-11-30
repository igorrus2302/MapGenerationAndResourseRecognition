"""Bounded, explicitly hypothetical extensions of sampled mineralized intervals.

The shape profiles are heuristic priors, not measured dimensions or deposit sizes.
Only public observations and catalogued geological models enter this calculation.
"""
from __future__ import annotations

import math
from collections import deque
from statistics import median


# Horizontal and vertical extra radii per metre of the observed intersection.
# No preferred horizontal bearing is assumed unless a measured fault supplies it.
SHAPE_PROFILES = {
    'stockwork': (1.4, .35), 'tabular_lens': (2.2, .12),
    'steep_vein': (.8, .40), 'thin_seam': (2.8, .04),
    'vertical_pipe': (.5, .65), 'contact_lens': (1.8, .15),
    'shallow_blanket': (2.5, .06), 'roll_front_lens': (1.8, .12),
    'stratabound_lens': (2.0, .12), 'basal_lens': (1.8, .15),
    'contact_stockwork': (1.4, .25), 'elongated_dyke': (1.25, .25),
    'massive_sulfide_lens': (1.6, .20), 'vertical_stock': (.65, .55),
}
GEOLOGICAL_SIGNALS = {'host_rock', 'observed_fault', 'observed_contact', 'intrusive_rock'}


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _fault_axes(target):
    """An orthonormal strike/dip/normal frame for an actually logged steep fault."""
    if 'steep_fault' not in target['supporting_signals']:
        return None
    for row in target['geology'].get('fault_observations', []):
        strike, dip, direction = (row.get(k) for k in ('strike_deg', 'dip_deg', 'dip_direction_deg'))
        if any(v is None for v in (strike, dip, direction)) or not 60 <= dip <= 90:
            continue
        if abs((direction - strike) % 180 - 90) > 5:
            continue
        s, d = math.radians(strike), math.radians(dip)
        # Use the measured dip direction only to choose the perpendicular side.
        az = s + (math.pi/2 if (direction-strike) % 360 < 180 else -math.pi/2)
        a = (math.sin(s), math.cos(s), 0.)
        b = (math.sin(az)*math.cos(d), math.cos(az)*math.cos(d), math.sin(d))
        c = (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
        return a, b, c
    return None


def _local_support(target, xyz, horizontal_step):
    """Small local widening only around an already corroborating surface signal."""
    evidence = target.get('geophysical_evidence')
    if evidence and math.hypot(xyz[0]-evidence['x_m'], xyz[1]-evidence['y_m']) <= horizontal_step*1.5:
        return 1.2
    context = target.get('terrain_context', {})
    if ({'terrain_bauxite_depression', 'terrain_exposed_host'} & set(target['supporting_signals'])
            and context.get('depth_below_surface_m', math.inf) <= 35
            and math.dist(xyz[:2], target['center_xyz_m'][:2]) <= 1.5*horizontal_step):
        return 1.1
    return 1.0


def forecast_extensions(grid, target, rule, anchors, lithology, support, rock_codes,
                        negative_cells, negative_by_slice, survey_spacing, *, adaptive=False):
    """Return connected hypothetical cells and model grades for one measured target.

    Anchors are intersections of accepted above-threshold samples with model cells.
    Predictions never propagate from prior predictions, unknown rock or negative cells.
    """
    model = rule.get('geological_model', {})
    geometry = model.get('geometry')
    signals = set(target['supporting_signals'])
    if not anchors or geometry not in SHAPE_PROFILES or not signals & GEOLOGICAL_SIGNALS:
        return {}, None
    assessment = target.get('assessment')
    if assessment is not None and not assessment['forecast_allowed']:
        return {}, None
    scale = assessment['forecast_scale'] if assessment is not None else 1.
    threshold = target['threshold']
    # Require more than a marginal threshold crossing, or consecutive positive samples.
    grade = median(a[2] for a in anchors)
    if grade < 1.1*threshold and 'adjacent_positive_samples' not in signals:
        return {}, None
    relevant = set(model.get('host_rock_ids', ()))
    if model.get('body_rock_id') and 'intrusive_rock' in signals:
        # An observed intrusive body is a more specific constraint than its host.
        relevant = {model['body_rock_id']}
    compatible = {rock_codes[r] for r in relevant if r in rock_codes}
    if not compatible:
        return {}, None
    dx, dy, dz = grid.steps
    h = max(dx, dy)
    length = target['to_m'] - target['from_m']
    lateral_factor, vertical_factor = SHAPE_PROFILES[geometry]
    cap = min(4*h, max(h, survey_spacing/2))
    # The intersection length sets the scale, and both sampling spacing and resolution
    # bound the extrapolation. A large peak grade cannot make the model unbounded.
    strength = 0.8 + .2*min(2., max(1., grade/threshold))
    lateral = min(cap, max(1.15*h, length*lateral_factor)*strength)
    vertical = min(3*dz, max(.55*dz, length*vertical_factor))
    if adaptive:
        # Wider, but bounded, hypotheses for well-supported intervals in ordinary
        # synthetic deposits. The actual intersection and shape class determine
        # anisotropy; the observed survey spacing sets the outer scale. Thin
        # layers can extend laterally without creating thick fictitious bodies.
        lateral_cap = min(6*h, max(h, survey_spacing*.8))
        lateral_floor = h
        if 'adjacent_positive_samples' in signals and grade >= 1.25*threshold:
            lateral_floor = min(lateral_cap, survey_spacing*.40) * min(1., lateral_factor/1.8)
        lateral = min(lateral_cap, max(lateral, lateral_floor, length*lateral_factor*strength))
        vertical = min(4*dz, max(vertical, length*vertical_factor))
        cap = lateral_cap
    axes = _fault_axes(target) if geometry == 'steep_vein' else None
    oriented = axes is not None
    if oriented:
        pads = (min(cap, lateral*1.5), max(vertical, min(cap, lateral)), max(.5*min(dx,dy,dz), min(lateral*.35, h)))
    else:
        axes = ((1.,0.,0.), (0.,1.,0.), (0.,0.,1.))
        pads = (lateral, lateral, vertical)
    pads = tuple(pad*scale for pad in pads)
    points = [a[1] for a in anchors]
    projections = [[_dot(p, axis) for p in points] for axis in axes]
    centers = [(min(p)+max(p))/2 for p in projections]
    radii = [(max(p)-min(p))/2+pad for p,pad in zip(projections,pads)]
    center = tuple(sum(centers[i]*axes[i][j] for i in range(3)) for j in range(3))
    envelope = [1.2*math.sqrt(sum((radii[i]*axes[i][j])**2 for i in range(3))) for j in range(3)]
    spans = [range(max(0, math.floor((c-r)/step)), min(n, math.floor((c+r)/step)+1))
             for c,r,step,n in zip(center,envelope,grid.steps,(grid.nx,grid.ny,grid.nz))]
    candidates = {}
    seeds = {a[0] for a in anchors}
    for z in spans[2]:
        for y in spans[1]:
            for x in spans[0]:
                index = grid.flat(x,y,z)
                if index in seeds or index in negative_cells or support[index] <= 0 or lithology[index] not in compatible:
                    continue
                xyz = grid.center(index)
                local = _local_support(target, xyz, h)
                norm = math.sqrt(sum(((_dot(xyz, axis)-c)/(r*(local if i < 2 else 1)))**2
                                     for i,(axis,c,r) in enumerate(zip(axes,centers,radii))))
                if norm >= 1:
                    continue
                distance, nearest_grade = min((math.dist(xyz,p), g) for _,p,g in anchors)
                # Compare within the candidate elevation layer: barren layers above or
                # below a thin seam must not erase lateral evidence inside the seam.
                if any(math.dist(xyz,p) <= distance for p in negative_by_slice.get(z, ())):
                    continue
                candidates[index] = threshold + (nearest_grade-threshold)*max(0., 1-norm)
    # Only components reachable from this target's measured cells survive.
    remaining = set(candidates)
    connected = {}
    queue = deque(sorted(seeds))
    while queue:
        for neighbor in grid.neighbors(queue.popleft()):
            if neighbor in remaining:
                remaining.remove(neighbor)
                connected[neighbor] = candidates[neighbor]
                queue.append(neighbor)
    details = {'target_id': target['target_id'], 'geometry': geometry, 'fault_oriented': oriented,
               'measured_interval_m': length, 'evidence_scale': scale, 'extra_radii_m': [round(p, 3) for p in pads],
               'compatible_rock_ids': sorted(relevant), 'candidate_cell_count': len(connected),
               'adaptive_geometry': adaptive}
    return connected, details
