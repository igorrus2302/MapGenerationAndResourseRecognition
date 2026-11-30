"""Render quality metrics for the current map, only after its recognition."""
from __future__ import annotations

import base64
import json
from html import escape
from pathlib import Path

from .evaluation import METRICS, STAGES, STAGE_LABELS, evaluate_map, summarize_runs
from .evaluation_report import render_report

PROJECT_ROOT=Path(__file__).resolve().parents[2]
DEFAULT_MINERALS=PROJECT_ROOT/'config/minerals.json'


def _text(value):
    return escape(str(value),quote=True)


def _number(value, digits=2):
    if value is None:return 'н/д'
    return f'{value:,.{digits}f}'.replace(',','\u00a0').replace('.',',')


def _percent(value):
    return 'н/д' if value is None else _number(100*value)+'%'


def _table(headers, rows):
    head=''.join(f'<th scope="col">{_text(h)}</th>' for h in headers)
    body=''.join('<tr>'+''.join(f'<td>{_text(v)}</td>' for v in row)+'</tr>' for row in rows)
    if not body:body=f'<tr><td colspan="{len(headers)}">Нет данных</td></tr>'
    return f'<div class="table-scroll"><table class="observation-table evaluation-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _cards(metrics):
    return '<div class="metric-grid evaluation-metrics">'+''.join(
        f'<div class="metric-card"><strong data-quality-metric="{key}">{_percent(metrics.get(key))}</strong><span>{_text(label)}</span></div>'
        for key,label in [('precision','Precision'),('recall','Recall'),('f1','F1-score'),('iou','IoU')])+'</div>'


def _stage_table(stages):
    rows=[]
    for stage in STAGES:
        m=stages[stage]
        rows.append([STAGE_LABELS[stage],*[_number(m[k],0) for k in ('tp_m3','fp_m3','fn_m3')],*[_percent(m[k]) for k in METRICS]])
    return _table(['Состав результата','TP, м³','FP, м³','FN, м³','Precision','Recall','F1','IoU'],rows)


def _download(runs, summary, failures, filename):
    report=render_report(runs,summary,failures)
    payload=base64.b64encode(report.encode('utf-8')).decode('ascii')
    return f'<a class="evaluation-download" download="{_text(filename)}" href="data:text/markdown;charset=utf-8;base64,{payload}">Скачать отчёт · Markdown</a>'


def render_current_report(run):
    summary=summarize_runs([run]);m=run['stages']['all']
    from .miss_diagnostics import REASON_LABELS, hypothesis_label
    missed=[d for d in run.get('deposit_diagnostics',[]) if d['reason']!='matched']
    diagnostics=('<h3>Причины пропуска залежей</h3>'+_table(
        ['Залежь','Ископаемое','Причина','Комплексный профиль','Совпадающая гипотеза'],
        [[d['deposit_id'],d['name'],REASON_LABELS[d['reason']],'Есть' if d['profile_available'] else 'Нет',hypothesis_label(d)] for d in missed])) if missed else ''
    return ('<div class="evaluation-heading"><div><h2>Оценка текущей карты</h2></div>'
            +_download([run],summary,[],'quality_report_current.md')+'</div>'
            +'<p class="muted">Сравнение истинной и восстановленной моделей по объёму пространственного пересечения. Precision — доля корректно выделенного объёма, Recall — доля найденного истинного объёма, F1 — их гармоническое среднее, IoU — пересечение к объединению.</p>'
            +_cards(m)+_stage_table(run['stages'])+diagnostics)


def render_quality_reports(truth, recognition, *, mineral_catalog=None, observation_seed=None, observations=None):
    """Evaluate only the current reconstruction for the offline viewer."""
    model=(recognition or {}).get('reconstructed_map')
    if not model:return ''
    try:
        catalog=mineral_catalog if mineral_catalog is not None else json.loads(DEFAULT_MINERALS.read_text(encoding='utf-8'))
        current=evaluate_map(truth,model,catalog,observations=observations)
        current['observation_seed']=observation_seed
        current_html=render_current_report(current)
    except (ValueError, KeyError, TypeError, OSError) as error:
        current_html='<h2>Оценка текущей карты</h2><p class="muted">Не удалось рассчитать оценку: '+_text(error)+'</p>'
    return ('<section id="recognitionQualityReports" class="evaluation-reports" aria-label="Оценка качества распознавания">'
            '<div id="currentQualityReport" class="panel-card evaluation-panel">'+current_html+'</div></section>')
