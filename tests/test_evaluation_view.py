"""Quality reports are snapshots below the existing map, not recognizer input."""
import base64
import json
import re
import tempfile
import unittest
from pathlib import Path

from test_observations import ROOT, small_map, campaign_config
from geo_map.evaluation import evaluate_map
from geo_map.evaluation_view import render_quality_reports
from geo_map.observations import generate_observations
from geo_map.recognition import recognize_deposits
from geo_map.viewer import build_viewer


class EvaluationViewTests(unittest.TestCase):
    def setUp(self):
        self.truth=small_map()
        self.catalog=json.loads((ROOT/'config/minerals.json').read_text())
        self.observations=generate_observations(self.truth,campaign_config(),seed=1)
        self.recognition=recognize_deposits(self.observations,self.catalog)

    def test_current_report_calculated_from_current_map_not_saved_series(self):
        current=evaluate_map(self.truth,self.recognition['reconstructed_map'],self.catalog)
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);series=tmp/'series.json';run={**current,'map_seed':12345,'observation_seed':99}
            series.write_text(json.dumps({'runs':[run],'failures':[{'map_seed':999,'observation_seed':100,'stage':'observations','error':'<b>invalid</b>'}]}))
            html=render_quality_reports(self.truth,self.recognition,mineral_catalog=self.catalog,series_report_path=series)
            current_html,series_html=html.split('id="seriesQualityReport"')
            self.assertIn('Seed карты: 987654321',current_html)
            self.assertNotIn('Seed карты: 12345',current_html)
            self.assertIn('12345',series_html)
            self.assertIn('Завершено: 1 из 2',series_html)
            self.assertIn('&lt;b&gt;invalid&lt;/b&gt;',series_html)
            self.assertNotIn('<b>invalid</b>',series_html)
            expected=f'{current["stages"]["all"]["f1"]*100:.2f}'.replace('.',',')+'%'
            self.assertIn(f'data-quality-metric="f1">{expected}',current_html)
            downloads=re.findall(r'href="data:text/markdown;charset=utf-8;base64,([A-Za-z0-9+/=]+)"',html)
            self.assertEqual(len(downloads),2)
            self.assertIn('987654321',base64.b64decode(downloads[0]).decode())
            self.assertIn('Незавершённые эксперименты',base64.b64decode(downloads[1]).decode())

    def test_missing_or_broken_series_does_not_hide_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'missing.json'
            html=render_quality_reports(self.truth,self.recognition,mineral_catalog=self.catalog,series_report_path=path)
            self.assertIn('Сохранённого отчёта пока нет',html);self.assertIn('data-quality-metric="precision"',html)
            path.write_text('not json')
            html=render_quality_reports(self.truth,self.recognition,mineral_catalog=self.catalog,series_report_path=path)
            self.assertIn('Не удалось прочитать сохранённый отчёт',html);self.assertIn('data-quality-metric="precision"',html)

    def test_report_is_below_map_and_not_present_before_recognition(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'view.html';series=Path(tmp)/'missing.json'
            build_viewer(self.truth,p,observations=self.observations,recognition=self.recognition,
                         mineral_catalog=self.catalog,series_report_path=series)
            html=p.read_text()
            self.assertLess(html.index('id="reconstructionSvg"'),html.index('id="recognitionQualityReports"'))
            self.assertLess(html.index('id="recognitionQualityReports"'),html.index('id="mineralsPanel"'))
            self.assertNotIn('__QUALITY_REPORTS_HTML__',html)
            build_viewer(self.truth,p,observations=self.observations,series_report_path=series)
            self.assertNotIn('id="recognitionQualityReports"',p.read_text())


if __name__=='__main__':unittest.main()
