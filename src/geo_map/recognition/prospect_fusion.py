"""Observation-only fusion for ordinary mineral hypotheses.

Surface screening and measured subsurface evidence are separate products. Neither
is used to create ore voxels or resource estimates. The index is not a probability.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque
from statistics import median

from ..geology.boreholes import point as borehole_point
from .evidence_assessment import clamp, duplicate_quality, fusion_assessment, sample_quality
from ..observations.geophysical_observations import geophysical_rows
from .reconstruction import Grid
from .recognition_spatial import index_points, nearest_point

from .prospect_profiles import is_ordinary_rule, resolve_profiles


def _valid_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _quality(row, qc, settings):
    if row.get('qc_type', 'primary') != 'primary':
        return 0.
    flag = sample_quality(row, qc)
    return settings['quality_factors'].get(flag, 0.)


def _signal_rows(rows, field, *, absolute=False, relative_floor=0., absolute_floor=0., neighbors=12):
    """Continuous robust residuals. A reading need not exceed a binary anomaly threshold."""
    rows = sorted((r for r in rows if _valid_number(r.get(field))), key=lambda r:r['observation_id'])
    if len(rows) < 8:
        return []
    values = [r[field] for r in rows]
    global_bg = median(values)
    global_scale = 1.4826 * median(abs(v-global_bg) for v in values)
    result = []
    for index, row in enumerate(rows):
        x,y = row['x_m'],row['y_m']
        closest = sorted((math.hypot(x-r['x_m'], y-r['y_m']), i) for i,r in enumerate(rows) if i != index)
        local = [rows[i][field] for _,i in closest[:neighbors]]
        background = median(local)
        scale = max(1.4826*median(abs(v-background) for v in local), global_scale*.5,
                    abs(background)*relative_floor, absolute_floor, 1e-12,
                    row.get('measurement_floor', 0.))
        deviation = row[field]-background
        global_dev = row[field]-global_bg
        local_z = (abs(deviation) if absolute else deviation)/scale
        global_z = (abs(global_dev) if absolute else global_dev)/max(
            global_scale, abs(global_bg)*relative_floor, absolute_floor, row.get('measurement_floor',0.),1e-12)
        # Global component preserves broad trends; local component preserves local contrast.
        strength = clamp((max(local_z, .7*global_z)-.45)/3.5)
        result.append({**row,'strength':strength,'local_background':background,'robust_scale':scale,
                       'local_residual':deviation})
    return result


def _feature_grid(rows, grid, radius):
    """Distance-weighted surface signal, with missing kept distinct from zero."""
    indexed = index_points(rows, radius)
    values = {}
    for i in range(grid.nx*grid.ny):
        x,y,_ = grid.center(i)
        gx,gy = math.floor(x/radius),math.floor(y/radius)
        candidates=[]
        for ix in range(gx-1,gx+2):
            for iy in range(gy-1,gy+2):
                for row in indexed.get((ix,iy),[]):
                    d=math.hypot(x-row['x_m'],y-row['y_m'])
                    if d<=radius:
                        candidates.append((d,row))
        if not candidates:
            continue
        candidates=sorted(candidates,key=lambda item:(item[0],item[1]['observation_id']))[:4]
        weighted=[(1/max(d,radius*.15)**2,row) for d,row in candidates]
        strength=sum(w*r['strength']*r.get('quality_factor',1.) for w,r in weighted)/sum(w for w,_ in weighted)
        # Do not infer full support at the edge of the measured neighbourhood.
        strength*=1-.35*clamp(candidates[0][0]/radius)
        d,representative=max(candidates,key=lambda item:(item[1]['strength']*item[1].get('quality_factor',1.)/(1+item[0]/radius),-item[0]))
        values[i]=(strength,{**representative,'distance_to_cell_center_m':round(d,4)})
    return values


def _component(family, weight, support=None, record=None, *, contradiction=0.):
    record=record or {}
    return {'family':family,'weight':weight,'support':support,'contradiction':contradiction,
            'observation_id':record.get('observation_id','—'),'method':record.get('method')}


def _evidence(row):
    return {k:v for k,v in row.items() if k not in ('measurement_floor','strength')}


def _known_cells(model):
    return {i for zone in model['mineral_zones'] for i,_ in zone['cells']}


def _surface(observations, model, rules, grid, settings, qc, profiles):
    tables=observations['tables']; cfg=settings['prospect_fusion']; plane=grid.nx*grid.ny
    dx,dy,_=grid.steps
    known={i%plane for i in _known_cells(model)}
    points=defaultdict(list)
    for row in tables.get('surface_geochemistry',[]):
        quality=_quality(row,qc,settings)
        if quality and row.get('result_qualifier') in (None,'','eq') and _valid_number(row.get('result_value')):
            points[row['analyte'],row['unit']].append({
                'observation_id':row['sample_id'],'method':'soil_geochemistry','family':'geochemistry',
                'analyte':row['analyte'],'unit':row['unit'],'x_m':row['x_m'],'y_m':row['y_m'],
                'value':row['result_value'],'quality_factor':quality,
                'measurement_floor':(row.get('detection_limit',0.) or 0.)*.15})
    def radius(count):
        return max(math.hypot(dx,dy)/2, cfg['surface_radius_factor']*math.sqrt(grid.width*grid.height/max(1,count)))
    soil={}
    supported_keys={(r['mineral'],r['grade']['unit']) for r in rules}
    for key, rows in points.items():
        if key in supported_keys:
            soil[key]=_feature_grid(_signal_rows(rows,'value',relative_floor=.04,neighbors=cfg['local_neighbors']),grid,radius(len(rows)))
    magnetic_rows=[{'observation_id':r['observation_id'],'method':'surface_magnetic','family':'magnetic',
        'x_m':r['x_m'],'y_m':r['y_m'],'value':r['magnetic_anomaly_nt'],'unit':'nT','measurement_floor':3*(r.get('magnetic_sigma_nt') or 0.)}
        for r in geophysical_rows(tables,'magnetic') if _valid_number(r.get('magnetic_anomaly_nt'))]
    magnetic=_feature_grid(_signal_rows(magnetic_rows,'value',absolute=True,absolute_floor=2.,
                                neighbors=cfg['local_neighbors']),grid,radius(len(magnetic_rows))) if magnetic_rows else {}
    outcrops=[r for r in tables.get('outcrop_observations',[]) if r.get('observed_rock_id')]
    rock_radius=radius(len(tables.get('terrain_observations',[])) or len(outcrops))
    rock_index=index_points(outcrops,rock_radius)
    contact_index=index_points(tables.get('surface_contacts',()),rock_radius)
    rocks={}
    for i in range(plane):
        found=nearest_point(rock_index,grid.center(i)[:2],rock_radius)
        if found:
            d,r=found
            rocks[i]={'family':'geology','method':'outcrop','observation_id':r['observation_id'],
                      'x_m':r['x_m'],'y_m':r['y_m'],'rock_id':r['observed_rock_id'],
                      'confidence':r.get('confidence'),'distance_to_cell_center_m':round(d,4)}
    fields=[]; candidates={}
    for rule in rules:
        key=rule['mineral'],rule['grade']['unit']; rid=rule['id']
        profile=profiles[rid]['surface']; weights=profile['weights']
        use_magnetic='magnetic' in weights
        if not soil.get(key) and not (use_magnetic and magnetic):
            fields.append({'mineral_id':rid,'mineral_name':rule['name'],'scores':[None]*plane,'coverage':[0.]*plane,
                           'interpretation':'surface_screening_index_not_probability'})
            continue
        rock_ids=set(rule['geological_model'].get('host_rock_ids',[]))|{rule['geological_model'].get('body_rock_id')}
        contact_rocks=set(rule['geological_model'].get('contact_rock_ids',[]))
        # The observation-derived lithology is context, not a new measurement.
        # Distinguish observed and interpolated cells and never project a depth.
        compatible_codes={i+1 for i,r in enumerate(model['rock_catalog']) if r['id'] in rock_ids}
        columns={}
        for i in range(plane):
            count=compatible=observed=0.
            for index in range(i,grid.size,plane):
                support=model['lithology_support'][index]
                if support<=0:continue
                weight=1. if support==2 else .4
                count+=weight
                if model['lithology'][index] in compatible_codes:
                    compatible+=weight
                    observed+=int(support==2)
            if count:
                columns[i]=(clamp(compatible/count*2)*(.65 if observed else .4), compatible>0)
        values=[]; coverage=[]
        for i in range(plane):
            geochem=soil.get(key,{}).get(i)
            mag=magnetic.get(i) if use_magnetic else None
            outcrop=rocks.get(i)
            # An exposed host is weak context only. A different surface rock does
            # not disprove a buried body.
            rock_support=(.65*{'low':.5,'medium':.85,'high':1.}.get(outcrop.get('confidence'),1.)
                         if outcrop['rock_id'] in rock_ids else 0.) if outcrop else None
            lith=columns.get(i)
            geo_record=outcrop
            if contact_index and contact_rocks:
                def compatible_contact(row):
                    a,b=row['rock_a_id'],row['rock_b_id']
                    return (a in rock_ids and b in contact_rocks) or (b in rock_ids and a in contact_rocks)
                nearby=nearest_point(contact_index,grid.center(i)[:2],rock_radius,compatible_contact)
                if nearby:
                    distance,contact=nearby
                    support=.8*(1-.5*distance/rock_radius)
                    if rock_support is None or support>rock_support:
                        rock_support=support
                        geo_record={'family':'geology','method':'surface_contact','observation_id':contact['observation_id'],
                                    'x_m':contact['x_m'],'y_m':contact['y_m'],'distance_to_cell_center_m':round(distance,4)}
            if lith is not None and (rock_support is None or lith[0]>rock_support):
                rock_support=lith[0]
                geo_record={'family':'geology','method':'reconstructed_lithology','observation_id':f'column-{i}',
                            'x_m':grid.center(i)[0],'y_m':grid.center(i)[1],'distance_to_cell_center_m':0.,
                            'derived':True}
            components=[_component('geochemistry',weights['geochemistry'],geochem[0] if geochem else None,geochem[1] if geochem else None),
                        _component('geology',weights['geology'],rock_support,geo_record)]
            if use_magnetic:components.append(_component('magnetic',weights['magnetic'],mag[0] if mag else None,mag[1] if mag else None))
            assessment=fusion_assessment(components)
            # Without a measured physical/geochemical signal, geology alone
            # cannot nominate a location. Do not treat covered neutral cells as missing.
            measured=geochem is not None or mag is not None
            values.append(assessment['score'] if measured else None)
            coverage.append(assessment['coverage_score'] if measured else 0.)
            signal=max(geochem[0] if geochem else 0.,mag[0] if mag else 0.)
            if i in known or not measured or signal<cfg['minimum_signal'] or assessment['score']<cfg['surface_threshold']:
                continue
            if assessment['coverage_score']<profile['minimum_coverage'] or assessment['independent_support_families']<profile['minimum_families']:
                continue
            # A magnetic-only excursion does not identify a type without host context.
            if use_magnetic and (geochem is None or geochem[0]<cfg['minimum_signal']) and not (rock_support and rock_support>=.25):
                continue
            if not use_magnetic and (rock_support is None or rock_support<=0) and signal<.45:
                continue
            evidence=[_evidence(s[1]) for s in (geochem,mag) if s and s[0]>0]
            if rock_support and geo_record:evidence.append(geo_record)
            if not evidence:continue
            candidate={'mineral_id':rid,'mineral_name':rule['name'],'assessment':assessment,'evidence':evidence}
            if i not in candidates or assessment['score']>candidates[i]['assessment']['score']:
                candidates[i]=candidate
        fields.append({'mineral_id':rid,'mineral_name':rule['name'],'scores':values,'coverage':coverage,
                       'interpretation':'surface_screening_index_not_probability'})
    # Fixed area budget limits excessive footprints; threshold still permits no result.
    limit=max(1,math.floor(cfg['maximum_surface_fraction']*plane))
    selected=set(sorted(candidates,key=lambda i:(-candidates[i]['assessment']['score'],i))[:limit])
    return fields,candidates,selected


def _areas(grid,candidates,selected,settings,observations):
    dx,dy,_=grid.steps;plane=grid.nx*grid.ny
    drilled=set()
    for h in observations['tables'].get('borehole_collars',[]):
        if h.get('collar_elevation_m') is None:continue
        def coord(distance):
            x,y,z=borehole_point(h,distance)
            return x,y,grid.top-h['collar_elevation_m']+z
        drilled.update(i%plane for i,_,_ in grid.segment(coord(0),coord(h['total_depth_m'])))
    remaining=set(selected);areas=[]
    while remaining:
        first=min(remaining);remaining.remove(first)
        candidate=candidates[first];rid=candidate['mineral_id'];cells=[first];queue=deque([first])
        while queue:
            i=queue.popleft();x,y=i%grid.nx,i//grid.nx
            for xx,yy in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                j=yy*grid.nx+xx
                if 0<=xx<grid.nx and 0<=yy<grid.ny and j in remaining and candidates[j]['mineral_id']==rid:
                    remaining.remove(j);cells.append(j);queue.append(j)
        representative=min(cells,key=lambda i:(-candidates[i]['assessment']['score'],i))
        candidate=candidates[representative];a=candidate['assessment']
        evidence={}
        for i in cells:
            for row in candidates[i]['evidence']:
                key=row['family'],row['observation_id'],row.get('analyte','')
                if key not in evidence or row['distance_to_cell_center_m']<evidence[key]['distance_to_cell_center_m']:
                    evidence[key]=row
        ordered=[evidence[k] for k in sorted(evidence)]
        areas.append({'kind':'unconfirmed_prospect','hypothesis':{'mineral_id':rid,'name':candidate['mineral_name']},
            'center_xy_m':list(grid.center(representative)[:2]),'surface_cells':sorted(cells),'cell_scores':[[i,candidates[i]['assessment']['score']] for i in sorted(cells)],
            'footprint_area_m2':len(cells)*dx*dy,
            'bounds_xy_m':{'x':[min(i%grid.nx for i in cells)*dx,(max(i%grid.nx for i in cells)+1)*dx],
                           'y':[min(i//grid.nx for i in cells)*dy,(max(i//grid.nx for i in cells)+1)*dy]},
            'families':sorted({r['family'] for r in ordered}),
            'max_coincident_families':max(candidates[i]['assessment']['independent_support_families'] for i in cells),
            'methods':sorted({r['method'] for r in ordered}),'observed_analytes':sorted({r['analyte'] for r in ordered if 'analyte' in r}),
            'priority':'higher' if a['score']>=settings['prospect_higher_priority_score'] else 'candidate',
            'assessment':a,'undrilled_surface_cell_count':sum(i not in drilled for i in cells),'evidence':ordered})
    areas.sort(key=lambda a:(-a['assessment']['score'],-len(a['surface_cells']),a['center_xy_m']))
    for i,a in enumerate(areas,1):a['prospect_id']=f'PROSPECT-{i:03d}'
    return areas


def _subsurface(observations,model,rules,grid,settings,qc,rock_catalog,magnetic_log,profiles):
    """Only measured borehole intervals, never a surface-to-depth projection."""
    tables=observations['tables'];known=_known_cells(model);cfg=settings['prospect_fusion']
    holes={h['hole_id']:h for h in tables.get('borehole_collars',[])}
    logs=defaultdict(list);properties=defaultdict(list);structures=defaultdict(list);assays=defaultdict(list)
    for row in tables.get('borehole_lithology',[]):logs[row['hole_id']].append(row)
    for row in tables.get('downhole_properties',[]):properties[row['hole_id']].append(row)
    for row in tables.get('structural_observations',[]):structures[row['hole_id']].append(row)
    for row in tables.get('borehole_assays',[]):assays[(row['analyte'],row['unit'])].append(row)
    from .recognition import _core_property_evidence
    rocks={r['id']:r for r in (rock_catalog or {}).get('rocks',[])} if isinstance(rock_catalog,dict) else {}
    result={}
    for rule in rules:
        threshold=rule['grade']['display_threshold'];key=rule['mineral'],rule['grade']['unit']
        profile=profiles[rule['id']]['subsurface']; weights=profile['weights']
        for row in assays.get(key,[]):
            hole=holes.get(row['hole_id']);quality=_quality(row,qc,settings);value=row.get('result_value')
            if not hole or hole.get('collar_elevation_m') is None or not quality or not _valid_number(value):continue
            if row.get('result_qualifier') not in (None,'','eq') or not 0<value<threshold:continue
            strength=clamp(value/threshold)*quality
            if strength<cfg['minimum_signal']:continue
            start,end=row['from_m'],row['to_m']
            if end<=start:continue
            host=set(rule['geological_model'].get('host_rock_ids',[]))|{rule['geological_model'].get('body_rock_id')}
            relevant=[r for r in logs[hole['hole_id']] if max(start,r['from_m'])<min(end,r['to_m'])]
            covered=sum(max(0.,min(end,r['to_m'])-max(start,r['from_m'])) for r in relevant)
            suitable=sum(max(0.,min(end,r['to_m'])-max(start,r['from_m'])) for r in relevant if r['observed_rock_id'] in host)
            geology=clamp(suitable/(end-start)) if covered else None
            conflict=clamp((covered-suitable)/(end-start)) if covered else 0.
            # Structural observations only contribute in the actual measured interval.
            structure=next((r for r in structures[hole['hole_id']] if r.get('confidence')!='low' and
                r.get('depth_m') is not None and start<=r['depth_m']<end and r.get('feature_type') in ('fault','contact')),None)
            if structure and geology:geology=max(geology,.65)
            core_rows=[r for r in properties[hole['hole_id']] if r.get('from_m') is not None and r.get('to_m') is not None and
                       max(start,r['from_m'])<min(end,r['to_m'])]
            core=(_core_property_evidence(rule,sorted(relevant,key=lambda r:r['from_m']),sorted(core_rows,key=lambda r:r['from_m']),rocks,start,end,settings['quality_factors']) or {}) if rocks and core_rows else {}
            core_support=clamp(core.get('quality_compatible_length_m',0.)/(end-start)) if core.get('evaluated_length_m') else None
            core_conflict=clamp(core.get('quality_conflicting_length_m',0.)/(end-start))
            components=[_component('assay',weights['assay'],strength,{'observation_id':row['sample_id'],'method':'borehole_assay'}),
                        _component('geology',weights['geology'],geology,{'observation_id':(structure or next(iter(relevant),{})).get('observation_id','—'),'method':'borehole_lithology'},contradiction=conflict),
                        _component('core',weights['core'],core_support,{'observation_id':next(iter(core_rows),{}).get('measurement_id','—'),'method':'downhole_properties'},contradiction=core_conflict)]
            if 'magnetic' in weights:
                matches=[r for r in magnetic_log.anomalies.get(hole['hole_id'],[]) if max(start,r['from_m'])<min(end,r['to_m'])]
                logged=any(max(start,r['from_m'])<min(end,r['to_m']) for r in tables.get('downhole_magnetic',[]) if r['hole_id']==hole['hole_id'])
                strength=max((clamp(r['deviation_si']/r['deviation_threshold_si']/2) for r in matches),default=0.)
                components.append(_component('magnetic',weights['magnetic'],strength if logged else None,
                  {'observation_id':next(iter(matches),{}).get('measurement_id','—'),'method':'downhole_magnetic'}))
            assessment=fusion_assessment(components)
            if (assessment['score']<cfg['subsurface_threshold'] or assessment['coverage_score']<profile['minimum_coverage']
                    or assessment['independent_support_families']<profile['minimum_families']):continue
            def coord(distance):
                x,y,z=borehole_point(hole,distance)
                return x,y,grid.top-hole['collar_elevation_m']+z
            for index,_,_ in grid.segment(coord(start),coord(end)):
                if index in known:continue
                token=rule['id'],index
                entry={'kind':'unconfirmed_sample_hypothesis','mineral_id':rule['id'],'mineral_name':rule['name'],
                       'cell_index':index,'hole_id':hole['hole_id'],'sample_id':row['sample_id'],'from_m':start,'to_m':end,
                       'assessment':assessment}
                if token not in result or assessment['score']>result[token]['assessment']['score']:result[token]=entry
    return sorted(result.values(),key=lambda r:(-r['assessment']['score'],r['mineral_id'],r['cell_index']))


def fuse_prospects(observations,model,mineral_catalog,settings,rock_catalog,magnetic_log):
    dims=model['dimensions'];grid=Grid(dims['width_m'],dims['height_m'],dims['top_elevation_m'],dims['bottom_elevation_m'],
                                       dims['width_cells'],dims['height_cells'],dims['depth_cells'])
    profiles=resolve_profiles(settings['prospect_fusion'])
    rules=sorted((r for r in mineral_catalog['minerals'] if r['id'] in profiles and is_ordinary_rule(r)),key=lambda r:r['id'])
    qc=duplicate_quality(observations['tables'].get('quality_control',[]))
    fields,candidates,selected=_surface(observations,model,rules,grid,settings,qc,profiles)
    areas=_areas(grid,candidates,selected,settings,observations)
    subsurface=_subsurface(observations,model,rules,grid,settings,qc,rock_catalog,magnetic_log,profiles)
    return areas,{'surface_fields':fields,'subsurface_hypotheses':subsurface,
                  'supported_mineral_ids':[r['id'] for r in rules],
                  'interpretation':'unconfirmed_hypotheses_only_no_resource_estimates'}
