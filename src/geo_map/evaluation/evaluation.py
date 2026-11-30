"""Offline evaluation of synthetic maps; never called by the recognizer.

Compare the represented positive volumes exactly in a common elevation datum,
without resampling either grid or counting the large barren background.
"""
from __future__ import annotations

import math
from collections import defaultdict
from statistics import mean, stdev

from ..recognition.resource_estimates import grade_mass_fraction

STAGES = {'observed':(2,), 'interpolated':(2,1), 'all':(2,1,3)}
STAGE_LABELS = {'observed':'Положительные пробы','interpolated':'Пробы + интерполяция','all':'Все рудные ячейки'}
METRICS = ('precision','recall','f1','iou')
RESOURCE_KEYS = ('volume_m3','ore_mass_t','component_mass_t')


def _number(value, label, *, positive=False):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or (positive and value<=0):
        raise ValueError(f'Некорректное значение {label}: {value}')
    return float(value)


def _count(value,label):
    if isinstance(value,bool) or not isinstance(value,int) or value<=0:
        raise ValueError(f'Некорректное число ячеек {label}')
    return value


def _close(a,b):
    return math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-7)


def _overlaps(lo,hi,step,count):
    """Intersect a half-open interval with grid cells; return index and length."""
    if hi<=lo:return
    start=max(0,math.floor(lo/step));stop=min(count,math.ceil(hi/step))
    for i in range(start,stop):
        length=min(hi,(i+1)*step)-max(lo,i*step)
        if length>1e-10:yield i,length


def overlap_metrics(truth, predicted, intersection, *, unit='m3'):
    """Undefined ratios are None, never perfect scores for empty maps."""
    if not all(math.isfinite(x) and x>=0 for x in (truth,predicted,intersection)):
        raise ValueError('Некорректные площади или объёмы для метрик')
    if intersection>min(truth,predicted) and not _close(intersection,min(truth,predicted)):
        raise ValueError('Пересечение превосходит истинную или предсказанную область')
    tp=min(intersection,truth,predicted)
    fp=max(0.,predicted-tp);fn=max(0.,truth-tp)
    return {f'truth_{unit}':truth,f'predicted_{unit}':predicted,
            f'tp_{unit}':tp,f'fp_{unit}':fp,f'fn_{unit}':fn,
            'precision':tp/predicted if predicted else None,
            'recall':tp/truth if truth else None,
            'f1':2*tp/(truth+predicted) if truth+predicted else None,
            'iou':tp/(tp+fp+fn) if tp+fp+fn else None}


def resource_error(truth, predicted):
    if truth is None or predicted is None:
        return {'truth':truth,'predicted':predicted,'signed_error':None,'absolute_error':None,
                'relative_error_pct':None,'absolute_relative_error_pct':None}
    difference=predicted-truth
    return {'truth':truth,'predicted':predicted,'signed_error':difference,'absolute_error':abs(difference),
            'relative_error_pct':100*difference/truth if truth else None,
            'absolute_relative_error_pct':100*abs(difference)/truth if truth else None}


def _truth_segments(rows, rock_intervals):
    """Union same-mineral intervals, splitting at grade and rock-density boundaries.

    Overlapping grades for the same analyte are summed, just as TruthSampler does,
    while spatial volume and host-rock mass are counted only once per mineral.
    """
    cuts={v for row in rows for v in (row['from_depth_m'],row['to_depth_m'])}
    top,bottom=min(cuts),max(cuts)
    for rock in rock_intervals:
        for v in (rock['from_depth_m'],rock['to_depth_m']):
            if top<v<bottom:cuts.add(v)
    edges=sorted(cuts)
    for lo,hi in zip(edges,edges[1:]):
        middle=(lo+hi)/2
        active=[r for r in rows if r['from_depth_m']<=middle<r['to_depth_m']]
        if not active:continue
        rock=next((r for r in rock_intervals if r['from_depth_m']<=middle<r['to_depth_m']),None)
        density=(rock or {}).get('properties',{}).get('density_g_cm3')
        if isinstance(density,bool) or not isinstance(density,(int,float)) or not math.isfinite(density) or density<=0:density=None
        grade=sum(r['average_grade'] for r in active)
        yield lo,hi,density,grade


def evaluate_map(truth, reconstructed, mineral_catalog, *, observations=None):
    """Return per-mineral and cumulative-stage metrics in physical units."""
    if truth.get('map_kind')!='synthetic_ground_truth':raise ValueError('Нужна истинная синтетическая карта')
    if reconstructed.get('data_kind')!='reconstructed_geological_map' or reconstructed.get('grid_order')!='z_y_x':
        raise ValueError('Нужна восстановленная карта с порядком сетки z_y_x')
    reference=truth.get('terrain',{}).get('vertical_reference','depth_positive_down_from_datum')
    if reference!='depth_positive_down_from_datum' or reconstructed.get('vertical_reference')!='common_observed_elevation_datum':
        raise ValueError('Несовместимые вертикальные системы отсчёта')
    td,rd=truth['dimensions'],reconstructed['dimensions']
    tx,ty=(_count(td[k],k) for k in ('width_cells','height_cells'))
    nx,ny,nz=(_count(rd[k],k) for k in ('width_cells','height_cells','depth_cells'))
    ts=_number(td['cell_size_m'],'cell_size_m',positive=True)
    truth_depth=_number(td['depth_m'],'depth_m',positive=True)
    dx,dy,dz=(_number(rd[k],k,positive=True) for k in ('cell_size_x_m','cell_size_y_m','depth_step_m'))
    top=_number(rd['top_elevation_m'],'top_elevation_m');bottom=_number(rd['bottom_elevation_m'],'bottom_elevation_m')
    for k,a,b in [('width_m',tx*ts,nx*dx),('height_m',ty*ts,ny*dy)]:
        if not _close(a,b) or not _close(a,td[k]) or not _close(b,rd[k]):raise ValueError(f'Карты имеют разные или некорректные горизонтальные размеры: {k}')
    if not _close(top-bottom,nz*dz):raise ValueError('Некорректный вертикальный размер восстановленной сетки')
    plane=nx*ny;block_volume=dx*dy*dz;true_area=ts*ts
    catalog={r['id']:r for r in mineral_catalog['minerals']}
    by_analyte=defaultdict(list)
    for r in catalog.values():by_analyte[r['mineral'],r['grade']['unit']].append(r['id'])
    deposits={row['id']:row for row in truth.get('deposits',[])}
    labels={};units={}
    def register(mid,analyte,unit,name=None):
        if mid in units and units[mid]!=unit:raise ValueError(f'Несовместимые единицы содержания для {mid}')
        rule=catalog.get(mid)
        if rule and (analyte!=rule['mineral'] or unit!=rule['grade']['unit']):raise ValueError(f'Несовместимый компонент для {mid}')
        units[mid]=unit;labels[mid]=name or (rule or {}).get('name',analyte)
    predicted=defaultdict(dict);predicted_counts=defaultdict(lambda:defaultdict(int))
    predicted_resources=defaultdict(list);known_projection=set()
    for zone in reconstructed.get('mineral_zones',[]):
        mid=zone['mineral_id'];register(mid,zone['analyte'],zone['unit'],zone.get('name'))
        zone_cells=set()
        for index,status in zone['cells']:
            if isinstance(index,bool) or not isinstance(index,int) or not 0<=index<plane*nz or isinstance(status,bool) or status not in (1,2,3):
                raise ValueError(f'Некорректная ячейка зоны {zone.get("zone_id")}')
            if index in predicted[mid]:raise ValueError(f'Повтор ячейки одного минерала: {mid}, {index}')
            predicted[mid][index]=status;predicted_counts[mid][status]+=1;zone_cells.add(index);known_projection.add(index%plane)
        resources=zone.get('resources',{})
        geometry_volume=resources.get('block_volume_m3',resources.get('volume_m3'))
        if geometry_volume is not None and not _close(geometry_volume,len(zone_cells)*block_volume):
            raise ValueError(f'Геометрический объём не совпадает с ячейками зоны {zone.get("zone_id")}')
        if resources.get('block_volume_m3') is not None:
            volume=_number(resources['volume_m3'],'volume_m3')
            if volume<0 or (volume>geometry_volume and not _close(volume,geometry_volume)):
                raise ValueError('Оценочный заполненный объём вне границ блочной модели')
        predicted_resources[mid].append(resources)
    prospective=set()
    for area in reconstructed.get('prospective_areas',[]):
        for index in area['surface_cells']:
            if isinstance(index,bool) or not isinstance(index,int) or not 0<=index<plane:raise ValueError('Некорректная проекция перспективного участка')
            prospective.add(index)
    if prospective & known_projection:raise ValueError('Проекция перспективного участка пересекает известную рудную зону')
    truth_vol=defaultdict(float);truth_inside=defaultdict(float);intersections=defaultdict(lambda:defaultdict(float))
    ore_mass=defaultdict(float);component_mass=defaultdict(float);mass_unknown=set();component_unknown=set()
    matched_ore=defaultdict(float);matched_component=defaultdict(float);matched_mass_unknown=set();matched_component_unknown=set()
    truth_projected=known_overlap=prospect_overlap=0.
    seen=set()
    for cell in truth['cells']:
        ix,iy=cell['x_index'],cell['y_index']
        if isinstance(ix,bool) or isinstance(iy,bool) or not isinstance(ix,int) or not isinstance(iy,int) or not (0<=ix<tx and 0<=iy<ty) or (ix,iy) in seen:
            raise ValueError('Истинная карта содержит неверные или повторяющиеся координаты')
        seen.add((ix,iy));rows=defaultdict(list)
        for row in cell.get('mineralization',[]):
            lo=_number(row['from_depth_m'],'from_depth_m');hi=_number(row['to_depth_m'],'to_depth_m')
            if hi<=lo or lo< -cell.get('surface_elevation_m',0)-1e-6 or hi>truth_depth+1e-6:
                raise ValueError('Минерализованный интервал вне истинной карты или имеет неположительную длину')
            grade=_number(row['average_grade'],'average_grade')
            if grade<0:raise ValueError('Отрицательное содержание на истинной карте')
            mid=deposits.get(row.get('deposit_id'),{}).get('mineral_id')
            if not mid:
                matches=by_analyte[row['mineral'],row['grade_unit']]
                if len(matches)!=1:raise ValueError(f'Неоднозначный тип минерала: {row["mineral"]}')
                mid=matches[0]
            register(mid,row['mineral'],row['grade_unit'])
            rows[mid].append(row)
        if not rows:continue
        x_over=list(_overlaps(ix*ts,(ix+1)*ts,dx,nx));y_over=list(_overlaps(iy*ts,(iy+1)*ts,dy,ny))
        columns=[(y*nx+x,w*h) for x,w in x_over for y,h in y_over]
        truth_projected+=true_area
        known_overlap+=sum(area for col,area in columns if col in known_projection)
        prospect_overlap+=sum(area for col,area in columns if col in prospective)
        for mid,records in rows.items():
            for lo,hi,density,grade in _truth_segments(records,cell.get('intervals',[])):
                volume=true_area*(hi-lo);truth_vol[mid]+=volume
                if density is None:
                    mass_unknown.add(mid);component_unknown.add(mid)
                else:
                    mass=volume*density;ore_mass[mid]+=mass
                    fraction=grade_mass_fraction(grade,units[mid])
                    if fraction is None:component_unknown.add(mid)
                    else:component_mass[mid]+=mass*fraction
                z_over=list(_overlaps(lo+top,hi+top,dz,nz))
                truth_inside[mid]+=true_area*sum(length for _,length in z_over)
                cells=predicted.get(mid,{})
                if not cells:continue
                for z,length in z_over:
                    for col,area in columns:
                        status=cells.get(z*plane+col)
                        if status:
                            intersection=length*area;intersections[mid][status]+=intersection
                            if density is None:
                                matched_mass_unknown.add(mid);matched_component_unknown.add(mid)
                            else:
                                mass=intersection*density;matched_ore[mid]+=mass
                                fraction=grade_mass_fraction(grade,units[mid])
                                if fraction is None:matched_component_unknown.add(mid)
                                else:matched_component[mid]+=mass*fraction
    if len(seen)!=tx*ty:raise ValueError('Истинная карта содержит пропущенные горизонтальные ячейки')
    minerals=[]
    for mid in sorted(set(truth_vol)|set(predicted)):
        truth_volume=truth_vol[mid];within=truth_inside[mid]
        volume_by_status={status:predicted_counts[mid][status]*block_volume for status in (1,2,3)}
        full_pred=sum(volume_by_status.values());stage_metrics={}
        for stage,statuses in STAGES.items():
            v=sum(volume_by_status[s] for s in statuses);over=sum(intersections[mid][s] for s in statuses)
            row=overlap_metrics(truth_volume,v,over);row['recall_within_grid']=min(over,within)/within if within else None
            stage_metrics[stage]=row
        def predicted_quantity(key, entries=None):
            entries=predicted_resources[mid] if entries is None else entries
            if not entries:return 0.
            values=[r.get(key) for r in entries]
            if any(v is None for v in values):return None
            checked=[_number(v,key) for v in values]
            if any(v<0 for v in checked):raise ValueError(f'Отрицательная масса для {mid}')
            return sum(checked)
        true_resources={'volume_m3':truth_volume,'ore_mass_t':None if mid in mass_unknown else ore_mass[mid],
                        'component_mass_t':None if mid in component_unknown else component_mass[mid]}
        entries=predicted_resources[mid]
        filled_volume=predicted_quantity('volume_m3') if entries and all(r.get('volume_m3') is not None for r in entries) else full_pred
        resources={'volume_m3':resource_error(truth_volume,filled_volume),
            **{key:resource_error(true_resources[key],predicted_quantity(key)) for key in ('ore_mass_t','component_mass_t')}}
        scenario_results={};baseline={};baseline_detected={}
        true_detected={'volume_m3':stage_metrics['all']['tp_m3'],
                       'ore_mass_t':None if mid in matched_mass_unknown else matched_ore[mid],
                       'component_mass_t':None if mid in matched_component_unknown else matched_component[mid]}
        detected={key:resource_error(value,resources[key]['predicted']) for key,value in true_detected.items()}
        partial=bool(reconstructed.get('parameters',{}).get('resource_assessment')) or any('scenarios' in r for r in entries)
        if partial and all('scenarios' in r for r in entries):
            for key,truth_value in true_resources.items():
                estimates={name:predicted_quantity(key,[r['scenarios'][name] for r in entries]) for name in ('lower','base','upper')}
                low,high=estimates['lower'],estimates['upper']
                scenario_results[key]={'truth':truth_value,**estimates,
                    'truth_in_range':None if truth_value is None or low is None or high is None else low-1e-8<=truth_value<=high+1e-8}
            references=[r['full_block_reference'] for r in entries]
            baseline={key:resource_error(value,predicted_quantity(key,references)) for key,value in true_resources.items()}
            baseline_detected={key:resource_error(value,predicted_quantity(key,references)) for key,value in true_detected.items()}
        minerals.append({'mineral_id':mid,'name':labels[mid],'grade_unit':units[mid],
            'truth_within_grid_m3':within,'truth_outside_grid_m3':max(0.,truth_volume-within),
            'stages':stage_metrics,'individual_status':{str(s):{
                'predicted_m3':volume_by_status[s],'tp_m3':intersections[mid][s],
                'precision':min(intersections[mid][s],volume_by_status[s])/volume_by_status[s] if volume_by_status[s] else None} for s in (2,1,3)},
            'resource_errors':resources, 'resource_scenarios':scenario_results, 'full_block_reference_errors':baseline,
            'detected_resource_errors':detected, 'full_block_detected_resource_errors':baseline_detected})
    aggregate={}
    for stage in STAGES:
        aggregate[stage]=overlap_metrics(sum(m['stages'][stage]['truth_m3'] for m in minerals),
            sum(m['stages'][stage]['predicted_m3'] for m in minerals),sum(m['stages'][stage]['tp_m3'] for m in minerals))
        within=sum(m['truth_within_grid_m3'] for m in minerals)
        aggregate[stage]['recall_within_grid']=min(aggregate[stage]['tp_m3'],within)/within if within else None
    true_types={m['mineral_id'] for m in minerals if m['stages']['all']['truth_m3']>0}
    predicted_types={m['mineral_id'] for m in minerals if m['stages']['all']['predicted_m3']>0}
    projected_remaining=max(0.,truth_projected-known_overlap)
    result = {'schema_version':'1.1','data_kind':'recognition_quality_evaluation','map_seed':truth.get('seed'),
            'campaign':reconstructed.get('campaign',{}),
            'dimensions':{'truth':td,'reconstructed':rd},
            'methodology':{'spatial_metrics':'exact_intersection_of_interval_prisms_and_reconstructed_voxels',
                'truth_domain':'full_truth_map_including_depths_outside_reconstruction',
                'micro_aggregation':'mineral_specific_volumes_summed_can_overlap_across_minerals',
                'truth_mass':'interval_volume_times_actual_rock_density_same_mineral_grade_summed',
                'prospective':'area_overlap_only_remaining_truth_projection_excluding_known_columns',
                'undefined_ratios':'null', 'resource_volume':'base_filled_volume_when_available_else_full_blocks', 'spatial_volume':'full_geometric_blocks'},
            'mineral_type_detection':{'truth_count':len(true_types),'predicted_count':len(predicted_types),
                'matching_count':len(true_types&predicted_types),
                'missed_types':sorted(true_types-predicted_types),'false_positive_types':sorted(predicted_types-true_types)},
            'coverage':{'truth_within_grid_m3':sum(m['truth_within_grid_m3'] for m in minerals),
                        'truth_outside_grid_m3':sum(m['truth_outside_grid_m3'] for m in minerals)},
            'stages':aggregate,'minerals':minerals,
            'prospective_areas':{'count':len(reconstructed.get('prospective_areas',[])),
                'truth_projection_m2':truth_projected,'truth_projection_already_in_known_columns_m2':known_overlap,
                'metrics':overlap_metrics(projected_remaining,len(prospective)*dx*dy,prospect_overlap,unit='m2')}}
    if observations is not None:
        from .miss_diagnostics import diagnose_deposits
        result['deposit_diagnostics'] = diagnose_deposits(truth, reconstructed, mineral_catalog, observations)
    return result


def _distribution(values):
    defined=[v for v in values if v is not None]
    return {'count':len(defined),'mean':mean(defined) if defined else None,
            'std':stdev(defined) if len(defined)>1 else None,'min':min(defined) if defined else None,
            'max':max(defined) if defined else None}


def summarize_runs(runs):
    if not runs:raise ValueError('Не переданы результаты экспериментов')
    stages={}
    for stage in STAGES:
        rows=[r['stages'][stage] for r in runs]
        pooled=overlap_metrics(sum(r['truth_m3'] for r in rows),sum(r['predicted_m3'] for r in rows),sum(r['tp_m3'] for r in rows))
        stages[stage]={'pooled':pooled,'across_maps':{k:_distribution([r[k] for r in rows]) for k in METRICS}}
    errors={key:_distribution([m['resource_errors'][key]['absolute_relative_error_pct'] for r in runs for m in r['minerals']]) for key in RESOURCE_KEYS}
    baseline_errors={key:_distribution([m.get('full_block_reference_errors',{}).get(key,{}).get('absolute_relative_error_pct') for r in runs for m in r['minerals']]) for key in RESOURCE_KEYS}
    detected_errors={key:_distribution([m.get('detected_resource_errors',{}).get(key,{}).get('absolute_relative_error_pct') for r in runs for m in r['minerals']]) for key in RESOURCE_KEYS}
    baseline_detected_errors={key:_distribution([m.get('full_block_detected_resource_errors',{}).get(key,{}).get('absolute_relative_error_pct') for r in runs for m in r['minerals']]) for key in RESOURCE_KEYS}
    range_coverage={}
    for key in RESOURCE_KEYS:
        values=[m.get('resource_scenarios',{}).get(key,{}).get('truth_in_range') for r in runs for m in r['minerals']]
        defined=[v for v in values if v is not None]
        range_coverage[key]={'count':len(defined),'in_range_count':sum(defined),'fraction':sum(defined)/len(defined) if defined else None}
    return {'run_count':len(runs),'stages':stages,'absolute_relative_resource_error_pct':errors,
            'full_block_absolute_relative_resource_error_pct':baseline_errors,'resource_scenario_coverage':range_coverage,
            'detected_resource_error_pct':detected_errors,'full_block_detected_resource_error_pct':baseline_detected_errors,
            'prospective_projection_across_maps':{k:_distribution([r['prospective_areas']['metrics'][k] for r in runs]) for k in METRICS}}
