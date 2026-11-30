"""Compact human-readable and machine-readable quality reports."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .evaluation import METRICS, RESOURCE_KEYS, STAGES, STAGE_LABELS, summarize_runs


def _fmt(value, digits=2):
    return 'н/д' if value is None else f'{value:,.{digits}f}'.replace(',',' ').replace('.',',')


def _pct(value):
    return 'н/д' if value is None else _fmt(value*100)+'%'


def _error(value):
    return 'н/д' if value is None else ('+' if value>0 else '')+_fmt(value)+'%'


def _table(headers, rows):
    return ['| '+' | '.join(headers)+' |','| '+' | '.join(['---']*len(headers))+' |',
            *['| '+' | '.join(str(x).replace('|',r'\|') for x in row)+' |' for row in rows],'']


def render_report(runs, summary, failures=()):
    lines=['# Оценка качества распознавания','',
           f'Завершено независимых запусков: **{len(runs)} из {len(runs)+len(failures)}**.','']
    if failures:
        lines+=['## Незавершённые эксперименты','',
                 'Метрики ниже относятся только к завершённым запускам. Ошибки генерации или обработки не удаляются из журнала и не заменяются нулевыми метриками.','']
        lines+=_table(['Seed карты','Seed наблюдений','Этап','Причина'],[[r['map_seed'],r['observation_seed'],r['stage'],r['error']] for r in failures])
    if not runs:return '\n'.join(lines+['Нет завершённых запусков для расчёта качества.',''])
    lines+=[
           'Распознавание выполняется только по наблюдениям и справочникам. Истинная карта передаётся независимому оценщику после завершения распознавания. Сравниваются фактические объёмы пересечения минерализованных интервалов с восстановленными блоками в общей системе координат. Метрики учитывают весь объём истинной карты, в том числе глубины, которые не охвачены восстановленной сеткой. Суммарные метрики учитывают каждый минерал отдельно; при наложении разных минералов их объёмы могут суммироваться.', '',
           '## 1. Пространственное совпадение', '','Precision — доля правильно выделенного объёма; recall — доля найденного истинного объёма; F1 — гармоническое среднее; IoU — доля пересечения в объединении областей.', '']
    rows=[]
    for stage in STAGES:
        m=summary['stages'][stage]['pooled']
        rows.append([STAGE_LABELS[stage],_fmt(m['tp_m3'],0),_fmt(m['fp_m3'],0),_fmt(m['fn_m3'],0),*[_pct(m[k]) for k in METRICS]])
    lines+=_table(['Состав результата','TP, м³','FP, м³','FN, м³','Precision','Recall','F1','IoU'],rows)
    if len(runs)>1:
        lines+=['### Результаты по картам (все рудные ячейки)','']
        lines+=_table(['Seed карты','Seed наблюдений','Precision','Recall','F1','IoU','Истинных / найденных типов'],[
            [r['map_seed'],r.get('observation_seed','н/д'),*[_pct(r['stages']['all'][k]) for k in METRICS],
             f"{r['mineral_type_detection']['truth_count']} / {r['mineral_type_detection']['matching_count']}"] for r in runs])
        lines+=['### Средние показатели и разброс между картами','',
                 'Среднее и выборочное стандартное отклонение рассчитываются только по определённым значениям. Это характеристика разброса данной серии, не доверительный интервал.', '']
        lines+=_table(['Состав результата','Показатель','Среднее','Стандартное отклонение','Запусков с определённой метрикой'],[
            [STAGE_LABELS[stage],key,_pct(stats['mean']),_pct(stats['std']),stats['count']]
            for stage in STAGES for key,stats in summary['stages'][stage]['across_maps'].items()])
    lines+=['## 2. Ошибки оценки объёма и массы','',
             'Истинный объём — объединение минерализованных интервалов одного вида. Истинная масса вычисляется по фактической плотности пород, масса компонента — по содержанию в интервалах. Расчётные значения берутся из модели распознавания. При наличии сценариев ресурсные ошибки относятся к базовому заполненному объёму, а пространственные метрики выше — к полным геометрическим блокам. Отрицательная ошибка означает недооценку, положительная — переоценку. При нулевом истинном значении относительная ошибка не определена. Если данных о массе нет, значение не заменяется нулём.', '']
    if len(runs)>1:
        names={'volume_m3':'Объём','ore_mass_t':'Масса породы','component_mass_t':'Масса компонента'}
        lines+=_table(['Показатель','Средняя абсолютная относительная ошибка, %','Стандартное отклонение, п.п.','Число оценок'],[
            [names[k],_fmt(v['mean']),_fmt(v['std']),v['count']] for k,v in summary['absolute_relative_resource_error_pct'].items()])
    if summary.get('full_block_detected_resource_error_pct',{}).get('volume_m3',{}).get('count',0):
        lines+=['**Сравнение при одинаковой геометрии найденных блоков.** Средние абсолютные относительные ошибки по истинному объёму и массе внутри выделенных блоков; нулевые знаменатели исключены.','']
        names={'volume_m3':'Объём','ore_mass_t':'Масса породы','component_mass_t':'Масса компонента'}
        lines+=_table(['Показатель','Полные блоки, %','Базовая оценка, %','Число оценок (полные / базовая)'],[
            [names[key],_fmt(summary['full_block_detected_resource_error_pct'][key]['mean']),_fmt(summary['detected_resource_error_pct'][key]['mean']),
             f"{summary['full_block_detected_resource_error_pct'][key]['count']} / {summary['detected_resource_error_pct'][key]['count']}"] for key in RESOURCE_KEYS])
    for run in runs:
        lines+=[f"### Seed карты {run['map_seed']}",'']
        lines+=_table(['Ископаемое','Precision','Recall','F1','IoU','Истинный объём, м³','Модельный объём, м³','Ошибка объёма'],[
            [m['name'],*[_pct(m['stages']['all'][k]) for k in METRICS],_fmt(m['resource_errors']['volume_m3']['truth'],0),
             _fmt(m['resource_errors']['volume_m3']['predicted'],0),_error(m['resource_errors']['volume_m3']['relative_error_pct'])] for m in run['minerals']])
        lines+=_table(['Ископаемое','Истинная масса породы, т','Модельная масса породы, т','Ошибка массы породы','Истинная масса компонента, т','Модельная масса компонента, т','Ошибка массы компонента'],[
            [m['name'],_fmt(m['resource_errors']['ore_mass_t']['truth']),_fmt(m['resource_errors']['ore_mass_t']['predicted']),_error(m['resource_errors']['ore_mass_t']['relative_error_pct']),
             _fmt(m['resource_errors']['component_mass_t']['truth']),_fmt(m['resource_errors']['component_mass_t']['predicted']),_error(m['resource_errors']['component_mass_t']['relative_error_pct'])] for m in run['minerals']])
        scenario_rows=[];comparison_rows=[]
        labels={'volume_m3':'Объём, м³','ore_mass_t':'Масса породы, т','component_mass_t':'Масса компонента, т'}
        for mineral in run['minerals']:
            if not mineral.get('resource_scenarios') or mineral['stages']['all']['predicted_m3']==0:continue
            for key,values in mineral['resource_scenarios'].items():
                scenario_rows.append([mineral['name'],labels[key],*[_fmt(values[k]) for k in ('truth','lower','base','upper')],
                                      'н/д' if values['truth_in_range'] is None else 'да' if values['truth_in_range'] else 'нет'])
                original=mineral['full_block_detected_resource_errors'][key];new=mineral['detected_resource_errors'][key]
                comparison_rows.append([mineral['name'],labels[key],_fmt(new['truth']),_fmt(original['predicted']),_fmt(new['predicted']),
                                        _error(original['relative_error_pct']),_error(new['relative_error_pct'])])
        if scenario_rows:
            lines+=['**Сценарии для выделенных видов.** Истинное значение относится ко всей карте; попадание в интервал не является статистической вероятностью.','']
            lines+=_table(['Ископаемое','Показатель','Истина','Нижняя','Базовая','Верхняя','Истина в диапазоне'],scenario_rows)
            lines+=['**Проверка оценок внутри выделенных блоков.** Здесь истина ограничена геометрией найденных блоков того же минерала; пропущенные вне этой области залежи не смешиваются с ошибкой заполнения.','']
            lines+=_table(['Ископаемое','Показатель','Истина в блоках','Полные блоки','Базовая оценка','Ошибка полных блоков','Ошибка базовой'],comparison_rows)
        aggregate=run['stages']['all'];outside=run['coverage']['truth_outside_grid_m3'];types=run['mineral_type_detection']
        lines += [f"Совпадение по названиям типов: **{types['matching_count']} из {types['truth_count']}**. Типов, присутствующих только в результате (без учёта пространственного совпадения): {len(types['false_positive_types'])}.", '',
                  f"Объём истинной минерализации вне вертикального диапазона восстановленной карты: {_fmt(outside,0)} м³. Recall внутри этого диапазона: {_pct(aggregate['recall_within_grid'])}.", '']
    lines+=['## 3. Перспективные участки','',
             'Оцениваются только горизонтальные проекции, без установления глубины, вида или запасов. Из истинной проекции исключаются колонки уже выделенных рудных зон — они не являются целью этого этапа.', '']
    lines+=_table(['Seed карты','Участков','Истинная оставшаяся площадь, м²','Выделено, м²','Пересечение, м²','Precision','Recall','IoU'],[
        [r['map_seed'],r['prospective_areas']['count'],*[_fmt(r['prospective_areas']['metrics'][k],0) for k in ('truth_m2','predicted_m2','tp_m2')],
         *[_pct(r['prospective_areas']['metrics'][k]) for k in ('precision','recall','iou')]] for r in runs])
    diagnostics=[(run,d) for run in runs for d in run.get('deposit_diagnostics',[])]
    if diagnostics:
        from .miss_diagnostics import REASON_LABELS, hypothesis_label
        lines+=['## Диагностика залежей','',
                'Отдельные синтетические залежи обычных компонентов. Причина определяется по пространственному совпадению и пересечению зарегистрированных проб; это ретроспективная диагностика, а не доказательство геологической причины. Гипотеза на поверхности не подтверждает глубину или ресурсы.','']
        lines+=_table(['Seed','Залежь','Ископаемое','Recall','Пересекающих / пригодных / положительных проб','Профиль','Совпадающая гипотеза','Причина'],[
            [run['map_seed'],d['deposit_id'],d['name'],_pct(d['recall']),
             ' / '.join(_fmt(d[k],0) for k in ('intersecting_sample_count','quantified_sample_count','positive_sample_count')),
             'есть' if d['profile_available'] else 'нет',hypothesis_label(d),REASON_LABELS[d['reason']]] for run,d in diagnostics])
    lines+=['## 4. Ограничения','',
             '- Отчёт проверяет качество на синтетических данных, а не на реальных геологических объектах.',
             '- Метрики считаются по объёму, а не количеству несовместимых по размеру ячеек. Неподтверждённые участки оцениваются отдельно по площади.',
             '- Значение «н/д» означает неопределённое отношение или недостающие данные; оно не считается нулевой или идеальной оценкой.',
             '- Индексы обоснованности в распознавании остаются эвристическими. Этот отчёт не калибрует их в вероятности.', '']
    return '\n'.join(lines)


def _write_csv(path, headers, rows):
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=headers);writer.writeheader();writer.writerows(rows)


def write_reports(runs, output, *, failures=()):
    """Write only evaluation artifacts; never overwrite source maps or observations."""
    root=Path(output);root.mkdir(parents=True,exist_ok=True)
    summary=summarize_runs(runs) if runs else {'run_count':0,'stages':{}}
    summary.update(planned_run_count=len(runs)+len(failures),failed_run_count=len(failures))
    def write_json(name,value):
        (root/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    write_json('evaluation.json',{'summary':summary,'runs':runs,'failures':list(failures)})
    (root/'quality_report.md').write_text(render_report(runs,summary,failures),encoding='utf-8')
    fields=('truth_m3','predicted_m3','tp_m3','fp_m3','fn_m3',*METRICS,'recall_within_grid')
    _write_csv(root/'metrics_by_run.csv',['map_seed','observation_seed','stage',*fields],[
        {'map_seed':r['map_seed'],'observation_seed':r.get('observation_seed'),'stage':stage,**{k:r['stages'][stage][k] for k in fields}}
        for r in runs for stage in STAGES])
    _write_csv(root/'metrics_by_mineral.csv',['map_seed','observation_seed','mineral_id','name','stage',*fields,'truth_outside_grid_m3'],[
        {'map_seed':r['map_seed'],'observation_seed':r.get('observation_seed'),'mineral_id':m['mineral_id'],'name':m['name'],
         'stage':stage,**{k:m['stages'][stage][k] for k in fields},'truth_outside_grid_m3':m['truth_outside_grid_m3']}
        for r in runs for m in r['minerals'] for stage in STAGES])
    resource_fields=[f'{key}_{name}' for key in RESOURCE_KEYS for name in ('truth','predicted','signed_error','absolute_error','relative_error_pct','absolute_relative_error_pct')]
    _write_csv(root/'resources_by_mineral.csv',['map_seed','observation_seed','mineral_id','name','grade_unit',*resource_fields],[
        {'map_seed':r['map_seed'],'observation_seed':r.get('observation_seed'),'mineral_id':m['mineral_id'],'name':m['name'],'grade_unit':m['grade_unit'],
         **{f'{key}_{name}':value for key,values in m['resource_errors'].items() for name,value in values.items()}}
        for r in runs for m in r['minerals']])
    _write_csv(root/'resource_scenarios_by_mineral.csv',['map_seed','mineral_id','resource','truth','lower','base','upper','truth_in_range'],[
        {'map_seed':r['map_seed'],'mineral_id':m['mineral_id'],'resource':key,**values}
        for r in runs for m in r['minerals'] for key,values in m.get('resource_scenarios',{}).items()])
    _write_csv(root/'resource_comparison.csv',['map_seed','mineral_id','resource','domain','method','truth','predicted','signed_error','absolute_error','relative_error_pct','absolute_relative_error_pct'],[
        {'map_seed':r['map_seed'],'mineral_id':m['mineral_id'],'resource':key,'domain':domain,'method':method,**values}
        for r in runs for m in r['minerals'] for domain,method,field in (
            ('full_map','base','resource_errors'),('full_map','full_blocks','full_block_reference_errors'),
            ('selected_blocks','base','detected_resource_errors'),('selected_blocks','full_blocks','full_block_detected_resource_errors'))
        for key,values in m.get(field,{}).items()])
    _write_csv(root/'failed_runs.csv',['map_seed','observation_seed','stage','error'],[
        {k:r[k] for k in ('map_seed','observation_seed','stage','error')} for r in failures])
    prospect_fields=('truth_m2','predicted_m2','tp_m2','fp_m2','fn_m2',*METRICS)
    _write_csv(root/'prospective_metrics.csv',['map_seed','observation_seed','area_count',*prospect_fields],[
        {'map_seed':r['map_seed'],'observation_seed':r.get('observation_seed'),'area_count':r['prospective_areas']['count'],
         **{k:r['prospective_areas']['metrics'][k] for k in prospect_fields}} for r in runs])
    diagnostic_fields=('deposit_id','mineral_id','name','truth_volume_m3','matched_volume_m3','recall','profile_available',
                       'matching_surface_hypothesis','matching_subsurface_hypothesis','intersecting_sample_count',
                       'quantified_sample_count','positive_sample_count','reason')
    _write_csv(root/'deposit_diagnostics.csv',['map_seed','observation_seed',*diagnostic_fields],[
        {'map_seed':r['map_seed'],'observation_seed':r.get('observation_seed'),**{k:d[k] for k in diagnostic_fields}}
        for r in runs for d in r.get('deposit_diagnostics',[])])
    return summary
