"""Partial-block resource estimates are local, bounded, and uncertainty-aware."""
import json
import unittest
from copy import deepcopy

from test_observations import ROOT,small_map,campaign_config
from geo_map.observations.observations import generate_observations
from geo_map.recognition.recognition import recognize_deposits
from geo_map.recognition.resource_estimates import (load_resource_settings,estimate_zone_resources,estimate_partial_zone_resources,
    summarize_resources,estimate_local_density,grade_scenarios)
from geo_map.evaluation.evaluation import evaluate_map


class ResourceAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.settings=load_resource_settings()
        self.catalog=json.loads((ROOT/'config/minerals.json').read_text())

    def partial(self, missing=False):
        full=estimate_zone_resources(cells=[0,1],observed_count=1,cell_volume_m3=1000,
            grades_by_cell={0:10,1:20},density_evidence_by_cell={0:(2,1)},reference_density_by_cell={},grade_unit='% Cu')
        density={0:{'values':{'lower':1.8,'base':2.,'upper':2.2},'source':'measured_core'},
                 1:None if missing else {'values':{'lower':3.6,'base':4.,'upper':4.4},'source':'interpolated_core'}}
        return estimate_partial_zone_resources(cells=[0,1],cell_volume_m3=1000,status_by_cell={0:2,1:1},
            grades_by_cell={0:10,1:20},grade_spread_by_cell={},fill_evidence_by_cell={0:1,1:.5},
            density_by_cell=density,underground_fraction_by_cell={0:1,1:1},grade_unit='% Cu',full_block_reference=full,settings=self.settings)

    def test_mass_is_integral_of_local_density_and_grade_not_zone_average(self):
        r=self.partial();self.assertEqual(r['block_volume_m3'],2000)
        self.assertAlmostEqual(r['volume_m3'],1400)
        self.assertAlmostEqual(r['ore_mass_t'],3700)
        self.assertAlmostEqual(r['component_mass_t'],550)
        self.assertAlmostEqual(r['average_grade'],100*550/3700)
        self.assertAlmostEqual(r['density_t_m3'],3700/1400)
        self.assertEqual(r['density_source'],'mixed_local')
        self.assertEqual(r['full_block_reference']['volume_m3'],2000)
        self.assertTrue(all(0<=v<=1 for b in r['block_estimates'] for v in b['fill_fraction'].values()))
        for key in ('volume_m3','ore_mass_t','component_mass_t'):
            a=[r['scenarios'][name][key] for name in ('lower','base','upper')];self.assertEqual(a,sorted(a))
            self.assertAlmostEqual(r[key],a[1])

    def test_aggregate_scenarios_preserve_unknown_mass(self):
        good=self.partial();unknown=self.partial(missing=True)
        self.assertIsNone(unknown['ore_mass_t']);self.assertIsNone(unknown['component_mass_t']);self.assertLess(unknown['density_coverage_fraction'],1)
        aggregate=summarize_resources([good,unknown]);self.assertIsNone(aggregate['ore_mass_t']);self.assertEqual(aggregate['block_volume_m3'],4000)
        self.assertAlmostEqual(aggregate['volume_m3'],2800)
        self.assertIsNone(aggregate['scenarios']['upper']['component_mass_t'])
        for name in ('lower','base','upper'):
            self.assertAlmostEqual(aggregate['scenarios'][name]['volume_m3'],good['scenarios'][name]['volume_m3']+unknown['scenarios'][name]['volume_m3'])

    def test_density_variability_and_grade_physical_bounds(self):
        d=estimate_local_density([(2.,.01,1.),(4.,.01,1.)],'measured_core',self.settings)
        self.assertAlmostEqual(d['values']['base'],3)
        self.assertLess(d['values']['lower'],2);self.assertGreater(d['values']['upper'],4)
        grade=grade_scenarios(95,0,3,'% Cu',self.settings)
        self.assertEqual(grade['upper'],100);self.assertLess(grade['lower'],95)
        invalid=deepcopy(self.settings);invalid['fill_factors']['observed']=[.8,.1,1]
        with self.assertRaises(ValueError):load_resource_settings(invalid)

    def test_projection_uses_distinct_local_core_densities_and_grade(self):
        observations=generate_observations(small_map(),campaign_config(),seed=1)
        for row in observations['tables']['borehole_assays']:
            row.update(result_qualifier=None,result_value=(.6 if row['from_m']<10 else 1.2) if row['hole_id']=='BH-001' and row['from_m']<20 else 0.)
        for row in observations['tables']['downhole_properties']:
            row.update(density_g_cm3=2. if row['from_m']<10 else 4.,qc_flag='pass')
        result=recognize_deposits(observations,self.catalog)['reconstructed_map']
        blocks=[b for z in result['mineral_zones'] for b in z['resources']['block_estimates'] if b['support']==2]
        self.assertEqual(len(blocks),2)
        self.assertEqual({round(b['density_t_m3']['base'],4) for b in blocks},{2.,4.})
        self.assertEqual({round(b['grade']['base'],4) for b in blocks},{.6,1.2})
        self.assertTrue(all(b['density_source']=='measured_core' for b in blocks))

    def test_mixed_positive_and_negative_path_reduces_fill_without_removing_intersection(self):
        observations=generate_observations(small_map(),campaign_config(),seed=1)
        for row in observations['tables']['borehole_assays']:
            row.update(result_qualifier=None,result_value=.6 if row['hole_id']=='BH-001' and row['from_m']<5 else 0.,qc_flag='pass')
        model=recognize_deposits(observations,self.catalog)['reconstructed_map']
        block=model['mineral_zones'][0]['resources']['block_estimates'][0]
        self.assertEqual(block['support'],2)
        self.assertAlmostEqual(block['fill_basis']['weighted_positive_fraction'],.5)
        self.assertAlmostEqual(block['fill_fraction']['base'],.475)
        self.assertLess(block['fill_fraction']['upper'],1)
        # Changing fill assumptions does not change the recognition mask.
        cfg=deepcopy(self.settings);cfg['fill_factors']['observed']=[.1,.2,.3]
        changed=recognize_deposits(observations,self.catalog,resource_settings=cfg)['reconstructed_map']
        self.assertEqual([z['cells'] for z in model['mineral_zones']],[z['cells'] for z in changed['mineral_zones']])
        self.assertLess(changed['mineral_zones'][0]['resources']['volume_m3'],model['mineral_zones'][0]['resources']['volume_m3'])
        eval_result=evaluate_map(small_map(),model,self.catalog)['minerals'][0]
        self.assertAlmostEqual(eval_result['stages']['all']['predicted_m3'],model['mineral_zones'][0]['resources']['block_volume_m3'])
        self.assertAlmostEqual(eval_result['resource_errors']['volume_m3']['predicted'],model['mineral_zones'][0]['resources']['volume_m3'])
        self.assertAlmostEqual(eval_result['detected_resource_errors']['volume_m3']['truth'],eval_result['stages']['all']['tp_m3'])


if __name__=='__main__':unittest.main()
