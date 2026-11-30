"""Explainable evidence indices for synthetic geological exploration.

Scores are bounded heuristic indices, not calibrated probabilities. Missing
measurements are not negative evidence; measured intersections are never deleted
by this assessment. Different manifestations of a physical property share a cap.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

TARGET_FAMILIES = ('assay','geology','core','soil','magnetic','radiometry','terrain')
PROSPECT_FAMILIES = ('geochemistry','magnetic','radiometry','geology')
DEFAULT_SETTINGS = Path(__file__).resolve().parents[2]/'config/recognition_assessment.json'


def clamp(value):
    return max(0.,min(1.,value))


def load_settings(settings=None):
    settings = json.loads(DEFAULT_SETTINGS.read_text(encoding='utf-8')) if settings is None else settings
    for key in ('adaptive_interpolation', 'adaptive_forecast', 'boundary_reconstruction'):
        if not isinstance(settings.get(key, False), bool):
            raise ValueError(f'{key} должен быть логическим значением')
    for key, names in [('target_weights',TARGET_FAMILIES),('prospect_weights',PROSPECT_FAMILIES),
                       ('quality_factors',('pass','not_checked','warning')),
                       ('conflict_penalties',('incompatible_lithology','incompatible_core','laboratory_warning','laboratory_fail'))]:
        values=settings.get(key,{})
        if set(values)!=set(names) or any(not isinstance(v,(int,float)) or isinstance(v,bool) or not math.isfinite(v) or v<0 for v in values.values()):
            raise ValueError(f'Некорректные параметры распознавания: {key}')
        if key.endswith('_weights') and (not all(v>0 for v in values.values()) or not math.isclose(sum(values.values()),100)):
            raise ValueError(f'{key}: веса должны быть положительными и в сумме давать 100')
        if key=='quality_factors' and not (0<=values['warning']<=values['not_checked']<=values['pass']<=1 and values['not_checked']>0):
            raise ValueError('Некорректные коэффициенты контроля качества')
        if key=='conflict_penalties' and any(v>100 for v in values.values()):
            raise ValueError('Штрафы должны находиться в диапазоне 0–100')
    for key, lower, upper in [('minimum_forecast_score',0,100),('severe_conflict_fraction',.01,1),
                             ('minimum_forecast_scale',.1,1),('zone_spatial_weight',0,1),
                             ('zone_mixed_cell_penalty',0,100),('prospect_higher_priority_score',0,100)]:
        v=settings.get(key)
        if not isinstance(v,(int,float)) or isinstance(v,bool) or not math.isfinite(v) or not lower<=v<=upper:
            raise ValueError(f'Некорректные параметры распознавания: {key}')
    fusion=settings.get('prospect_fusion')
    if fusion is not None:
        if not isinstance(fusion,dict) or fusion.get('mode') not in ('legacy','fusion'):
            raise ValueError('Некорректный режим перспективности')
        for key,names in [('surface_weights',('geochemistry','geology')),
                          ('magnetic_surface_weights',('geochemistry','geology','magnetic')),
                          ('subsurface_weights',('assay','geology','core')),
                          ('magnetic_subsurface_weights',('assay','geology','core','magnetic'))]:
            weights=fusion.get(key,{})
            if set(weights)!=set(names) or any(not isinstance(v,(int,float)) or isinstance(v,bool) or not math.isfinite(v) or v<=0 for v in weights.values()) or not math.isclose(sum(weights.values()),100):
                raise ValueError(f'Некорректные веса перспективности: {key}')
        for key,lo,hi in [('surface_threshold',0,100),('subsurface_threshold',0,100),
                          ('minimum_signal',0,1),('surface_radius_factor',.25,3),
                          ('maximum_surface_fraction',.001,1),('local_neighbors',4,50)]:
            v=fusion.get(key)
            if not isinstance(v,(int,float)) or isinstance(v,bool) or not math.isfinite(v) or not lo<=v<=hi or (key=='local_neighbors' and not isinstance(v,int)):
                raise ValueError(f'Некорректный параметр перспективности: {key}')
        from .prospect_profiles import resolve_profiles
        resolve_profiles(fusion)
    return settings


def duplicate_quality(rows):
    """One effective control status per primary sample; the worst valid flag wins."""
    result={};severity={None:-1,'pass':0,'warning':1,'fail':2}
    for row in rows:
        flag=row.get('qc_flag')
        if row.get('qc_type')!='duplicate' or flag not in ('pass','warning','fail'):continue
        key=row['parent_sample_id'],row['analyte'],row['unit']
        if severity[flag]>severity[result.get(key)]:result[key]=flag
    return result


def sample_quality(row, duplicate_qc):
    duplicate=duplicate_qc.get((row['sample_id'],row['analyte'],row['unit']))
    original=row.get('qc_flag','not_checked')
    if 'fail' in (duplicate,original): return 'fail'
    if 'warning' in (duplicate,original): return 'warning'
    if 'pass' in (duplicate,original): return 'pass'
    return 'not_checked'


def assay_summary(samples, duplicate_qc):
    counts=defaultdict(int); lengths=defaultdict(float)
    warning_ids=[]; weighted_grade=0.; total=0.
    for row in samples:
        quality=sample_quality(row,duplicate_qc)
        length=row.get('to_m',1)-row.get('from_m',0)
        counts[quality]+=1; lengths[quality]+=length; total+=length
        weighted_grade+=length*row['result_value']
        if quality=='warning': warning_ids.append(row['sample_id'])
    return {'sample_count':len(samples),'quality_counts':dict(counts),
            'quality_weights':{k:round(v/total,6) for k,v in lengths.items()} if total else {},
            'mean_grade':weighted_grade/total if total else None,'warning_sample_ids':warning_ids}


def _quality(assessment,settings):
    factors=settings['quality_factors']; weights=assessment.get('quality_weights',{})
    return sum(factors.get(quality,0.)*fraction for quality,fraction in weights.items())


def _band(score):
    return 'high' if score>=75 else 'moderate' if score>=50 else 'limited'


class EvidenceAssessment:
    def __init__(self, observations, rules_by_id, settings, duplicate_qc, soil_radius, geophysical_radii):
        self.settings=settings; self.rules=rules_by_id
        self.soil_radius=soil_radius; self.geo_radii=geophysical_radii
        tables=observations['tables']
        self.soil=defaultdict(list)
        self.soil_planned={(a['analyte'],a['unit']) for a in observations.get('plan',{}).get('methods',{}).get('surface_geochemistry',{}).get('analytes',[])}
        for row in tables.get('surface_geochemistry',[]):
            if row.get('qc_type','primary')=='primary' and sample_quality(row,duplicate_qc)!='fail':
                self.soil[row['analyte'],row['unit']].append(row)
        self.survey={m:tables.get(m+'_observations',[]) for m in ('magnetic','gamma')}
        # Handle the existing legacy combined input through the same public adapter.
        from .geophysical_observations import geophysical_rows
        self.survey={m:geophysical_rows(tables,m) for m in self.survey}
        self.logs={m:defaultdict(list) for m in ('magnetic','gamma')}
        for m in self.logs:
            for row in tables.get('downhole_'+m,[]):
                self.logs[m][row['hole_id']].append(row)

    def _log_overlap(self, target, method, measurement_ids=None):
        if target['source']!='borehole':
            return 0.
        start,end=target['from_m'],target['to_m']
        field='magnetic_susceptibility_si' if method=='magnetic' else 'gamma_count_rate_cps'
        # Merge measured intervals before coverage, to avoid double-counting repeats.
        spans=sorted((max(start,row['from_m']),min(end,row['to_m'])) for row in self.logs[method].get(target['site_id'],[])
                     if row.get(field) is not None and (measurement_ids is None or row.get('measurement_id') in measurement_ids)
                     and max(start,row['from_m'])<min(end,row['to_m']))
        overlap=0.;cursor=start
        for lo,hi in spans:
            overlap+=max(0.,hi-max(lo,cursor));cursor=max(cursor,hi)
        return clamp(overlap/(end-start))

    def _geophysical_coverage(self, target, method):
        overlap=self._log_overlap(target,method)
        # Surface availability is tested using the existing recognition rule and
        # actual surveyed coordinates. A non-detection is not negative evidence.
        from .recognition_geophysics import METHOD_RULES
        rule=METHOD_RULES.get(target.get('mineral_id'))
        surface=bool(target.get('geophysical_evidence',{}).get('method')==method)
        if not surface and rule and rule[0]==method and self.geo_radii.get(method):
            x,y,depth=target['start_xyz_m' if method=='gamma' else 'center_xyz_m']
            radius=self.geo_radii[method]
            field='magnetic_anomaly_nt' if method=='magnetic' else 'gamma_count_rate_cps'
            for row in self.survey[method]:
                if row.get(field) is None: continue
                distance=math.hypot(x-row['x_m'],y-row['y_m'])
                if distance>radius: continue
                relative=depth
                if target['source']=='borehole' and target['start_xyz_m'][:2]!=target['end_xyz_m'][:2]:
                    elevation=target.get('start_elevation_m'); observed_surface=row.get('surface_elevation_m')
                    if elevation is None or observed_surface is None: continue
                    if method=='magnetic': elevation=(elevation+target['end_elevation_m'])/2
                    relative=observed_surface-elevation
                if 0<=relative<=rule[1]:
                    surface=True;break
        return max(overlap,float(surface))

    def assess(self,target):
        s=self.settings; weights=s['target_weights']; conflicts=[]; parts=[]
        direct=target['kind']=='mineralized_interval'; signals=set(target['supporting_signals'])
        rule=self.rules.get(target.get('mineral_id'),{}); model=rule.get('geological_model',{})
        # Each component contributes once, no count-based boost for duplicate measurements.
        def add(family, applicable, coverage, support, facts=()):
            coverage=clamp(coverage); support=clamp(support)
            if not applicable: coverage=support=0.
            parts.append({'family':family,'applicable':bool(applicable),'coverage':round(coverage,5),
                          'support':round(support,5),'weight':weights[family],
                          'points':round(weights[family]*support,5),'facts':list(facts),
                          'status':'not_applicable' if not applicable else 'missing' if not coverage else 'supporting' if support else 'observed_without_confirmation'})
        def conflict(kind,fraction,scale=1.):
            if fraction>0:
                conflicts.append({'kind':kind,'fraction':round(clamp(fraction),5),
                                  'penalty_points':round(s['conflict_penalties'][kind]*clamp(fraction)*scale,5)})

        assay=target.get('assay_evidence',{}); quality=_quality(assay,s)
        avg=assay.get('mean_grade') or target['peak_result']; ratio=max(1.,avg/target['threshold'])
        strength=.70+.30*min(1.,math.log2(ratio)/2)
        # Repeated contiguous samples improve consistency, not the number of families.
        if 'adjacent_positive_samples' in signals: strength=min(1.,strength+.05)
        add('assay',direct,1. if direct else 0.,quality*strength if direct else 0.,
            ['accepted_assay']+(['adjacent_positive_samples'] if 'adjacent_positive_samples' in signals else []) if direct else [])
        geology=target.get('geology',{})
        logging=geology.get('logged_fraction',0.); compatible=geology.get('compatible_fraction',0.)
        host_support=geology.get('compatible_quality_fraction',compatible)
        structure_flags=signals&{'observed_fault','observed_contact','intrusive_rock','steep_fault'}
        # Related observations (host, contact and orientation) share one family cap.
        structural=geology.get('structural_quality',0.) if structure_flags else 0.
        geoval=max(host_support,structural*.85)
        add('geology',direct and bool(model),max(logging,float(bool(structure_flags))),geoval,
            sorted(signals&{'host_rock','observed_fault','observed_contact','intrusive_rock','steep_fault'}))
        incompatible=max(0.,logging-compatible) if direct and model else 0.
        # A mismatch challenges the deposit-model interpretation, not the assay itself.
        if incompatible:
            conflict('incompatible_lithology',incompatible,.5 if structure_flags else 1.)
        core=geology.get('core_properties',{}); length=target.get('to_m',1)-target.get('from_m',0)
        core_coverage=clamp(core.get('evaluated_length_m',0.)/length)
        core_support=clamp(core.get('quality_compatible_length_m',core.get('compatible_relevant_length_m',0.))/length)
        core_conflict=clamp(core.get('quality_conflicting_length_m',core.get('conflicting_length_m',0.))/length)
        add('core',direct and target['source']=='borehole',core_coverage,core_support,
            ['compatible_core_properties'] if core.get('supports_target') else [])
        conflict('incompatible_core',core_conflict)
        key=target['analyte'],target['unit']; x,y,_=target['center_xyz_m']
        soil_near=any(math.hypot(x-r['x_m'],y-r['y_m'])<=self.soil_radius for r in self.soil[key])
        soil_support=0.
        if not direct: soil_support=quality*strength
        elif 'nearby_soil_anomaly' in signals:
            distance=target['nearby_soil']['distance_xy_m']; soil_support=.65+.35*clamp(1-distance/self.soil_radius)
        add('soil',not direct or key in self.soil_planned or bool(self.soil[key]) or soil_support>0,float(soil_near or not direct),soil_support,
            ['soil_anomaly'] if not direct else ['nearby_soil_anomaly'] if soil_support else [])
        for family,method in [('magnetic','magnetic'),('radiometry','gamma')]:
            definitions=rule.get('geophysical_source',{})
            applicable=direct and bool(definitions.get('magnetic_susceptibility_si' if method=='magnetic' else 'gamma_response_cps',0))
            found=signals&{f'geophysics_{method}',f'downhole_{method}_anomaly'}
            # Both techniques measure the same physical property. Prefer local logging.
            log_ids=set(target.get(f'downhole_{method}_evidence',{}).get('measurement_ids',[]))
            logged_support=self._log_overlap(target,method,log_ids) if log_ids else 0.
            surface_support=.75 if f'geophysics_{method}' in found else 0.
            value=max(logged_support,surface_support)
            add(family, applicable, self._geophysical_coverage(target,method) if applicable else 0.,value,sorted(found))
        terrain=target.get('terrain_context',{})
        shallow=direct and 0<=terrain.get('depth_below_surface_m',target['center_xyz_m'][2])<=35
        terrain_signals=signals&{'terrain_bauxite_depression','terrain_exposed_host'}
        add('terrain',shallow,float(bool(terrain) and shallow),float(bool(terrain_signals)),sorted(terrain_signals))
        lab=target.get('laboratory_alerts',{})
        if lab.get('fail'): conflict('laboratory_fail',1.)
        elif lab.get('warning'): conflict('laboratory_warning',1.)
        max_weight=max(1.,sum(p['weight'] for p in parts if p['applicable']))
        # Missing data reduces coverage/support, but is not added to conflicts.
        covered=sum(p['weight']*p['coverage'] for p in parts if p['applicable'])
        support=sum(p['points'] for p in parts if p['applicable'])
        penalty=sum(c['penalty_points'] for c in conflicts)
        score=round(100*clamp(support/max_weight-penalty/100),2)
        severe=any(c['kind'] in ('incompatible_lithology','incompatible_core') and c['fraction']>=s['severe_conflict_fraction'] for c in conflicts)
        blockers=[]
        if not direct: blockers.append('no_direct_assay')
        else:
            if score<s['minimum_forecast_score']: blockers.append('insufficient_index')
            if severe: blockers.append('strong_conflict')
            if quality<s['quality_factors']['not_checked']*.75: blockers.append('unreliable_samples')
            if not signals&{'host_rock','intrusive_rock','observed_fault','observed_contact'}: blockers.append('no_geological_basis')
        forecast_allowed=not blockers
        return {'kind':'evidence_index' if direct else 'soil_anomaly_index','score':score,'level':_band(score),
                'coverage_score':round(100*clamp(covered/max_weight),2),'applicable_weight':max_weight,'support_points':round(support,5),'assay_quality':round(quality,4),
                'independent_support_families':sum(p['support']>0 for p in parts),
                'components':parts,'conflicts':conflicts,'penalty_points':round(penalty,5),
                'forecast_allowed':forecast_allowed, 'forecast_blockers':blockers,
                'forecast_scale':round(s['minimum_forecast_scale']+(1-s['minimum_forecast_scale'])*score/100,4) if forecast_allowed else 0.,
                'interpretation':'heuristic_index_not_probability'}


def zone_assessment(evidence, observed, interpolated, forecast, mixed, settings):
    """Separate evidence of mineral occurrence from strength of spatial boundaries."""
    total=observed+interpolated+forecast
    assessments=[t['assessment'] for t in evidence]
    weights=[max(1,len(t['sample_ids'])) for t in evidence]
    source_count=len({(t['source'],t['site_id']) for t in evidence})
    occurrence=sum(a['score']*w for a,w in zip(assessments,weights))/sum(weights)
    # Full direct intersections do not prove full voxel volumes; spatial evidence is
    # assessed separately, with stronger support from independently sampled paths.
    measured_fraction=observed/max(1,total); interpolated_fraction=interpolated/max(1,total)
    spatial=100*clamp((measured_fraction+.55*interpolated_fraction)*(.6+.4*min(1.,(source_count-1)/2)))
    spatial=max(0.,spatial-settings['zone_mixed_cell_penalty']*mixed/max(1,total))
    w=settings['zone_spatial_weight']; combined=round((1-w)*occurrence+w*spatial,2)
    return {'kind':'zone_evidence_index','score':combined,'level':_band(combined),
            'occurrence_score':round(occurrence,2),'spatial_score':round(spatial,2),
            'coverage_score':round(sum(a['coverage_score']*w for a,w in zip(assessments,weights))/sum(weights),2),
            'independent_sites':source_count,'positive_intersection_fraction':round(measured_fraction,4),
            'interpolated_fraction':round(interpolated_fraction,4),'forecast_fraction':round(forecast/max(1,total),4),
            'mixed_sample_cells':mixed,'conflict_kinds':sorted({c['kind'] for a in assessments for c in a['conflicts']}),
            'interpretation':'heuristic_index_not_probability'}


def prospect_component(row, step, settings):
    """Per-family contribution capped by physical measurement and local proximity."""
    quality=row.get('quality_factor',settings['quality_factors']['warning'] if row.get('qc_warning') else 1.)
    quality*= {'low':.5,'medium':.85,'high':1.}.get(row.get('confidence'),1.)
    strength=.65 if row['family']=='geology' else .65+.35*min(1.,max(0.,row.get('anomaly_ratio',1.)-1)/2)
    proximity=1.-.35*clamp(row.get('distance_to_cell_center_m',0.)/max(step,1e-9))
    return settings['prospect_weights'][row['family']]*quality*strength*proximity


def prospect_assessment(rows, score, coverage_count):
    return {'kind':'prospect_evidence_index','score':round(score,2),'level':_band(score),
            'independent_support_families':coverage_count,
            'components':rows,'interpretation':'2d_screening_index_not_probability'}


def fusion_assessment(components):
    """Combine bounded evidence with explicit coverage and contradictory measurements."""
    rows = []
    for c in components:
        support = c['support']
        conflict = clamp(c.get('contradiction', 0.)) if support is not None else 0.
        value = clamp(support) if support is not None else 0.
        status = ('missing' if support is None else 'contradicting' if conflict > value
                  else 'supporting' if value > 0 else 'neutral')
        rows.append({**c, 'support': None if support is None else round(value, 5),
                     'contradiction': round(conflict, 5), 'status': status,
                     'points': round(c['weight'] * value, 5),
                     'penalty_points': round(c['weight'] * conflict, 5)})
    weight = max(1., sum(c['weight'] for c in rows))
    score = round(100 * clamp(sum(c['points']-c['penalty_points'] for c in rows)/weight), 2)
    return {'kind': 'fusion_evidence_index', 'score': score, 'level': _band(score),
            'coverage_score': round(100 * sum(c['weight'] for c in rows if c['support'] is not None)/weight, 2),
            'independent_support_families': sum(c['status']=='supporting' for c in rows),
            'components': rows, 'interpretation': 'heuristic_index_not_probability'}
