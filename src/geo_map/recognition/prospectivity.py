"""Observation-only, two-dimensional screening of unconfirmed survey areas.

A footprint marks coincident evidence, not a deposit or its expected depth.
Repeated measurements of the same physical property count as one family.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque
from itertools import combinations

from ..geology.boreholes import point as borehole_point
from .evidence_assessment import prospect_component, prospect_assessment, load_settings
from .recognition_spatial import survey_radius


MIN_FAMILIES = 2
ANOMALY_FAMILIES = {'geochemistry', 'magnetic', 'radiometry'}


def find_prospects(observations, model, targets, mineral_catalog, geophysics, gamma_log, magnetic_log, *, settings=None):
    settings=load_settings(settings)
    campaign, tables = observations['campaign'], observations['tables']
    dims = model['dimensions']
    nx, ny = dims['width_cells'], dims['height_cells']
    dx, dy = dims['cell_size_x_m'], dims['cell_size_y_m']
    dz = dims['depth_step_m']
    step = max(dx, dy)
    half_diagonal = math.hypot(dx, dy)/2
    plane = nx*ny
    holes = {h['hole_id']: h for h in tables.get('borehole_collars', [])}
    # Never double-count projected areas that already have a reconstructed ore zone.
    known = {index % plane for zone in model['mineral_zones'] for index, _ in zone['cells']}
    evidence = defaultdict(dict)

    def center(i):
        return (i%nx+.5)*dx, (i//nx+.5)*dy

    def radius(count):
        return max(half_diagonal, min(2.5*step, survey_radius(campaign, max(1,count))))

    def nearby_cells(x, y, r):
        for iy in range(max(0, math.floor((y-r)/dy)), min(ny, math.floor((y+r)/dy)+1)):
            for ix in range(max(0, math.floor((x-r)/dx)), min(nx, math.floor((x+r)/dx)+1)):
                i = iy*nx+ix
                distance = math.hypot(center(i)[0]-x,center(i)[1]-y)
                if distance <= r+1e-9:
                    yield i, distance

    def add(x, y, r, record, *, accepts=None):
        # Keep a representative nearby measurement per method/component/site.
        # A dense logging profile must not turn into hundreds of independent votes.
        depth = record.get('measured_from_m',record.get('measured_distance_m'))
        band = math.floor(depth/dz) if depth is not None else None
        key = (record['method'],record.get('analyte',''),record.get('site_id',''),record.get('rock_id',''),band)
        for i, distance in nearby_cells(x,y,r):
            if i in known or (accepts is not None and not accepts(i)):
                continue
            previous = evidence[i].get(key)
            candidate = {**record, 'x_m':round(x,4),'y_m':round(y,4),'distance_to_cell_center_m':round(distance,4)}
            order = (candidate['distance_to_cell_center_m'], -candidate.get('anomaly_ratio',0),candidate['observation_id'])
            if previous is None or order < (previous['distance_to_cell_center_m'], -previous.get('anomaly_ratio',0), previous['observation_id']):
                evidence[i][key] = candidate

    soil_radius = radius(len({r['sample_id'] for r in tables.get('surface_geochemistry', [])}))
    soil_rules = defaultdict(list)
    for rule in mineral_catalog['minerals']:
        soil_rules[rule['mineral'], rule['grade']['unit']].append(rule.get('geological_model',{}))
    for item in targets:
        if item['kind'] != 'soil_anomaly':
            continue
        # A failed duplicate is already removed by recognition; warnings stay visible.
        x,y,_ = item['center_xyz_m']
        add(x,y,soil_radius,{'family':'geochemistry','method':'soil_geochemistry',
            'observation_id':item['site_id'],'target_id':item['target_id'],
            'analyte':item['analyte'],'unit':item['unit'],'value':item['peak_result'],
            'threshold':item['threshold'],'anomaly_ratio':item['peak_result']/item['threshold'],
            'qc_warning':bool(item.get('qc_warning_sample_ids')),
            'quality_factor':item.get('assessment',{}).get('assay_quality',1.) * (1-.15*bool(item.get('laboratory_alerts',{}).get('fail'))-.07*bool(item.get('laboratory_alerts',{}).get('warning')))})

    for row in geophysics.anomalies:
        method = row['method']
        r = max(half_diagonal,min(2.5*step,geophysics.radii_m.get(method,half_diagonal)))
        add(row['x_m'],row['y_m'],r,{'family':'magnetic' if method=='magnetic' else 'radiometry',
            'method':'surface_'+method,'observation_id':row['observation_id'],
            'value':row['measured_value'],'unit':row['unit'],'deviation':row['deviation'],
            'threshold':row['deviation_threshold'],'anomaly_ratio':abs(row['deviation'])/row['deviation_threshold']})

    # A log is located at the measured trajectory, never at an invented deposit center.
    # Its horizontal neighbourhood is a screening association, not a lateral depth estimate.
    for method, family, by_hole in [('downhole_gamma','radiometry',gamma_log.anomalies),
                                   ('downhole_magnetic','magnetic',magnetic_log.anomalies)]:
        for hole_id, rows in sorted(by_hole.items()):
            hole = holes.get(hole_id)
            if hole is None:
                continue
            for row in rows:
                x,y,_ = borehole_point(hole,(row['from_m']+row['to_m'])/2)
                if method=='downhole_gamma':
                    value, baseline, threshold, unit = row['gamma_count_rate_cps'],row['background_value'],row['deviation_threshold'],'cps'
                else:
                    value, baseline, threshold, unit = row['magnetic_susceptibility_si'],row['background_susceptibility_si'],row['deviation_threshold_si'],'SI'
                add(x,y,max(half_diagonal,step),{'family':family,'method':method,
                    'observation_id':row['measurement_id'],'site_id':hole_id,
                    'measured_from_m':row['from_m'],'measured_to_m':row['to_m'],
                    'value':value,'unit':unit,'deviation':value-baseline,'threshold':threshold,
                    'anomaly_ratio':(value-baseline)/threshold})

    def matching_models(i):
        return [m for row in evidence.get(i,{}).values() if row['method']=='soil_geochemistry'
                for m in soil_rules[row['analyte'],row['unit']]]

    def has_anomaly(i):
        return any(row['family'] in ANOMALY_FAMILIES for row in evidence.get(i,{}).values())

    # Ordinary rock occurrences alone are not anomalies. Count an outcrop only when
    # its observed rock is compatible with a coincident soil component or a specific
    # catalogue intrusion; record this as geological context, not a mineral finding.
    body_rocks = {m.get('geological_model',{}).get('body_rock_id') for m in mineral_catalog['minerals']}-{None}
    outcrop_radius = radius(len(tables.get('terrain_observations', [])) or len(tables.get('outcrop_observations', [])))
    for row in tables.get('outcrop_observations', []):
        rock = row['observed_rock_id']
        def compatible(i):
            return has_anomaly(i) and (rock in body_rocks or any(rock in set(m.get('host_rock_ids',[]))|{m.get('body_rock_id')} for m in matching_models(i)))
        add(row['x_m'],row['y_m'],outcrop_radius,{'family':'geology','method':'outcrop',
            'observation_id':row['observation_id'],'rock_id':rock,'confidence':row.get('confidence')},accepts=compatible)

    # Structural measurements provide geological context near anomalous observations.
    # Multiple observations of the same structure remain one geological family.
    for row in tables.get('structural_observations', []):
        hole = holes.get(row.get('hole_id'))
        feature = row.get('feature_type')
        measured = row.get('depth_m')
        if hole is None or feature not in {'fault','contact'} or measured is None or row.get('confidence')=='low':
            continue
        x,y,_ = borehole_point(hole,measured)
        add(x,y,max(half_diagonal,step),{'family':'geology','method':'observed_'+feature,
            'observation_id':row['observation_id'],'site_id':hole['hole_id'],'measured_distance_m':measured,'confidence':row.get('confidence')},accepts=has_anomaly)

    # Terrain is supporting context rather than a stand-alone mineral indicator.
    # Record compatible depressions only in the presence of matching surface geology
    # and geochemistry, within the SAME geological family (not an extra vote).
    for row in tables.get('terrain_observations', []):
        if row.get('terrain_type')!='depression':
            continue
        def relevant(i):
            return any(m.get('geometry')=='shallow_blanket' for m in matching_models(i)) and any(
                e['method']=='outcrop' for e in evidence.get(i,{}).values())
        add(row['x_m'],row['y_m'],outcrop_radius,{'family':'geology','method':'terrain_depression',
            'observation_id':row['observation_id']},accepts=relevant)

    # A borehole may be inclined under an area without a collar. Mark only the
    # horizontal cells actually traversed by measured trajectories; no depths assigned.
    drilled = set()
    for h in holes.values():
        a = borehole_point(h,0)
        b = borehole_point(h,h['total_depth_m'])
        cuts = {0.,1.}
        for start,end,size in zip(a[:2],b[:2],(dx,dy)):
            if start==end:
                continue
            for index in range(math.floor(min(start,end)/size)+1,math.ceil(max(start,end)/size)):
                t=(index*size-start)/(end-start)
                if 0<t<1: cuts.add(t)
        cuts = sorted(cuts)
        for lo,hi in zip(cuts,cuts[1:]):
            t=(lo+hi)/2
            x,y=(a[k]+(b[k]-a[k])*t for k in range(2))
            if 0<=x<=dims['width_m'] and 0<=y<=dims['height_m']:
                drilled.add(min(ny-1,int(y/dy))*nx+min(nx-1,int(x/dx)))

    def interval(row):
        start = row.get('measured_from_m', row.get('measured_distance_m'))
        end = row.get('measured_to_m', start)
        return start,end

    def compatible_pair(a,b):
        if a['family']==b['family']:
            return False
        if a.get('site_id') and a.get('site_id')==b.get('site_id'):
            lo,hi = interval(a); other_lo,other_hi = interval(b)
            if lo is not None and other_lo is not None:
                # Do not stack unrelated anomalies from far-separated intervals of
                # the same well merely because their XY projection is identical.
                return max(lo,other_lo)-min(hi,other_hi) <= max(1., dz/2)
        return True

    def coincident_count(grouped):
        # At most four families; require one mutually compatible representative
        # from each family for the reported maximum, not a sum of all readings.
        keys = sorted(grouped)
        def supports(keys, selected=()):
            if not keys: return True
            return any(supports(keys[1:],(*selected,row)) for row in grouped[keys[0]]
                       if all(compatible_pair(row, prior) for prior in selected))
        for count in range(len(keys), MIN_FAMILIES-1, -1):
            if any(supports(subset) for subset in combinations(keys,count)):
                return count
        return 0

    def best_coincident_group(grouped):
        options = {family:sorted(((prospect_component(row,step,settings),row) for row in rows),
                                 key=lambda item:(-item[0],item[1]['observation_id']))
                   for family,rows in grouped.items()}
        families=sorted(options,key=lambda f:(-options[f][0][0],f))
        best_score=-1.;best=[]
        def search(index,chosen,score):
            nonlocal best_score,best
            upper=score+sum(options[f][0][0] for f in families[index:])
            if upper<best_score or (upper==best_score and len(chosen)+len(families)-index<=len(best)):
                return
            if index==len(families):
                if len(chosen)>=MIN_FAMILIES and (score>best_score or (score==best_score and len(chosen)>len(best))):
                    best_score=score;best=chosen
                return
            for points,row in options[families[index]]:
                if all(compatible_pair(row,prior) for _,prior in chosen):
                    search(index+1,[*chosen,(points,row)],score+points)
            search(index+1,chosen,score)
        search(0,[],0.)
        components=[{'family':row['family'],'method':row['method'],'observation_id':row['observation_id'],
                     'points':round(points,5),'weight':settings['prospect_weights'][row['family']]}
                    for points,row in best]
        return prospect_assessment(components,max(0.,best_score),len(best))

    # A record can vote only if it actually corroborates a different family.
    families, peak_by_cell, active_evidence, assessments = {}, {}, {}, {}
    for i, rows in evidence.items():
        values = list(rows.values())
        active = [a for a in values if any(compatible_pair(a,b) for b in values)]
        groups = defaultdict(list)
        for row in active: groups[row['family']].append(row)
        if len(groups)<MIN_FAMILIES or not set(groups)&ANOMALY_FAMILIES:
            continue
        peak = coincident_count(groups)
        if peak>=MIN_FAMILIES:
            families[i], peak_by_cell[i], active_evidence[i] = set(groups), peak, active
            assessments[i]=best_coincident_group(groups)
    eligible = set(families)
    # Preserve single-family anomalies in the existing recognition report; only
    # coincident independent families produce an actual prospective footprint.
    remaining = set(eligible)
    areas = []
    while remaining:
        first = min(remaining); remaining.remove(first)
        cells = [first]; queue = deque([first])
        while queue:
            index = queue.popleft(); x,y = index%nx,index//nx
            for xx,yy in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if not (0<=xx<nx and 0<=yy<ny): continue
                other = yy*nx+xx
                # Avoid merging footprints whose coincident evidence is unrelated.
                if other in remaining and len(families[index]&families[other])>=MIN_FAMILIES:
                    remaining.remove(other);cells.append(other);queue.append(other)
        records = {}
        for index in cells:
            for row in active_evidence[index]:
                key = (row['method'],row['observation_id'],row.get('analyte',''))
                if key not in records or row['distance_to_cell_center_m']<records[key]['distance_to_cell_center_m']:
                    records[key]=row
        ordered = sorted(records.values(),key=lambda r:(r['family'],r['method'],r['observation_id'],r.get('analyte','')))
        all_families = sorted({r['family'] for r in ordered})
        peak = max(peak_by_cell[i] for i in cells)
        centroid = tuple(sum(center(i)[k] for i in cells)/len(cells) for k in range(2))
        representative = min(cells,key=lambda i:(-assessments[i]['score'],-peak_by_cell[i],math.dist(center(i),centroid),i))
        areas.append({'kind':'unconfirmed_prospect','center_xy_m':list(center(representative)),
            'surface_cells':sorted(cells),'footprint_area_m2':len(cells)*dx*dy,
            'bounds_xy_m':{'x':[min(i%nx for i in cells)*dx,(max(i%nx for i in cells)+1)*dx],
                           'y':[min(i//nx for i in cells)*dy,(max(i//nx for i in cells)+1)*dy]},
            'families':all_families,'max_coincident_families':peak,
            'methods':sorted({r['method'] for r in ordered}), 'observed_analytes':sorted({r['analyte'] for r in ordered if 'analyte' in r}),
            'priority':'higher' if assessments[representative]['score']>=settings['prospect_higher_priority_score'] else 'candidate',
            'assessment':assessments[representative],
            'undrilled_surface_cell_count':sum(i not in drilled for i in cells),
            'evidence':ordered})
    areas.sort(key=lambda a:(-a['assessment']['score'],-a['max_coincident_families'],-len(a['surface_cells']),a['center_xy_m']))
    for index, area in enumerate(areas,1):
        area['prospect_id']=f'PROSPECT-{index:03d}'
    return areas
