"""Exact volume-based evaluation, including partial cells and missing data."""
import csv
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from test_observations import ROOT,small_map,campaign_config
from geo_map.evaluation.evaluation import evaluate_map,overlap_metrics,resource_error,summarize_runs
from geo_map.evaluation.evaluation_report import write_reports
from geo_map.observations.observations import generate_observations
from geo_map.recognition.recognition import recognize_deposits

CATALOG=json.loads((ROOT/'config/minerals.json').read_text())


def truth_for(columns, rows_by_column, *, surface=0):
    truth=small_map();truth['dimensions'].update(width_cells=columns,width_m=columns*10,depth_cells=2,depth_m=20)
    truth['deposits']=[{'id':'D1','mineral_id':'copper'},{'id':'D2','mineral_id':'copper'}]
    truth['cells']=[]
    for x in range(columns):
        truth['cells'].append({'x_index':x,'y_index':0,'surface_elevation_m':surface,
            'intervals':[{'from_depth_m':-surface,'to_depth_m':20,'rock_id':'a','properties':{'density_g_cm3':2.}}],
            'mineralization':[{'deposit_id':'D1','mineral':'Cu','grade_unit':'% Cu','average_grade':1.,**row} for row in rows_by_column.get(x,[])]})
    return truth


def model_for(truth, *, nx=None,nz=2,top=0,dz=10,zones=(),prospects=()):
    dims=truth['dimensions'];nx=nx or dims['width_cells'];dx=dims['width_m']/nx
    return {'data_kind':'reconstructed_geological_map','grid_order':'z_y_x','vertical_reference':'common_observed_elevation_datum',
            'dimensions':{'width_m':dims['width_m'],'height_m':10,'width_cells':nx,'height_cells':1,'depth_cells':nz,
                'cell_size_x_m':dx,'cell_size_y_m':10,'depth_step_m':dz,'top_elevation_m':top,'bottom_elevation_m':top-nz*dz},
            'mineral_zones':list(zones),'prospective_areas':list(prospects)}


def zone(cells, *, mineral='copper', volume=None, ore=None, component=None):
    rule=next(r for r in CATALOG['minerals'] if r['id']==mineral)
    return {'zone_id':'Z','mineral_id':mineral,'analyte':rule['mineral'],'unit':rule['grade']['unit'],'name':rule['name'],
            'cells':cells,'resources':{'volume_m3':volume,'ore_mass_t':ore,'component_mass_t':component}}


class EvaluationTests(unittest.TestCase):
    def test_exact_overlap_with_different_grid_and_elevation_includes_unsurveyed_depth(self):
        truth=truth_for(2,{0:[{'from_depth_m':-5,'to_depth_m':5}]},surface=5)
        model=model_for(truth,nx=1,nz=3,top=0,dz=5,zones=[zone([[0,2],[1,1],[2,3]],volume=3000,ore=6000,component=60)])
        result=evaluate_map(truth,model,CATALOG);m=result['minerals'][0];first=m['stages']['observed'];full=m['stages']['all']
        self.assertAlmostEqual(first['truth_m3'],1000);self.assertAlmostEqual(first['predicted_m3'],1000)
        self.assertAlmostEqual(first['tp_m3'],500);self.assertAlmostEqual(first['precision'],.5);self.assertAlmostEqual(first['recall'],.5)
        self.assertAlmostEqual(first['f1'],.5);self.assertAlmostEqual(first['iou'],1/3)
        self.assertAlmostEqual(first['recall_within_grid'],1);self.assertAlmostEqual(m['truth_outside_grid_m3'],500)
        self.assertAlmostEqual(full['predicted_m3'],3000);self.assertAlmostEqual(full['tp_m3'],500)
        self.assertAlmostEqual(full['fp_m3'],2500);self.assertAlmostEqual(full['fn_m3'],500)
        self.assertEqual(m['resource_errors']['ore_mass_t']['truth'],2000)
        self.assertEqual(m['resource_errors']['component_mass_t']['truth'],20)
        self.assertEqual(m['resource_errors']['volume_m3']['relative_error_pct'],200)
        self.assertEqual(m['individual_status']['3']['precision'],0)

    def test_fractional_horizontal_grid_overlap_not_nearest_cell(self):
        truth=truth_for(2,{0:[{'from_depth_m':0,'to_depth_m':10}]})
        model=model_for(truth,nx=3,zones=[zone([[1,2]])])
        r=evaluate_map(truth,model,CATALOG)['stages']['all']
        self.assertAlmostEqual(r['truth_m3'],1000)
        self.assertAlmostEqual(r['predicted_m3'],2000/3)
        self.assertAlmostEqual(r['tp_m3'],1000/3)
        self.assertAlmostEqual(r['precision'],.5)

    def test_overlapping_same_mineral_is_unioned_and_true_mass_uses_layer_density(self):
        truth=truth_for(1,{0:[{'from_depth_m':0,'to_depth_m':6},{'deposit_id':'D2','from_depth_m':4,'to_depth_m':10,'average_grade':2}]})
        truth['cells'][0]['intervals']=[{'from_depth_m':0,'to_depth_m':5,'properties':{'density_g_cm3':2}},
                                           {'from_depth_m':5,'to_depth_m':20,'properties':{'density_g_cm3':4}}]
        model=model_for(truth,zones=[zone([[0,2]],volume=1000,ore=3000,component=58)])
        a=evaluate_map(truth,model,CATALOG)['minerals'][0]
        self.assertEqual(a['stages']['all']['truth_m3'],1000)
        self.assertEqual(a['resource_errors']['ore_mass_t']['truth'],3000)
        # [0,4]:8 t; [4,5]:6 t; [5,6]:12 t; [6,10]:32 t.
        self.assertAlmostEqual(a['resource_errors']['component_mass_t']['truth'],58)
        self.assertEqual(a['stages']['all']['iou'],1)

    def test_metrics_do_not_reward_empty_or_wrong_mineral_predictions(self):
        truth=truth_for(1,{0:[{'from_depth_m':0,'to_depth_m':10}]})
        model=model_for(truth,zones=[zone([[0,2]],mineral='iron',volume=1000,ore=2000,component=10)])
        result=evaluate_map(truth,model,CATALOG);m={x['mineral_id']:x for x in result['minerals']}
        self.assertEqual(result['stages']['all']['tp_m3'],0)
        self.assertEqual(result['stages']['all']['f1'],0)
        self.assertIsNone(m['copper']['stages']['all']['precision']);self.assertEqual(m['copper']['stages']['all']['recall'],0)
        self.assertEqual(m['copper']['resource_errors']['ore_mass_t']['relative_error_pct'],-100)
        self.assertIsNone(m['iron']['resource_errors']['ore_mass_t']['relative_error_pct'])
        self.assertEqual(result['mineral_type_detection']['matching_count'],0)
        self.assertIsNone(overlap_metrics(0,0,0)['f1']);self.assertIsNone(overlap_metrics(0,0,0)['iou'])
        self.assertEqual(resource_error(0,3)['signed_error'],3)
        self.assertIsNone(resource_error(None,3)['signed_error'])

    def test_unknown_density_preserved_not_assigned_zero_mass(self):
        truth=truth_for(1,{0:[{'from_depth_m':0,'to_depth_m':10}]});truth['cells'][0]['intervals'][0]['properties']={}
        result=evaluate_map(truth,model_for(truth,zones=[zone([[0,2]])]),CATALOG)['minerals'][0]
        self.assertEqual(result['resource_errors']['volume_m3']['truth'],1000)
        self.assertIsNone(result['resource_errors']['ore_mass_t']['truth'])
        self.assertIsNone(result['resource_errors']['ore_mass_t']['predicted'])
        self.assertIsNone(result['resource_errors']['component_mass_t']['signed_error'])

    def test_prospective_evaluation_uses_2d_remaining_projection_without_mineral_identity(self):
        truth=truth_for(3,{0:[{'from_depth_m':0,'to_depth_m':10}],1:[{'from_depth_m':10,'to_depth_m':20}]})
        model=model_for(truth,zones=[zone([[0,2]])],prospects=[{'surface_cells':[1,2]}])
        r=evaluate_map(truth,model,CATALOG);p=r['prospective_areas'];m=p['metrics']
        self.assertEqual(p['truth_projection_m2'],200);self.assertEqual(p['truth_projection_already_in_known_columns_m2'],100)
        self.assertEqual(m['truth_m2'],100);self.assertEqual(m['predicted_m2'],200);self.assertEqual(m['tp_m2'],100)
        self.assertEqual(m['precision'],.5);self.assertEqual(m['recall'],1)
        self.assertEqual(r['stages']['all']['predicted_m3'],1000)

    def test_invalid_grid_duplicate_cells_and_wrong_datum_rejected(self):
        truth=truth_for(1,{0:[{'from_depth_m':0,'to_depth_m':10}]})
        model=model_for(truth,zones=[zone([[0,2],[0,3]])])
        with self.assertRaises(ValueError):evaluate_map(truth,model,CATALOG)
        model=model_for(truth,zones=[zone([[0,2]])]);model['dimensions']['width_m']=12
        with self.assertRaises(ValueError):evaluate_map(truth,model,CATALOG)
        model=model_for(truth);model['vertical_reference']='local_depth'
        with self.assertRaises(ValueError):evaluate_map(truth,model,CATALOG)

    def test_pipeline_does_not_modify_truth_or_recognition_and_reports_are_valid(self):
        truth=small_map();obs=generate_observations(truth,campaign_config(),seed=1)
        reconstruction=recognize_deposits(obs,CATALOG)['reconstructed_map']
        original_truth=deepcopy(truth);original_model=deepcopy(reconstruction)
        result=evaluate_map(truth,reconstruction,CATALOG)
        self.assertEqual(truth,original_truth);self.assertEqual(reconstruction,original_model)
        self.assertEqual(result,evaluate_map(truth,reconstruction,CATALOG))
        summary=summarize_runs([result,result]);self.assertEqual(summary['run_count'],2)
        self.assertAlmostEqual(summary['stages']['all']['pooled']['f1'],result['stages']['all']['f1'])
        self.assertEqual(summary['stages']['all']['across_maps']['f1']['std'],0)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);failure={'map_seed':22,'observation_seed':10,'stage':'observations','error':'example'}
            summary=write_reports([result],path,failures=[failure]);self.assertEqual(summary['failed_run_count'],1)
            self.assertEqual(json.loads((path/'evaluation.json').read_text())['failures'],[failure])
            with (path/'metrics_by_mineral.csv').open(encoding='utf-8-sig') as f:
                rows=list(csv.DictReader(f));self.assertEqual(len(rows),3*len(result['minerals']))
            self.assertIn('Незавершённые эксперименты',(path/'quality_report.md').read_text())
            summary=write_reports([],path,failures=[failure]);self.assertEqual(summary['run_count'],0)
            self.assertIn('Нет завершённых запусков',(path/'quality_report.md').read_text())


if __name__=='__main__':unittest.main()
