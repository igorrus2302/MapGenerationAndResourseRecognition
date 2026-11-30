"""Evaluate a saved synthetic expedition, or run a reproducible independent series."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from time import monotonic

PROJECT_ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(PROJECT_ROOT/'src'))

from geo_map.evaluation.evaluation import evaluate_map
from geo_map.evaluation.evaluation_report import write_reports


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def evaluate_saved(run_dir, catalog):
    truth_path=run_dir/'map.json';model_path=run_dir/'reconstructed_map.json'
    truth=read_json(truth_path);model=read_json(model_path)
    manifest_path=run_dir/'internal/expedition_run.json';manifest=read_json(manifest_path) if manifest_path.is_file() else {}
    if 'map_seed' in manifest and manifest['map_seed']!=truth.get('seed'):
        raise ValueError('Seed карты не совпадает с сохранённым паспортом экспедиции')
    recognition_path=run_dir/'recognition.json'
    if recognition_path.is_file() and read_json(recognition_path).get('reconstructed_map')!=model:
        raise ValueError('recognition.json и reconstructed_map.json относятся к разным версиям результата')
    observations_path=run_dir/'observations/observations.json'
    observations=read_json(observations_path) if observations_path.is_file() else None
    result=evaluate_map(truth,model,catalog,observations=observations)
    result['observation_seed']=manifest.get('observation_seed')
    result['source']={'kind':'saved_expedition','run_directory':str(run_dir.resolve()),
        'map_sha256':digest(truth_path),'reconstructed_map_sha256':digest(model_path),
        'manifest_seed_checked':'map_seed' in manifest,'recognition_result_checked':recognition_path.is_file(),
        'assessment_settings':model.get('parameters',{}).get('evidence_assessment'),
        'resource_settings':model.get('parameters',{}).get('resource_assessment')}
    return result


def run_series(args,catalog):
    from geo_map import generate_map,generate_observations,load_config,load_observation_config
    from geo_map.recognition.evidence_assessment import load_settings
    from geo_map.recognition.recognition import recognize_deposits
    from geo_map.recognition.resource_estimates import load_resource_settings
    config=load_config(args.config,args.rocks,args.minerals)
    rocks=read_json(args.rocks);observations_config=load_observation_config(args.observations_config)
    assessment=load_settings(read_json(args.assessment_config))
    resource_settings=load_resource_settings(read_json(args.resource_config))
    paths={k:getattr(args,k) for k in ('config','rocks','minerals','observations_config','assessment_config','resource_config')}
    fingerprints={k:digest(p) for k,p in paths.items()}
    results=[];failures=[]
    for i in range(args.runs):
        start=monotonic();map_seed=args.map_seed+i;observation_seed=args.observation_seed+i
        stage='generation'
        try:
            truth=generate_map(config,seed=map_seed)
            stage='observations'
            observations=generate_observations(truth,observations_config,seed=observation_seed,mineral_catalog=catalog)
            # Recognition receives only the observation package and public catalogues.
            stage='recognition'
            recognized=recognize_deposits(observations,catalog,rock_catalog=rocks,assessment_settings=assessment,resource_settings=resource_settings)
            stage='evaluation'
            result=evaluate_map(truth,recognized['reconstructed_map'],catalog,observations=observations)
        except ValueError as error:
            failures.append({'map_seed':map_seed,'observation_seed':observation_seed,'stage':stage,
                             'error':str(error),'config_sha256':fingerprints})
            print(f'Эксперимент {i+1}/{args.runs}: seed {map_seed}; ошибка {stage}: {error}',flush=True)
            continue
        result['observation_seed']=observation_seed
        result['source']={'kind':'generated_experiment','config_sha256':fingerprints,'assessment_settings':assessment,'resource_settings':resource_settings}
        result['elapsed_s']=round(monotonic()-start,3)
        results.append(result)
        row=result['stages']['all'];print(f"Эксперимент {i+1}/{args.runs}: seed {map_seed}; F1 = {row['f1'] if row['f1'] is not None else 'н/д'}; {result['elapsed_s']} с",flush=True)
    return results,failures


def main():
    parser=argparse.ArgumentParser(description='Независимая оценка качества распознавания синтетической карты')
    parser.add_argument('--run-dir',type=Path,default=PROJECT_ROOT/'output/map',help='Каталог ранее выполненной экспедиции')
    parser.add_argument('--runs',type=int,help='Сгенерировать серию из N карт вместо оценки сохранённой карты')
    parser.add_argument('--map-seed',type=int,default=101,help='Первый seed карты в серии')
    parser.add_argument('--observation-seed',type=int,default=1001,help='Первый seed наблюдений в серии')
    parser.add_argument('--config',type=Path,default=PROJECT_ROOT/'config/generation.json')
    parser.add_argument('--rocks',type=Path,default=PROJECT_ROOT/'config/rocks.json')
    parser.add_argument('--minerals',type=Path,default=PROJECT_ROOT/'config/minerals.json')
    parser.add_argument('--observations-config',type=Path,default=PROJECT_ROOT/'config/observations.json')
    parser.add_argument('--assessment-config',type=Path,default=PROJECT_ROOT/'config/recognition_assessment.json')
    parser.add_argument('--resource-config',type=Path,default=PROJECT_ROOT/'config/resource_assessment.json')
    parser.add_argument('--output',type=Path,help='Выходной каталог отчёта (по умолчанию output/evaluation/current или series)')
    args=parser.parse_args()
    if args.runs is not None and not 1<=args.runs<=100:parser.error('--runs должен лежать в диапазоне 1–100')
    output=args.output or PROJECT_ROOT/'output/evaluation'/('series' if args.runs is not None else 'current')
    try:
        catalog=read_json(args.minerals)
        runs,failures=run_series(args,catalog) if args.runs is not None else ([evaluate_saved(args.run_dir,catalog)],[])
        summary=write_reports(runs,output,failures=failures)
    except (OSError,ValueError,KeyError,TypeError) as error:
        parser.exit(1,f'Ошибка оценки: {error}\n')
    if failures:print(f'Не завершены: {len(failures)} из {len(runs)+len(failures)}; причины в отчёте')
    if not runs:parser.exit(1,f'Нет завершённых экспериментов. Причины: {output.resolve()/"quality_report.md"}\n')
    row=summary['stages']['all']['pooled']
    for key in ('precision','recall','f1','iou'):
        value=row[key];print(f'{key}: '+('н/д' if value is None else f'{100*value:.2f}%'))
    print(f'Отчёт: {output.resolve()/"quality_report.md"}')


if __name__=='__main__':main()
