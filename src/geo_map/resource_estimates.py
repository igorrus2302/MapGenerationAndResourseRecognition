"""Indicative in-place resources, with a historical full-block comparison.

A sampled intersection does not establish complete block occupancy. The partial
model reports explicit heuristic scenarios rather than proven reserves.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any


def _positive_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(value) and value > 0


class CoreDensities:
    """Index accepted density measurements by borehole and measured interval."""

    def __init__(self, measurements: list[dict[str, Any]]) -> None:
        self.by_hole = defaultdict(list)
        for row in measurements:
            density = row.get('density_g_cm3')
            start, end = row.get('from_m'), row.get('to_m')
            if (row.get('qc_flag') != 'fail' and _positive_number(density)
                    and isinstance(start, (int, float)) and isinstance(end, (int, float))
                    and math.isfinite(start) and math.isfinite(end) and end > start):
                self.by_hole[row['hole_id']].append(row)

    def intersections(self, hole_id: str, start: float, end: float):
        for row in self.by_hole[hole_id]:
            lo,hi=max(start,row['from_m']),min(end,row['to_m'])
            if hi>lo:yield lo,hi,row

    def overlap(self, hole_id: str, start: float, end: float) -> tuple[float, float]:
        """Return density times overlap length, and the measured overlap length."""
        weighted_density = measured_length = 0.0
        for row in self.by_hole[hole_id]:
            overlap = max(0.0, min(end, row['to_m']) - max(start, row['from_m']))
            weighted_density += overlap * row['density_g_cm3']
            measured_length += overlap
        return weighted_density, measured_length


def reference_densities(rocks: list[dict[str, Any]]) -> dict[str, float]:
    """Use the midpoint of catalogued density ranges as a fallback, in t/m³."""
    densities = {}
    for rock in rocks:
        value = rock.get('density_g_cm3')
        if _positive_number(value):
            densities[rock['id']] = float(value)
        elif isinstance(value, (list, tuple)) and len(value) == 2 and all(map(_positive_number, value)):
            densities[rock['id']] = sum(value) / 2
    return densities


def grade_mass_fraction(grade: float, unit: str) -> float | None:
    """Convert the assay unit into tonnes of reported component per tonne of rock."""
    unit = unit.strip().lower()
    if unit.startswith('%'):
        fraction = grade / 100
    elif unit == 'g/t' or unit.startswith('g/t ') or unit == 'ppm' or unit.startswith('ppm '):
        fraction = grade / 1_000_000
    elif unit == 'ct/t' or unit.startswith('ct/t '):
        fraction = grade * 0.2 / 1_000_000  # 1 metric carat = 0.2 gram.
    else:
        return None
    return fraction if math.isfinite(fraction) and 0 <= fraction <= 1 else None


def estimate_zone_resources(
    *,
    cells: list[int],
    observed_count: int,
    cell_volume_m3: float,
    grades_by_cell: dict[int, float],
    density_evidence_by_cell: dict[int, tuple[float, float]],
    reference_density_by_cell: dict[int, float],
    grade_unit: str,
    forecast_count: int = 0,
) -> dict[str, Any]:
    """Calculate volume, representative density, ore mass and component mass."""
    volume = len(cells) * cell_volume_m3
    observed_volume = observed_count * cell_volume_m3

    # The same representative bulk density is used for every mineralized block.
    # Prefer accepted core measurements overlapping the positive sample intervals.
    weighted_density = measured_length = 0.0
    for index in cells:
        numerator, length = density_evidence_by_cell.get(index, (0.0, 0.0))
        weighted_density += numerator
        measured_length += length
    if measured_length > 0:
        density = weighted_density / measured_length
        density_source = 'measured_core'
    else:
        reference = [reference_density_by_cell[index] for index in cells if index in reference_density_by_cell]
        density = sum(reference) / len(reference) if reference else None
        density_source = 'rock_catalog' if reference else 'unavailable'

    # Equal block volumes and a representative constant density make the
    # arithmetic mean of estimated block grades the mass-weighted model mean.
    average_grade = sum(grades_by_cell[index] for index in cells) / len(cells)
    ore_mass = volume * density if density is not None else None
    fraction = grade_mass_fraction(average_grade, grade_unit)
    component_mass = ore_mass * fraction if ore_mass is not None and fraction is not None else None
    return {
        'volume_m3': volume,
        'observed_cells_volume_m3': observed_volume,
        'interpolated_cells_volume_m3': volume - observed_volume - forecast_count*cell_volume_m3,
        'forecast_cells_volume_m3': forecast_count*cell_volume_m3,
        'density_t_m3': density,
        'density_source': density_source,
        'density_measured_length_m': measured_length,
        'ore_mass_t': ore_mass,
        'average_grade': average_grade,
        'grade_unit': grade_unit,
        'component_mass_t': component_mass,
        'volume_method': 'full_reconstructed_cells',
    }


def summarize_resources(estimates: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate disjoint zones of one mineral without treating unknown masses as zero."""
    if estimates and all("scenarios" in r for r in estimates):
        return summarize_partial_resources(estimates)
    def total_if_known(field: str) -> float | None:
        values = [entry[field] for entry in estimates]
        return sum(values) if all(value is not None for value in values) else None

    volume = sum(entry['volume_m3'] for entry in estimates)
    ore_mass = total_if_known('ore_mass_t')
    component_mass = total_if_known('component_mass_t')
    average_grade = (
        sum(entry['average_grade'] * entry['ore_mass_t'] for entry in estimates) / ore_mass
        if ore_mass is not None and ore_mass > 0 else None
    )
    return {
        'volume_m3': volume,
        'observed_cells_volume_m3': sum(entry['observed_cells_volume_m3'] for entry in estimates),
        'interpolated_cells_volume_m3': sum(entry['interpolated_cells_volume_m3'] for entry in estimates),
        'forecast_cells_volume_m3': sum(entry.get('forecast_cells_volume_m3', 0.) for entry in estimates),
        'density_t_m3': ore_mass / volume if ore_mass is not None and volume > 0 else None,
        'ore_mass_t': ore_mass,
        'average_grade': average_grade,
        'grade_unit': estimates[0]['grade_unit'],
        'component_mass_t': component_mass,
        'zones_without_density': sum(entry['density_t_m3'] is None for entry in estimates),
        'volume_method': 'full_reconstructed_cells',
    }


# Partial-block assessment is separate from the historical full-cell calculation
# above; the latter remains available as an explicit comparison baseline.
SCENARIOS = ('lower','base','upper')
SUPPORT_NAMES = {2:'observed',1:'interpolated',3:'forecast'}


def load_resource_settings(settings=None):
    import json
    from pathlib import Path
    if settings is None:
        settings=json.loads((Path(__file__).resolve().parents[2]/'config/resource_assessment.json').read_text(encoding='utf-8'))
    if not isinstance(settings,dict):raise ValueError('Настройки оценки ресурсов должны быть объектом')
    def finite(value):return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)
    groups=settings.get('fill_factors',{})
    if set(groups)!=set(SUPPORT_NAMES.values()):raise ValueError('fill_factors: нужны три типа поддержки')
    for values in groups.values():
        if not isinstance(values,(list,tuple)) or len(values)!=3 or not all(finite(v) and 0<=v<=1 for v in values) or list(values)!=sorted(values):
            raise ValueError('Коэффициенты заполнения должны возрастать и лежать в [0,1]')
    for key,names in [('grade_relative_uncertainty',set(SUPPORT_NAMES.values())),('upper_unobserved_fraction',set(SUPPORT_NAMES.values())),('density_relative_uncertainty',{'measured_core','interpolated_core'})]:
        values=settings.get(key,{})
        if set(values)!=names or any(not finite(v) or not 0<=v<=1 for v in values.values()):raise ValueError(f'Некорректные настройки {key}')
    factor=settings.get('forecast_minimum_distance_factor')
    if not finite(factor) or not 0<=factor<=1:raise ValueError('forecast_minimum_distance_factor должен лежать в [0,1]')
    return settings


def reference_density_ranges(rocks):
    """Public catalogued density ranges in t/m³, not simulated truth densities."""
    result={}
    for rock in rocks:
        value=rock.get('density_g_cm3')
        if _positive_number(value):result[rock['id']]=(float(value),float(value),float(value))
        elif isinstance(value,(list,tuple)) and len(value)==2 and all(map(_positive_number,value)):
            low,high=sorted(value);result[rock['id']]=(low,(low+high)/2,high)
    return result


def estimate_local_density(samples, source, settings):
    """Samples: (density, stated sigma, positive weight). Include local variability."""
    usable=[(value,max(0.,sigma),weight) for value,sigma,weight in samples if _positive_number(value) and _positive_number(weight)]
    if not usable:return None
    total=sum(w for _,_,w in usable)
    center=sum(v*w for v,_,w in usable)/total
    spread=math.sqrt(sum(w*((v-center)**2+e**2) for v,e,w in usable)/total)
    spread=max(spread,center*settings['density_relative_uncertainty'][source])
    return {'values':dict(zip(SCENARIOS,(max(center*.1,center-spread),center,center+spread))), 'source':source}


def reference_density_estimate(values):
    return {'values':dict(zip(SCENARIOS,values)),'source':'rock_catalog'} if values is not None else None


def grade_scenarios(grade, spread, support, unit, settings):
    """Scenario variation around the existing estimated block grade, not a confidence interval."""
    uncertainty=max(0.,spread,grade*settings['grade_relative_uncertainty'][SUPPORT_NAMES[support]])
    upper=grade+uncertainty
    if grade_mass_fraction(grade,unit) is not None:
        normalized=unit.strip().lower()
        limit=100. if normalized.startswith('%') else 1_000_000. if normalized.startswith(('g/t','ppm')) else 5_000_000. if normalized.startswith('ct/t') else math.inf
        upper=min(limit,upper)
    return dict(zip(SCENARIOS,(max(0.,grade-uncertainty),grade,max(grade,upper))))


def _scenario_totals(blocks, name):
    volume=sum(b['scenarios'][name]['volume_m3'] for b in blocks)
    by_support={label:sum(b['scenarios'][name]['volume_m3'] for b in blocks if b['support']==status) for status,label in SUPPORT_NAMES.items()}
    known_volume=sum(b['scenarios'][name]['volume_m3'] for b in blocks if b['scenarios'][name]['ore_mass_t'] is not None)
    def total(key):
        values=[b['scenarios'][name][key] for b in blocks];return sum(values) if all(v is not None for v in values) else None
    mass=total('ore_mass_t');component=total('component_mass_t')
    # Grade is mass-weighted when density coverage is complete; otherwise unknown.
    average=sum(b['scenarios'][name]['ore_mass_t']*b['grade'][name] for b in blocks)/mass if mass is not None and mass>0 else None
    return {'volume_m3':volume,'ore_mass_t':mass,'component_mass_t':component,
            'average_grade':average,'density_t_m3':mass/volume if mass is not None and volume>0 else None,
            'volume_by_support_m3':by_support,'density_covered_volume_m3':known_volume}


def estimate_partial_zone_resources(*, cells, cell_volume_m3, status_by_cell, grades_by_cell,
                                    grade_spread_by_cell, fill_evidence_by_cell, density_by_cell, underground_fraction_by_cell,
                                    grade_unit, full_block_reference, settings):
    """Integrate filled volume, density and local grade per block, for three scenarios.

    Fill evidence is a bounded geometric heuristic; the results are not statistical
    confidence intervals or proven/extractable reserves.
    """
    blocks=[]
    for index in sorted(cells):
        status=status_by_cell[index];label=SUPPORT_NAMES[status]
        signal=max(0.,min(1.,fill_evidence_by_cell[index]))
        underground=max(0.,min(1.,underground_fraction_by_cell.get(index,1.)))
        low,base,high=settings['fill_factors'][label]
        # Sampling lines constrain but do not determine the lateral cross-section.
        # The high scenario allows some unobserved portion to be mineralized; the
        # reconstructed ground fraction remains a geometric cap in every scenario.
        upper=signal*high+(1-signal)*settings['upper_unobserved_fraction'][label]*high
        fill=dict(zip(SCENARIOS,(underground*signal*low,underground*signal*base,underground*min(1.,upper))))
        grades=grade_scenarios(grades_by_cell[index],grade_spread_by_cell.get(index,0.),status,grade_unit,settings)
        density=density_by_cell.get(index);scenarios={}
        for name in SCENARIOS:
            volume=cell_volume_m3*fill[name]
            ore=0. if volume==0 else volume*density['values'][name] if density is not None else None
            fraction=grade_mass_fraction(grades[name],grade_unit)
            component=0. if volume==0 else ore*fraction if ore is not None and fraction is not None else None
            scenarios[name]={'volume_m3':volume,'ore_mass_t':ore,'component_mass_t':component}
        blocks.append({'cell_index':index,'support':status,'fill_evidence':signal,'underground_fraction':underground,'fill_fraction':fill,
                       'grade':grades,'density_t_m3':density['values'] if density is not None else None,
                       'density_source':density['source'] if density is not None else 'unavailable','scenarios':scenarios})
    totals={name:_scenario_totals(blocks,name) for name in SCENARIOS};base=totals['base'];block_volume=len(cells)*cell_volume_m3
    sources=defaultdict(int)
    for b in blocks:sources[b['density_source']]+=1
    source=next(iter(sources)) if len(sources)==1 else 'mixed_local'
    return {**base,'block_volume_m3':block_volume,'fill_fraction':base['volume_m3']/block_volume if block_volume else 0.,
            'observed_cells_volume_m3':base['volume_by_support_m3']['observed'],
            'interpolated_cells_volume_m3':base['volume_by_support_m3']['interpolated'],
            'forecast_cells_volume_m3':base['volume_by_support_m3']['forecast'],
            'density_source':source,'density_source_counts':dict(sources),
            'density_coverage_fraction':base['density_covered_volume_m3']/base['volume_m3'] if base['volume_m3'] else 0.,
            'density_measured_length_m':full_block_reference['density_measured_length_m'],
            'grade_unit':grade_unit,'volume_method':'partial_block_scenarios',
            'scenarios':totals,'full_block_reference':full_block_reference,'block_estimates':blocks}


def summarize_partial_resources(estimates):
    """Combine the same scenario across disjoint zones of ONE mineral."""
    def summarize(name):
        rows=[r['scenarios'][name] for r in estimates]
        volume=sum(r['volume_m3'] for r in rows)
        def known(key):
            values=[r[key] for r in rows];return sum(values) if all(v is not None for v in values) else None
        mass=known('ore_mass_t');component=known('component_mass_t')
        average=sum(r['average_grade']*r['ore_mass_t'] for r in rows if r['ore_mass_t']>0)/mass if mass is not None and mass>0 else None
        return {'volume_m3':volume,'ore_mass_t':mass,'component_mass_t':component,
                'average_grade':average,'density_t_m3':mass/volume if mass is not None and volume>0 else None,
                'volume_by_support_m3':{label:sum(r['volume_by_support_m3'][label] for r in rows) for label in SUPPORT_NAMES.values()},
                'density_covered_volume_m3':sum(r['density_covered_volume_m3'] for r in rows)}
    scenarios={name:summarize(name) for name in SCENARIOS};base=scenarios['base'];block_volume=sum(r['block_volume_m3'] for r in estimates)
    sources=defaultdict(int)
    for r in estimates:
        for key,count in r['density_source_counts'].items():sources[key]+=count
    return {**base,'block_volume_m3':block_volume,'fill_fraction':base['volume_m3']/block_volume if block_volume else 0.,
            'observed_cells_volume_m3':base['volume_by_support_m3']['observed'],
            'interpolated_cells_volume_m3':base['volume_by_support_m3']['interpolated'],
            'forecast_cells_volume_m3':base['volume_by_support_m3']['forecast'],
            'density_source':next(iter(sources)) if len(sources)==1 else 'mixed_local','density_source_counts':dict(sources),
            'density_coverage_fraction':base['density_covered_volume_m3']/base['volume_m3'] if base['volume_m3'] else 0.,
            'grade_unit':estimates[0]['grade_unit'],'zones_without_density':sum(r['density_t_m3'] is None for r in estimates),
            'volume_method':'partial_block_scenarios','scenarios':scenarios,
            'full_block_reference':summarize_resources([r['full_block_reference'] for r in estimates])}
