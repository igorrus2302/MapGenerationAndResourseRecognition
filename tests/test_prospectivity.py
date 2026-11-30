"""Prospective footprints must never become measured deposits or reserves."""
import json
import unittest
from copy import deepcopy

from test_observations import ROOT, small_map, campaign_config
from geo_map.observations.observations import generate_observations
from geo_map.recognition.recognition import recognize_deposits


class ProspectivityTests(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads((ROOT/'config/minerals.json').read_text())
        self.bundle = generate_observations(small_map(), campaign_config(), seed=1)
        self.bundle['campaign'].update(width_m=200, height_m=100)
        self.tables = self.bundle['tables']
        for name in self.tables:
            self.tables[name] = []
        self.points = [(12.5,12.5),(37.5,12.5),(62.5,12.5),(87.5,12.5),
                       (112.5,37.5),(137.5,12.5),(162.5,12.5),(187.5,12.5)]

    def result(self):
        from geo_map.recognition.evidence_assessment import load_settings
        settings=deepcopy(load_settings())
        settings['prospect_fusion']['mode']='legacy'
        return recognize_deposits(self.bundle,self.catalog,assessment_settings=settings)['reconstructed_map']

    def survey(self, method, anomaly=4):
        magnetic = method=='magnetic'
        field = 'magnetic_anomaly_nt' if magnetic else 'gamma_count_rate_cps'
        sigma = 'magnetic_sigma_nt' if magnetic else 'gamma_sigma_cps'
        self.tables[method+'_observations'] = [
            {'observation_id':f'{method}-{i}', 'x_m':x,'y_m':y,'surface_elevation_m':0,
             field:60 if i==anomaly else 10,sigma:.2} for i,(x,y) in enumerate(self.points)]

    def soil(self, anomaly=4):
        self.tables['surface_geochemistry'] = [
            {'sample_id':f'S-{i}', 'x_m':x,'y_m':y,'analyte':'Cu','unit':'% Cu',
             'result_qualifier':None, 'result_value':.03 if i==anomaly else .002,
             'detection_limit':.0005} for i,(x,y) in enumerate(self.points)]

    def well(self, x=112.5,y=37.5, dip=-90):
        self.tables['borehole_collars'] = [{'hole_id':'BH-1','x_m':x,'y_m':y,
            'azimuth_deg':90,'dip_deg':dip, 'collar_elevation_m':0,'total_depth_m':80}]

    def log(self, method, anomaly=2):
        magnetic = method=='magnetic'
        field = 'magnetic_susceptibility_si' if magnetic else 'gamma_count_rate_cps'
        sigma = 'magnetic_sigma_si' if magnetic else 'gamma_sigma_cps'
        low,high = (.001,.01) if magnetic else (10.,60.)
        self.tables['downhole_'+method] = [
            {'measurement_id':f'{method}-LOG-{i}','hole_id':'BH-1','from_m':i*5,'to_m':(i+1)*5,
             field:high if i==anomaly else low,sigma:.00005 if magnetic else .2} for i in range(16)]

    def test_coincident_surface_signals_create_unbored_footprint_not_deposit(self):
        self.survey('magnetic'); self.soil()
        original = deepcopy(self.bundle)
        model = self.result()
        self.assertEqual(self.bundle, original)
        self.assertEqual(model['mineral_zones'], [])
        self.assertEqual(model['mineral_deposit_estimates'], [])
        self.assertEqual(model['summary']['estimated_deposit_count'],0)
        self.assertEqual(model['summary']['prospective_area_count'], 1)
        area=model['prospective_areas'][0]
        self.assertEqual(area['families'],['geochemistry','magnetic'])
        self.assertEqual(area['max_coincident_families'],2)
        self.assertEqual(area['undrilled_surface_cell_count'],len(area['surface_cells']))
        self.assertIn('S-4',{e['observation_id'] for e in area['evidence']})
        self.assertEqual(area['observed_analytes'],['Cu'])
        self.assertNotIn('resources',area); self.assertNotIn('mineral_id',area)
        self.assertNotIn('depth_m',area)
        self.assertEqual(model,self.result())

    def test_weighted_index_uses_distinct_compatible_families(self):
        self.survey('magnetic');self.soil()
        first=self.result()['prospective_areas'][0]['assessment']
        self.survey('gamma')
        scored=self.result()['prospective_areas'][0]['assessment']
        self.assertGreater(scored['score'],first['score'])
        self.assertEqual(scored['independent_support_families'],3)
        self.assertEqual(len({p['family'] for p in scored['components']}),len(scored['components']))
        self.assertAlmostEqual(scored['score'],sum(p['points'] for p in scored['components']),places=1)
        self.assertTrue(all(p['points']<=p['weight'] for p in scored['components']))

    def test_no_single_family_or_distant_anomalies(self):
        self.survey('magnetic'); self.soil(anomaly=0)
        self.assertEqual(self.result()['prospective_areas'],[])
        self.soil(anomaly=4)
        self.tables['surface_geochemistry'][4]['qc_flag']='fail'
        self.assertEqual(self.result()['prospective_areas'],[])

    def test_surface_and_log_same_property_are_not_two_families(self):
        self.well(); self.survey('gamma'); self.log('gamma')
        self.assertEqual(self.result()['prospective_areas'],[])
        self.log('magnetic')
        areas=self.result()['prospective_areas']
        self.assertTrue(areas)
        self.assertTrue(all(a['max_coincident_families']==2 for a in areas))
        self.assertTrue(any(a['undrilled_surface_cell_count']>0 for a in areas))

    def test_logs_far_apart_in_same_well_do_not_corroborate(self):
        self.well();self.log('gamma',anomaly=1);self.log('magnetic',anomaly=13)
        self.assertEqual(self.result()['prospective_areas'],[])
        self.log('magnetic',anomaly=1)
        self.assertTrue(self.result()['prospective_areas'])

    def test_inclined_log_uses_observed_trajectory_not_collar(self):
        self.well(x=35,y=37.5,dip=-30)
        self.log('gamma',anomaly=15);self.log('magnetic',anomaly=15)
        areas=self.result()['prospective_areas']
        self.assertTrue(areas)
        self.assertTrue(all(e['x_m']>90 for a in areas for e in a['evidence']))
        self.assertTrue(all(a['center_xy_m'][0]>70 for a in areas))

    def test_observed_compatible_geology_supports_soil_without_burial_inference(self):
        self.soil(); self.tables['outcrop_observations']=[{'observation_id':'O-1',
            'x_m':112.5,'y_m':37.5,'surface_elevation_m':0,'observed_rock_id':'granite'}]
        self.assertEqual(self.result()['prospective_areas'][0]['families'],['geochemistry','geology'])
        self.tables['outcrop_observations'][0]['observed_rock_id']='limestone'
        self.assertEqual(self.result()['prospective_areas'],[])

    def test_footprints_do_not_overlap_known_ore_columns_or_change_resources(self):
        self.well();self.survey('magnetic');self.tables['borehole_assays']=[
            {'hole_id':'BH-1','sample_id':'BH-S','from_m':5,'to_m':10,'analyte':'Cu',
             'unit':'% Cu','result_value':.5,'result_qualifier':None}]
        baseline = self.result()
        self.soil()
        model = self.result();dims=model['dimensions'];plane=dims['width_cells']*dims['height_cells']
        known={i%plane for z in model['mineral_zones'] for i,_ in z['cells']}
        prospective={i for a in model['prospective_areas'] for i in a['surface_cells']}
        self.assertTrue(known); self.assertTrue(prospective)
        self.assertFalse(known & prospective)
        self.assertEqual(baseline['mineral_deposit_estimates'], model['mineral_deposit_estimates'])


if __name__=='__main__':
    unittest.main()
