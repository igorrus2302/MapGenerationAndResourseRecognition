"""Retrospective classification is spatial, QC-aware and separate from inference."""
import unittest
from copy import deepcopy

from test_evaluation import CATALOG, truth_for, model_for, zone
from geo_map.evaluation.evaluation import evaluate_map


class MissDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.truth=truth_for(2,{0:[{'from_depth_m':2,'to_depth_m':8}],
                                1:[{'deposit_id':'D2','from_depth_m':2,'to_depth_m':8}]})
        self.model=model_for(self.truth)
        self.observations={'tables':{'borehole_collars':[{'hole_id':'H','x_m':5,'y_m':5,'collar_elevation_m':0,
                         'dip_deg':-90,'azimuth_deg':0}], 'borehole_assays':[]}}
        self.assay={'hole_id':'H','sample_id':'S','analyte':'Cu','unit':'% Cu','from_m':2,'to_m':8,
                    'qc_flag':'pass','result_qualifier':'eq','result_value':1.}

    def evaluate(self):
        return {r['deposit_id']:r for r in evaluate_map(self.truth,self.model,CATALOG,observations=self.observations)['deposit_diagnostics']}

    def test_reason_distinguishes_absent_rejected_below_threshold_and_positive(self):
        self.assertEqual(self.evaluate()['D1']['reason'],'no_intersecting_samples')
        self.observations['tables']['borehole_assays']=[{**self.assay,'qc_flag':'fail'}]
        self.assertEqual(self.evaluate()['D1']['reason'],'no_quantified_samples')
        self.observations['tables']['borehole_assays']=[{**self.assay,'result_value':0.}]
        self.assertEqual(self.evaluate()['D1']['reason'],'below_direct_threshold')
        self.observations['tables']['borehole_assays']=[self.assay]
        result=self.evaluate()
        self.assertEqual(result['D1']['reason'],'positive_without_overlap')
        self.assertEqual(result['D2']['reason'],'no_intersecting_samples')

    def test_exact_overlap_distinguishes_two_deposits_of_same_type(self):
        self.model['mineral_zones']=[zone([[0,2]],volume=1000)]
        result=self.evaluate()
        self.assertEqual(result['D1']['reason'],'matched')
        self.assertAlmostEqual(result['D1']['recall'],1.)
        self.assertEqual(result['D2']['recall'],0.)

    def test_inclined_sample_uses_measured_path(self):
        self.observations['tables']['borehole_collars'][0].update(x_m=5,dip_deg=-45,azimuth_deg=90)
        self.observations['tables']['borehole_assays']=[{**self.assay,'from_m':8,'to_m':10}]
        result=self.evaluate()
        self.assertEqual(result['D1']['reason'],'no_intersecting_samples')
        self.assertEqual(result['D2']['reason'],'positive_without_overlap')

    def test_trench_sampling_uses_depth_interval_and_stale_data_not_interpreted(self):
        self.observations['tables']['trenches']=[{'trench_id':'T','start_x_m':1,'end_x_m':9,'start_y_m':5,'end_y_m':5,'surveyed_length_m':8}]
        self.observations['tables']['trench_samples']=[{'trench_id':'T','sample_id':'TS','analyte':'Cu','unit':'% Cu',
            'from_m':0,'to_m':8,'sampling_depth_from_m':3,'sampling_depth_to_m':4,'result_value':1.,'qc_flag':'pass'}]
        self.assertEqual(self.evaluate()['D1']['reason'],'positive_without_overlap')
        self.observations['recognition_stale']=True
        self.assertEqual(self.evaluate()['D1']['reason'],'observations_unavailable')
        self.assertIsNone(self.evaluate()['D1']['positive_sample_count'])

    def test_diagnostics_do_not_mutate_inputs_and_hypotheses_do_not_change_recall(self):
        self.model['prospect_fusion']={'supported_mineral_ids':['copper'],'subsurface_hypotheses':[{'mineral_id':'copper','cell_index':0}]}
        before=deepcopy((self.truth,self.model,self.observations))
        result=self.evaluate()
        self.assertEqual(result['D1']['recall'],0.)
        self.assertTrue(result['D1']['matching_subsurface_hypothesis'])
        self.assertEqual(before,(self.truth,self.model,self.observations))

    def test_diagnostics_in_report_and_csv(self):
        import tempfile
        from pathlib import Path
        from geo_map.evaluation.evaluation_report import write_reports
        from geo_map.web.evaluation_view import render_current_report
        report=evaluate_map(self.truth,self.model,CATALOG,observations=self.observations)
        self.assertIn('Причины пропуска залежей',render_current_report(report))
        with tempfile.TemporaryDirectory() as tmp:
            write_reports([report],tmp)
            out=Path(tmp)
            self.assertIn('no_intersecting_samples',(out/'deposit_diagnostics.csv').read_text())
            self.assertIn('Диагностика залежей',(out/'quality_report.md').read_text())


if __name__=='__main__':unittest.main()
