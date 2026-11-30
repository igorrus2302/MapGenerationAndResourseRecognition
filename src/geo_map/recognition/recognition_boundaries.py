"""Observation-constrained 3-D contours for non-radiological mineral zones.

Interpolate an indicator field (inside/outside the assay cutoff), not the peak
assay grade. Missing data cannot vote for barren rock. Each borehole contributes
at most one interpolated observation at an elevation, regardless of sample count.
The zero contour is an estimate, not a measured contact or calibrated probability.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict, deque
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Section:
    position: tuple
    site: tuple
    indicator: float
    grade: float
    quality: float
    targets: frozenset


def _sections(grid, points_by_slice, quality_floor):
    """Evaluate measured borehole sections at voxel-center elevations.

    Linear interpolation between neighboring valid samples estimates the
    transition through zero. A missing/failed interval cannot be bridged across
    more than one model depth step. Inclined holes retain their changing XY.
    """
    by_site = defaultdict(list)
    for entries in points_by_slice.values():
        for position, site, grade, tid, quality in entries:
            if site[0] == 'borehole' and quality >= quality_floor:
                by_site[site].append((position, grade, tid, quality))
    layers = defaultdict(list)
    dz = grid.steps[2]
    for site, samples in sorted(by_site.items()):
        samples.sort(key=lambda p: p[0][2])
        depths = [s[0][2] for s in samples]
        for layer in range(grid.nz):
            depth = (layer + .5) * dz
            right = bisect_left(depths, depth)
            before = samples[right-1] if right else None
            after = samples[right] if right < len(samples) else None
            if after and abs(after[0][2]-depth) < 1e-7:
                before = after
            if before is None or after is None:
                # No extrapolation beyond the sampled elevation range.
                continue
            gap = after[0][2]-before[0][2]
            if gap > dz + 1e-7:
                continue
            f = (depth-before[0][2])/gap if gap > 1e-9 else 0.
            a,b = before,after
            weights = (1-f,f)
            indicator = sum(w*(1. if s[2] else -1.) for w,s in zip(weights,(a,b)))
            grade = sum(w*s[1] for w,s in zip(weights,(a,b)))
            quality = sum(w*s[3] for w,s in zip(weights,(a,b)))
            position = tuple(sum(w*s[0][k] for w,s in zip(weights,(a,b))) for k in (0,1)) + (depth,)
            targets = frozenset(s[2] for w,s in zip(weights,(a,b)) if s[2] and w > 0)
            layers[layer].append(Section(position,site,indicator,grade,quality,targets))
    return layers


def _surrounded(xyz, nearest):
    """Only interpolate inside the local XY hull, not beyond survey coverage."""
    angles = []
    for distance, row in nearest:
        if distance < 1e-7:
            return True
        x,y,_ = row.position
        angles.append(math.atan2(y-xyz[1],x-xyz[0]))
    angles.sort()
    return max(b-a for a,b in zip(angles,angles[1:]+[angles[0]+2*math.pi])) <= math.pi+1e-7


def reconstruct_boundaries(grid, points_by_slice, predicted, negative_cells, support, threshold,
                           survey_spacing, quality_floor):
    """Return contour-supported cells and cells excluded by the outside field.

    The local neighborhood must contain >=3 independent valid boreholes.
    New cells need two independent positive sections AND negative evidence;
    single-site shape hypotheses can be refined but never grown by this pass.
    Keep observations and all unsupported regions unchanged. In particular a
    hypothetical envelope is not allowed to override a measured negative cell.
    """
    sections = _sections(grid, points_by_slice, quality_floor)
    dx,dy,dz = grid.steps
    plane = grid.nx*grid.ny
    radius = max(2.5*max(dx,dy), min(8*max(dx,dy), 1.25*survey_spacing))
    distance_floor = min(dx,dy)/2
    old_layers = defaultdict(set)
    for i,(status,_) in predicted.items():
        if status != 2:
            old_layers[i//plane].add(i)
    accepted, excluded = {},set()
    for layer in sorted(set(sections)|set(old_layers)):
        rows = sections.get(layer,())
        if len(rows) < 3:
            continue
        positives = [row for row in rows if row.indicator > 0]
        if not positives and not old_layers[layer]:
            continue
        candidates = set(old_layers[layer])
        # Limit search to the neighborhood of actual positive observations.
        # This also stops two distant deposits from growing toward each other.
        for row in positives:
            x,y,_ = row.position
            for iy in range(max(0,math.floor((y-radius)/dy)),min(grid.ny,math.ceil((y+radius)/dy))):
                for ix in range(max(0,math.floor((x-radius)/dx)),min(grid.nx,math.ceil((x+radius)/dx))):
                    if math.hypot((ix+.5)*dx-x,(iy+.5)*dy-y) <= radius:
                        candidates.add(grid.flat(ix,iy,layer))
        for index in sorted(candidates):
            old = predicted.get(index)
            if (old and old[0]==2) or index in negative_cells or support[index]==-1:
                continue
            xyz = grid.center(index)
            nearest = sorted(((math.hypot(xyz[0]-r.position[0],xyz[1]-r.position[1]),r) for r in rows),
                             key=lambda item:(item[0],item[1].site))[:6]
            nearest = [(d,r) for d,r in nearest if d<=radius]
            if len(nearest)<3:
                continue
            yes = [(d,r) for d,r in nearest if r.indicator>0]
            no = [(d,r) for d,r in nearest if r.indicator<0]
            # Without nearby outside observations there is no constrained contour.
            if not no:
                continue
            weights = [r.quality/max(d,distance_floor)**2 for d,r in nearest]
            total = sum(weights)
            if total <= 0:
                continue
            field = sum(w*r.indicator for w,(_,r) in zip(weights,nearest))/total
            if field <= 0:
                if old:
                    excluded.add(index)
                continue
            if not old and (len(yes)<2 or not _surrounded(xyz,nearest)):
                continue
            if not yes:
                continue
            ids = set().union(*(r.targets for _,r in yes))
            grade = max(threshold,sum(w*r.grade for w,(_,r) in zip(weights,nearest))/total)
            spread = math.sqrt(sum(w*(r.grade-grade)**2 for w,(_,r) in zip(weights,nearest))/total)
            # Preserve an existing shape hypothesis when it still has only one
            # positive site. Multi-site contours have the interpolation status.
            status = 1 if len(yes)>=2 else 3
            positive_support = sum(w*max(0.,r.indicator)*r.quality for w,(_,r) in zip(weights,nearest))/total
            near = min(d for d,_ in yes)
            signal = positive_support*(.65+.35*max(0.,1-near/radius))
            accepted[index] = (status, ids, grade, spread, signal, {
                'boundary_indicator': round(field,6), 'positive_sections':len(yes),
                'negative_sections':len(no), 'nearest_positive_distance_m':near,
                'interpolation_radius_m':radius, 'weighted_positive_support':positive_support,
                'method':'three_dimensional_assay_indicator_contour',
            })
    return accepted,excluded


def connected_to_measurements(grid, predicted):
    """Remove isolated inferred islands after a contour cuts an old envelope."""
    measured = {i for i,(status,_) in predicted.items() if status==2}
    seen = set(measured)
    queue = deque(sorted(measured))
    while queue:
        for other in grid.neighbors(queue.popleft()):
            if other in predicted and other not in seen:
                seen.add(other)
                queue.append(other)
    return seen
