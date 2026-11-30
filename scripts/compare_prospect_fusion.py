"""Paired experiment. Recognition receives the identical public observations in both modes."""
from __future__ import annotations
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from time import monotonic

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from geo_map import generate_map,generate_observations,load_config,load_observation_config
from geo_map.recognition.evidence_assessment import load_settings
from geo_map.evaluation.evaluation import evaluate_map,overlap_metrics,_overlaps
from geo_map.recognition.recognition import recognize_deposits


def projection_metrics(truth, model, selected, *, typed=False):
    """Measure exact horizontal overlap, excluding columns with recognized ore."""
    dims=model['dimensions'];nx,ny=dims['width_cells'],dims['height_cells'];plane=nx*ny
    dx,dy=dims['cell_size_x_m'],dims['cell_size_y_m'];step=truth['dimensions']['cell_size_m']
    permitted=set(model.get('prospect_fusion',{}).get('supported_mineral_ids',[]))
    known={i%plane for z in model['mineral_zones'] for i,_ in z['cells']}
    deposits={r['id']:r['mineral_id'] for r in truth['deposits']}
    overlap=truth_area=0.
    for cell in truth['cells']:
        ids={deposits[r['deposit_id']] for r in cell['mineralization']}
        if typed:ids&=permitted
        if not ids:continue
        x,y=cell['x_index']*step,cell['y_index']*step
        for ix,w in _overlaps(x,x+step,dx,nx):
            for iy,h in _overlaps(y,y+step,dy,ny):
                i=iy*nx+ix
                if i in known:continue
                truth_area+=w*h
                if i in selected and (not typed or selected[i] in ids):overlap+=w*h
    return overlap_metrics(truth_area,len(selected)*dx*dy,overlap,unit='m2')


def pooled(rows):
    return overlap_metrics(sum(r['truth_m2'] for r in rows),sum(r['predicted_m2'] for r in rows),
                           sum(r['tp_m2'] for r in rows),unit='m2')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runs',type=int,default=20)
    p.add_argument('--map-seed',type=int,default=301)
    p.add_argument('--observation-seed',type=int,default=1301)
    p.add_argument('--output',type=Path,default=ROOT/'output/evaluation/fusion_comparison')
    args=p.parse_args()
    if not 1<=args.runs<=100:p.error('--runs: 1–100')
    config=ROOT/'config'
    read=lambda name:json.loads((config/name).read_text())
    generation=load_config(config/'generation.json',config/'rocks.json',config/'minerals.json')
    observation_config=load_observation_config(config/'observations.json')
    catalog,rocks=read('minerals.json'),read('rocks.json')
    settings=load_settings();old=deepcopy(settings);old['prospect_fusion']['mode']='legacy'
    new=deepcopy(settings);new['prospect_fusion']['mode']='fusion'
    runs=[]
    for i in range(args.runs):
        seed=args.map_seed+i;obs_seed=args.observation_seed+i
        started=monotonic()
        truth=generate_map(generation,seed=seed)
        obs=generate_observations(truth,observation_config,seed=obs_seed,mineral_catalog=catalog)
        before=recognize_deposits(obs,catalog,rock_catalog=rocks,assessment_settings=old)['reconstructed_map']
        after=recognize_deposits(obs,catalog,rock_catalog=rocks,assessment_settings=new)['reconstructed_map']
        if before['mineral_zones']!=after['mineral_zones'] or before['mineral_deposit_estimates']!=after['mineral_deposit_estimates']:
            raise AssertionError('Перспективные гипотезы изменили подтверждённые результаты')
        legacy=evaluate_map(truth,before,catalog)['prospective_areas']['metrics']
        fusion=evaluate_map(truth,after,catalog)['prospective_areas']['metrics']
        selected={i:a['hypothesis']['mineral_id'] for a in after['prospective_areas'] for i in a['surface_cells']}
        scores={i:s for a in after['prospective_areas'] for i,s in a['cell_scores']}
        budget=len({i for a in before['prospective_areas'] for i in a['surface_cells']})
        limited={i:selected[i] for i in sorted(selected,key=lambda j:(-scores[j],j))[:budget]}
        typed=projection_metrics(truth,after,selected,typed=True)
        same_budget=projection_metrics(truth,after,limited)
        runs.append({'seed':seed,'observation_seed':obs_seed,'legacy':legacy,
                     'fusion':fusion,'fusion_same_or_smaller_area':same_budget,'typed_fusion':typed,
                     'subsurface_hypothesis_count':after['summary']['subsurface_hypothesis_count'],
                     'elapsed_s':round(monotonic()-started,3)})
        print(f'{i+1}/{args.runs}, seed={seed}: legacy F1={legacy["f1"]:.4f}, fusion F1={fusion["f1"]:.4f}',flush=True)
    methods=('legacy','fusion','fusion_same_or_smaller_area','typed_fusion')
    totals={m:pooled([r[m] for r in runs]) for m in methods}
    output=args.output;output.mkdir(parents=True,exist_ok=True)
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in config.glob('*.json')}
    (output/'comparison.json').write_text(json.dumps({'runs':runs,'pooled':totals,
        'config_sha256':hashes,'settings':new,'confirmed_results_identical':True},ensure_ascii=False,indent=2))
    lines=['# Сравнение перспективности','',
           f'Карты {args.map_seed}–{args.map_seed+args.runs-1}, наблюдения {args.observation_seed}–{args.observation_seed+args.runs-1}.',
           'Оба метода получают одинаковые наблюдения, истина используется только при оценке. Рудные зоны и ресурсные оценки совпали во всех запусках.',
           'Показатели объединены по площади; первые три строки используют общий критерий совпадения проекции, независимо от типа.',
           '', '| Метод | Precision | Recall | F1 | IoU | Выделенная площадь, м² |','| --- | ---: | ---: | ---: | ---: | ---: |']
    labels={'legacy':'Прежний','fusion':'Комплексный','fusion_same_or_smaller_area':'Комплексный (не больше площади прежнего на каждой карте)','typed_fusion':'Комплексный (совпадение также по типу)'}
    for m,v in totals.items():
        metrics=['н/д' if v[k] is None else f'{100*v[k]:.2f}%' for k in ('precision','recall','f1','iou')]
        lines.append('| '+labels[m]+' | '+' | '.join(metrics)+f" | {v['predicted_m2']:.0f} |")
    lines.extend(['','В последней строке истинная площадь ограничена поддерживаемыми типами; она не сопоставима напрямую с полнотой первых строк.',
                  'Это оценка на синтетических картах, а не подтверждение геологической достоверности. Индекс перспективности не является вероятностью.',
                  ''])
    (output/'quality_report.md').write_text('\n'.join(lines),encoding='utf-8')
    print('\n'.join(lines),flush=True)


if __name__=='__main__':main()
