"""Weighted assessment must preserve measured results and bound hypothetical ones."""
import json
import unittest
from copy import deepcopy

from test_observations import ROOT, campaign_config, small_map
from geo_map.recognition.evidence_assessment import EvidenceAssessment, load_settings, zone_assessment
from geo_map.observations.observations import generate_observations
from geo_map.recognition.recognition import recognize_deposits


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.catalog=json.loads((ROOT/'config/minerals.json').read_text())
        self.rocks=json.loads((ROOT/'config/rocks.json').read_text())
        self.bundle=generate_observations(small_map(),campaign_config(),seed=1)
        self.tables=self.bundle['tables']
        self.bundle['campaign'].update(width_m=200,height_m=100)
        first,second=self.tables['borehole_collars']
        first.update(x_m=55,y_m=50);second.update(x_m=105,y_m=50)
        for log in self.tables['borehole_lithology']:
            log.update(observed_rock_id='granite',confidence='high')
        for row in self.tables['borehole_assays']:
            row.update(result_qualifier=None,result_value=.6 if row['hole_id']=='BH-001' and row['from_m']<10 else 0.,qc_flag='pass')
        for row in self.tables['downhole_properties']:
            row.update(density_g_cm3=2.7,porosity_percent=1.,qc_flag='pass')

    def result(self, settings=None):
        return recognize_deposits(self.bundle,self.catalog,rock_catalog=self.rocks,assessment_settings=settings)

    def target(self):
        return next(t for t in self.result()['targets'] if t['kind']=='mineralized_interval')

    def test_weights_and_formula_are_explainable_and_reproducible(self):
        result=self.result();target=result['targets'][0];a=target['assessment'];cfg=result['assessment_settings']
        self.assertEqual(sum(cfg['target_weights'].values()),100)
        self.assertEqual(len({p['family'] for p in a['components']}),len(a['components']))
        self.assertTrue(all(0<=p['points']<=p['weight'] for p in a['components']))
        self.assertAlmostEqual(a['score'],min(100,max(0,100*a['support_points']/a['applicable_weight']-a['penalty_points'])),places=1)
        self.assertEqual(result,self.result())
        self.assertEqual(a['interpretation'],'heuristic_index_not_probability')
        self.assertTrue(a['forecast_allowed'])
        self.assertGreater(result['reconstructed_map']['summary']['forecast_mineral_cells'],0)

    def test_quality_warning_blocks_hypothesis_but_not_positive_assays(self):
        confirmed=self.result();prior=confirmed['targets'][0]['assessment']
        for row in self.tables['borehole_assays']:
            if row['hole_id']=='BH-001':row['qc_flag']='warning'
        result=self.result();a=result['targets'][0]['assessment'];old=confirmed['reconstructed_map']['summary'];new=result['reconstructed_map']['summary']
        self.assertLess(a['assay_quality'],prior['assay_quality']);self.assertLess(a['score'],prior['score'])
        self.assertFalse(a['forecast_allowed']);self.assertEqual(new['forecast_mineral_cells'],0)
        self.assertEqual(new['observed_mineral_cells'],old['observed_mineral_cells'])
        self.assertEqual(result['targets'][0]['qc_warning_sample_ids'],result['targets'][0]['sample_ids'])

    def test_warning_only_second_path_cannot_independently_justify_interpolation(self):
        for row in self.tables['borehole_assays']:
            row['result_value']=.6 if row['from_m']<10 else 0.
        first,second=self.tables['borehole_collars'];first['x_m']=50;second['x_m']=80
        settings=deepcopy(load_settings());settings['minimum_forecast_score']=100
        baseline=self.result(settings)['reconstructed_map']['summary']
        self.assertGreater(baseline['interpolated_mineral_cells'],0)
        for row in self.tables['borehole_assays']:
            if row['hole_id']=='BH-002':row['qc_flag']='warning'
        new=self.result(settings)['reconstructed_map']['summary']
        self.assertEqual(new['observed_mineral_cells'],baseline['observed_mineral_cells'])
        self.assertEqual(new['interpolated_mineral_cells'],0)

    def test_duplicate_control_quality_overrides_unchecked_and_failure_excludes(self):
        row=self.tables['borehole_assays'][0];row['qc_flag']='not_checked'
        without=self.target()['assessment']['assay_quality']
        control={'qc_type':'duplicate','parent_sample_id':row['sample_id'],'analyte':row['analyte'],'unit':row['unit'],'qc_flag':'pass'}
        self.tables['quality_control']=[control]
        self.assertGreater(self.target()['assessment']['assay_quality'],without)
        self.tables['quality_control'].append({**control,'qc_flag':'warning'})
        self.assertLess(self.target()['assessment']['assay_quality'],without)
        self.tables['quality_control'].append({**control,'qc_flag':'fail'})
        self.assertNotIn(row['sample_id'],self.target()['sample_ids'])

    def test_conflict_is_different_from_missing_measurements(self):
        good=self.target()['assessment']
        properties=deepcopy(self.tables['downhole_properties']);self.tables['downhole_properties']=[]
        missing=self.target()['assessment']
        self.assertLess(missing['coverage_score'],good['coverage_score']);self.assertFalse(missing['conflicts'])
        self.tables['downhole_properties']=properties
        for row in properties:row['density_g_cm3']=20.
        conflict=self.target()['assessment']
        self.assertGreater(conflict['coverage_score'],missing['coverage_score'])
        self.assertTrue(any(c['kind']=='incompatible_core' for c in conflict['conflicts']))
        self.assertLess(conflict['score'],missing['score']);self.assertFalse(conflict['forecast_allowed'])
        self.assertGreater(self.result()['reconstructed_map']['summary']['observed_mineral_cells'],0)

    def test_independent_families_do_not_double_count_correlated_measurements(self):
        settings=load_settings()
        t=deepcopy(self.target());t['mineral_id']='iron';t['source']='borehole'
        t['supporting_signals']=['host_rock','geophysics_magnetic','downhole_magnetic_anomaly']
        t['geophysical_evidence']={'method':'magnetic'}
        t['downhole_magnetic_evidence']={'measurement_ids':['M1']}
        self.tables['downhole_magnetic']=[{'hole_id':t['site_id'],'measurement_id':'M1','from_m':t['from_m'],'to_m':t['to_m'],'magnetic_susceptibility_si':.01}]
        assess=EvidenceAssessment(self.bundle, {r['id']:r for r in self.catalog['minerals']},settings,{},30,{})
        def magnetic(target):return next(c for c in assess.assess(target)['components'] if c['family']=='magnetic')
        both=magnetic(t);t['supporting_signals'].remove('geophysics_magnetic')
        self.assertEqual(both['points'],magnetic(t)['points']);self.assertEqual(both['points'],settings['target_weights']['magnetic'])

    def test_separate_spatial_score_penalizes_hypothesis_and_rewards_independent_sites(self):
        t=self.target();cfg=load_settings()
        local=zone_assessment([t],2,0,0,0,cfg)
        inferred=zone_assessment([t],2,0,20,0,cfg)
        second={**t,'site_id':'other'}
        multi=zone_assessment([t,second],4,2,0,0,cfg)
        mixed=zone_assessment([t],2,0,0,1,cfg)
        self.assertEqual(local['occurrence_score'],inferred['occurrence_score'])
        self.assertLess(inferred['spatial_score'],local['spatial_score']);self.assertLess(inferred['score'],local['score'])
        self.assertGreater(multi['spatial_score'],local['spatial_score']);self.assertLess(mixed['spatial_score'],local['spatial_score'])

    def test_configuration_changes_extrapolation_not_direct_measurements(self):
        before=self.result()['reconstructed_map']['summary'];settings=deepcopy(load_settings());settings['minimum_forecast_score']=100
        after=self.result(settings)['reconstructed_map']['summary']
        self.assertEqual(before['observed_mineral_cells'],after['observed_mineral_cells']);self.assertEqual(after['forecast_mineral_cells'],0)
        invalid=deepcopy(settings);invalid['target_weights']['assay']+=1
        with self.assertRaises(ValueError):self.result(invalid)


if __name__=='__main__':unittest.main()
