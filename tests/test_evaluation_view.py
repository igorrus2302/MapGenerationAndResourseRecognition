"""Quality reports are snapshots below the existing map, not recognizer input."""
import base64
import json
import re
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from test_observations import ROOT, small_map, campaign_config
from geo_map.evaluation.evaluation import evaluate_map
from geo_map.web.evaluation_view import render_quality_reports
from geo_map.observations.observations import generate_observations
from geo_map.recognition.recognition import recognize_deposits
from geo_map.web.viewer import build_viewer


class EvaluationViewTests(unittest.TestCase):
    def setUp(self):
        self.truth=small_map()
        self.catalog=json.loads((ROOT/'config/minerals.json').read_text())
        self.observations=generate_observations(self.truth,campaign_config(),seed=1)
        self.recognition=recognize_deposits(self.observations,self.catalog)

    def test_only_current_map_report_is_rendered(self):
        current=evaluate_map(self.truth,self.recognition['reconstructed_map'],self.catalog)
        # With the catalog supplied, rendering must not read any saved reports.
        with patch('pathlib.Path.read_text',side_effect=AssertionError('Unexpected report read')):
            html=render_quality_reports(self.truth,self.recognition,mineral_catalog=self.catalog,observation_seed=1)
        self.assertIn('<h2>Оценка текущей карты</h2></div>',html)
        self.assertNotIn('Seed карты:',html)
        self.assertNotIn('Совпадение типов:',html)
        self.assertNotIn('Recall внутри диапазона:',html)
        self.assertNotIn('seriesQualityReport',html)
        self.assertNotIn('Серия экспериментов',html)
        self.assertNotIn('<details',html)
        self.assertNotIn('Оценка объёма и массы по ископаемым',html)
        self.assertNotIn('Оценка перспективных участков',html)
        for key in ('precision','recall','f1','iou'):
            value=current['stages']['all'][key]
            expected='н/д' if value is None else f'{value*100:.2f}'.replace('.',',')+'%'
            self.assertIn(f'data-quality-metric="{key}">{expected}',html)
        downloads=re.findall(r'href="data:text/markdown;charset=utf-8;base64,([A-Za-z0-9+/=]+)"',html)
        self.assertEqual(len(downloads),1)
        report=base64.b64decode(downloads[0]).decode()
        self.assertIn('987654321',report)
        self.assertNotIn('Средние показатели и разброс между картами',report)

    def test_report_is_below_map_and_not_present_before_recognition(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'view.html'
            build_viewer(self.truth,p,observations=self.observations,recognition=self.recognition,
                         mineral_catalog=self.catalog)
            html=p.read_text()
            self.assertLess(html.index('id="reconstructionSvg"'),html.index('id="recognitionQualityReports"'))
            self.assertLess(html.index('id="recognitionQualityReports"'),html.index('id="mineralsPanel"'))
            self.assertNotIn('__QUALITY_REPORTS_HTML__',html)
            build_viewer(self.truth,p,observations=self.observations)
            self.assertNotIn('id="recognitionQualityReports"',p.read_text())


if __name__=='__main__':unittest.main()
