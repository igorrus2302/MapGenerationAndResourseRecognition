"""Render independent quality reports below the reconstructed map.

The current report is computed only after recognition. A saved experiment series
is a separate snapshot, never substituted for the current map's evaluation.
"""
from __future__ import annotations

import base64
import json
from html import escape
from pathlib import Path

from .evaluation import METRICS, STAGES, STAGE_LABELS, evaluate_map, summarize_runs
from .evaluation_report import render_report

PROJECT_ROOT=Path(__file__).resolve().parents[2]
DEFAULT_SERIES_REPORT=PROJECT_ROOT/'output/evaluation/series/evaluation.json'
DEFAULT_MINERALS=PROJECT_ROOT/'config/minerals.json'


def _text(value):
    return escape(str(value),quote=True)


def _number(value, digits=2):
    if value is None:return 'н/д'
    return f'{value:,.{digits}f}'.replace(',','\u00a0').replace('.',',')


def _percent(value):
    return 'н/д' if value is None else _number(100*value)+'%'


def _error(value):
    return 'н/д' if value is None else ('+' if value>0 else '')+_number(value)+'%'


def _table(headers, rows):
    head=''.join(f'<th scope="col">{_text(h)}</th>' for h in headers)
    body=''.join('<tr>'+''.join(f'<td>{_text(v)}</td>' for v in row)+'</tr>' for row in rows)
    if not body:body=f'<tr><td colspan="{len(headers)}">Нет данных</td></tr>'
    return f'<div class="table-scroll"><table class="observation-table evaluation-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _details(title, body, *, opened=False):
    return f'<details class="evaluation-details"{" open" if opened else ""}><summary>{_text(title)}</summary>{body}</details>'


def _cards(metrics):
    return '<div class="metric-grid evaluation-metrics">'+''.join(
        f'<div class="metric-card"><strong data-quality-metric="{key}">{_percent(metrics.get(key))}</strong><span>{_text(label)}</span></div>'
        for key,label in [('precision','Precision'),('recall','Recall'),('f1','F1-score'),('iou','IoU')])+'</div>'


def _stage_table(stages, *, pooled=False):
    rows=[]
    for stage in STAGES:
        m=stages[stage]['pooled'] if pooled else stages[stage]
        rows.append([STAGE_LABELS[stage],*[_number(m[k],0) for k in ('tp_m3','fp_m3','fn_m3')],*[_percent(m[k]) for k in METRICS]])
    return _table(['Состав результата','TP, м³','FP, м³','FN, м³','Precision','Recall','F1','IoU'],rows)


def _mineral_tables(run):
    minerals=run['minerals']
    volumes=_table(['Ископаемое','Precision','Recall','F1','IoU','Истинный объём, м³','Модельный объём, м³','Ошибка объёма'],[
        [m['name'],*[_percent(m['stages']['all'][k]) for k in METRICS],
         _number(m['resource_errors']['volume_m3']['truth'],0),_number(m['resource_errors']['volume_m3']['predicted'],0),
         _error(m['resource_errors']['volume_m3']['relative_error_pct'])] for m in minerals])
    masses=_table(['Ископаемое','Истинная масса породы, т','Модельная масса породы, т','Ошибка массы породы','Истинная масса компонента, т','Модельная масса компонента, т','Ошибка массы компонента'],[
        [m['name'],_number(m['resource_errors']['ore_mass_t']['truth']),_number(m['resource_errors']['ore_mass_t']['predicted']),
         _error(m['resource_errors']['ore_mass_t']['relative_error_pct']),_number(m['resource_errors']['component_mass_t']['truth']),
         _number(m['resource_errors']['component_mass_t']['predicted']),_error(m['resource_errors']['component_mass_t']['relative_error_pct'])] for m in minerals])
    result='<h4>Объём и пространственное совпадение</h4>'+volumes+'<h4>Масса породы и полезного компонента</h4>'+masses
    labels={'volume_m3':'Объём, м³','ore_mass_t':'Масса породы, т','component_mass_t':'Масса компонента, т'}
    scenarios=[];comparisons=[]
    for mineral in minerals:
        if not mineral.get('resource_scenarios') or mineral['stages']['all']['predicted_m3']==0:continue
        for key,values in mineral['resource_scenarios'].items():
            scenarios.append([mineral['name'],labels[key],*[_number(values[k]) for k in ('truth','lower','base','upper')],
                              'н/д' if values['truth_in_range'] is None else 'да' if values['truth_in_range'] else 'нет'])
            original=mineral['full_block_detected_resource_errors'][key];new=mineral['detected_resource_errors'][key]
            comparisons.append([mineral['name'],labels[key],_number(new['truth']),_number(original['predicted']),_number(new['predicted']),
                                _error(original['relative_error_pct']),_error(new['relative_error_pct'])])
    if scenarios:
        result+='<h4>Сценарии ресурсов (истина по всей карте)</h4>'+_table(['Ископаемое','Показатель','Истина','Нижняя','Базовая','Верхняя','Истина в диапазоне'],scenarios)
        result+='<h4>Ошибка ресурсов внутри выделенных блоков</h4><p class="muted">Сравнение при одной геометрии найденных зон, без пропущенных за её пределами объёмов.</p>'+_table(['Ископаемое','Показатель','Истина в блоках','Полные блоки','Базовая оценка','Ошибка полных блоков','Ошибка базовой'],comparisons)
    return result


def _prospect_table(runs, *, include_seed=False):
    headers=(['Seed карты'] if include_seed else [])+['Участков','Истинная оставшаяся площадь, м²','Выделено, м²','Пересечение, м²','Precision','Recall','IoU']
    rows=[]
    for run in runs:
        p=run['prospective_areas'];m=p['metrics']
        rows.append(([run['map_seed']] if include_seed else [])+[p['count'],*[_number(m[k],0) for k in ('truth_m2','predicted_m2','tp_m2')],
                     *[_percent(m[k]) for k in ('precision','recall','iou')]])
    return _table(headers,rows)


def _download(runs, summary, failures, filename):
    report=render_report(runs,summary,failures)
    payload=base64.b64encode(report.encode('utf-8')).decode('ascii')
    return f'<a class="evaluation-download" download="{_text(filename)}" href="data:text/markdown;charset=utf-8;base64,{payload}">Скачать отчёт · Markdown</a>'


def render_current_report(run):
    summary=summarize_runs([run]);types=run['mineral_type_detection'];m=run['stages']['all']
    return (f'<div class="evaluation-heading"><div><h2>Оценка текущей карты</h2><p class="muted">Seed карты: {_text(run["map_seed"])}</p></div>'
            +_download([run],summary,[],'quality_report_current.md')+'</div>'
            +'<p class="muted">Сравнение истинной и восстановленной моделей по объёму пространственного пересечения. Precision — доля корректно выделенного объёма, Recall — доля найденного истинного объёма, F1 — их гармоническое среднее, IoU — пересечение к объединению.</p>'
            +_cards(m)+_stage_table(run['stages'])
            +f'<p class="evaluation-note">Совпадение типов: {types["matching_count"]} из {types["truth_count"]}. '
             f'Истинный объём вне вертикального диапазона модели: {_number(run["coverage"]["truth_outside_grid_m3"],0)} м³. '
             f'Recall внутри диапазона: {_percent(m["recall_within_grid"])}.</p>'
            +_details('Оценка объёма и массы по ископаемым',_mineral_tables(run),opened=True)
            +_details('Оценка перспективных участков',
                      '<p class="muted">Только совпадение горизонтальных проекций вне уже выделенных рудных зон.</p>'+_prospect_table([run]),opened=True))


def render_series_report(payload):
    runs=payload['runs'];failures=payload.get('failures',[])
    if not isinstance(runs,list) or not isinstance(failures,list):raise ValueError('Некорректная структура серии')
    summary=summarize_runs(runs) if runs else {'run_count':0,'stages':{}}
    total=len(runs)+len(failures)
    out=(f'<div class="evaluation-heading"><div><h2>Серия экспериментов</h2>'
         f'<p class="muted">Завершено: {len(runs)} из {total} · не завершено: {len(failures)}</p></div>'
         +_download(runs,summary,failures,'quality_report_series.md')+'</div>'
         +'<p class="muted">Последняя сохранённая независимая серия. Не относится к текущей карте и не пересчитывается при её генерации.</p>')
    failure_section=''
    if failures:
        failure_section=_details(f'Незавершённые эксперименты ({len(failures)})',
             '<p class="muted">Метрики рассчитываются только по завершённым запускам.</p>'+
             _table(['Seed карты','Seed наблюдений','Этап','Причина'],[[r['map_seed'],r['observation_seed'],r['stage'],r['error']] for r in failures]),opened=not runs)
    if not runs:return out+failure_section+'<p class="muted">Нет завершённых экспериментов для расчёта метрик.</p>'
    out+=_cards(summary['stages']['all']['pooled'])+_stage_table(summary['stages'],pooled=True)+failure_section
    out+=_details('Результаты по отдельным картам',_table(['Seed карты','Seed наблюдений','Precision','Recall','F1','IoU','Истинных / совпавших типов'],[
        [r['map_seed'],r.get('observation_seed','н/д'),*[_percent(r['stages']['all'][k]) for k in METRICS],
         f'{r["mineral_type_detection"]["truth_count"]} / {r["mineral_type_detection"]["matching_count"]}'] for r in runs]),opened=True)
    out+=_details('Средние показатели и разброс между картами',_table(['Состав результата','Показатель','Среднее','Стандартное отклонение, п.п.','Определено запусков'],[
        [STAGE_LABELS[stage],key,_percent(stats['mean']),_number(None if stats['std'] is None else 100*stats['std']),stats['count']]
        for stage in STAGES for key,stats in summary['stages'][stage]['across_maps'].items()]))
    labels={'volume_m3':'Объём','ore_mass_t':'Масса породы','component_mass_t':'Масса компонента'}
    out+=_details('Ошибки оценки объёма и массы',_table(['Показатель','Средняя абсолютная относительная ошибка, %','Стандартное отклонение, п.п.','Число оценок'],[
        [labels[key],_number(stats['mean']),_number(stats['std']),stats['count']] for key,stats in summary['absolute_relative_resource_error_pct'].items()]))
    if summary.get('full_block_detected_resource_error_pct',{}).get('volume_m3',{}).get('count',0):
        out+=_details('Сравнение ошибок внутри выделенных блоков',_table(['Показатель','Полные блоки, %','Базовая оценка, %','Число оценок (полные / базовая)'],[
            [labels[key],_number(summary['full_block_detected_resource_error_pct'][key]['mean']),_number(summary['detected_resource_error_pct'][key]['mean']),
             f"{summary['full_block_detected_resource_error_pct'][key]['count']} / {summary['detected_resource_error_pct'][key]['count']}"] for key in labels]))
    out+=_details('Перспективные участки по картам',_prospect_table(runs,include_seed=True))
    out+=_details('Подробные результаты по ископаемым', ''.join(_details(f'Seed карты {r["map_seed"]}',_mineral_tables(r)) for r in runs))
    return out


def render_quality_reports(truth, recognition, *, mineral_catalog=None, observation_seed=None, series_report_path=None):
    """Snapshot reports for the offline viewer, only when a reconstruction exists."""
    model=(recognition or {}).get('reconstructed_map')
    if not model:return ''
    try:
        catalog=mineral_catalog if mineral_catalog is not None else json.loads(DEFAULT_MINERALS.read_text(encoding='utf-8'))
        current=evaluate_map(truth,model,catalog)
        current['observation_seed']=observation_seed
        current_html=render_current_report(current)
    except (ValueError, KeyError, TypeError, OSError) as error:
        current_html='<h2>Оценка текущей карты</h2><p class="muted">Не удалось рассчитать оценку: '+_text(error)+'</p>'
    path=Path(series_report_path) if series_report_path is not None else DEFAULT_SERIES_REPORT
    if path.is_file():
        try:series_html=render_series_report(json.loads(path.read_text(encoding='utf-8')))
        except (ValueError, KeyError, TypeError, OSError) as error:
            series_html='<h2>Серия экспериментов</h2><p class="muted">Не удалось прочитать сохранённый отчёт: '+_text(error)+'</p>'
    else:
        series_html='<h2>Серия экспериментов</h2><p class="muted">Сохранённого отчёта пока нет. Запустите evaluate.py --runs N.</p>'
    return ('<section id="recognitionQualityReports" class="evaluation-reports" aria-label="Оценка качества распознавания">'
            '<div id="currentQualityReport" class="panel-card evaluation-panel">'+current_html+'</div>'
            '<div id="seriesQualityReport" class="panel-card evaluation-panel">'+series_html+'</div></section>')
