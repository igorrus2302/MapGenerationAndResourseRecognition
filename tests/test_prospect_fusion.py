"""New hypotheses never fabricate confirmed ore or mineral resources."""
from copy import deepcopy
import unittest

import test_prospectivity
from geo_map.recognition.evidence_assessment import fusion_assessment, load_settings
from geo_map.recognition.prospect_fusion import _signal_rows
from geo_map.recognition.recognition import recognize_deposits


class FusionTests(unittest.TestCase):
    def setUp(self):
        fixture=test_prospectivity.ProspectivityTests()
        fixture.setUp()
        self.f=fixture
        self.settings=deepcopy(load_settings())
        self.settings['prospect_fusion']['mode']='fusion'

    def run_model(self):
        return recognize_deposits(self.f.bundle,self.f.catalog,assessment_settings=self.settings)['reconstructed_map']

    def test_continuous_residual_and_local_background(self):
        rows=[{'observation_id':str(i),'x_m':i*10,'y_m':0,'v':2. if i==4 else 1.}
              for i in range(9)]
        result=_signal_rows(rows,'v',relative_floor=.1)
        self.assertEqual(result[4]['local_background'],1.)
        self.assertGreater(result[4]['strength'],0)
        self.assertEqual(result[0]['strength'],0.)
        self.assertEqual(_signal_rows(rows[:2],'v'),[])

    def test_missing_neutral_support_and_contradiction(self):
        a=fusion_assessment([{'family':'a','weight':25,'support':None},
                             {'family':'b','weight':25,'support':0.},
                             {'family':'c','weight':25,'support':1.},
                             {'family':'d','weight':25,'support':0.,'contradiction':1.}])
        self.assertEqual([p['status'] for p in a['components']],['missing','neutral','supporting','contradicting'])
        self.assertEqual(a['coverage_score'],75)
        self.assertEqual(a['score'],0)

    def test_surface_scores_include_missing_and_remain_unconfirmed(self):
        empty=self.run_model();self.assertTrue(all(s is None for f in empty['prospect_fusion']['surface_fields'] for s in f['scores']))
        self.f.soil()
        self.f.tables['outcrop_observations']=[{'observation_id':'O-1','x_m':112.5,'y_m':37.5,
             'surface_elevation_m':0,'observed_rock_id':'granite','confidence':'high'}]
        before=deepcopy(self.f.bundle);result=self.run_model()
        self.assertEqual(before,self.f.bundle)
        self.assertTrue(result['prospective_areas'])
        self.assertTrue(any(a['hypothesis']['mineral_id']=='copper' for a in result['prospective_areas']))
        self.assertFalse(result['mineral_zones'])
        self.assertFalse(result['mineral_deposit_estimates'])
        self.assertEqual(result,self.run_model())
        self.assertEqual(len({i for a in result['prospective_areas'] for i in a['surface_cells']}),
                         result['summary']['prospective_surface_cell_count'])
        self.assertTrue(all('depth_m' not in a and 'resources' not in a for a in result['prospective_areas']))

    def test_weak_continuous_signal_is_not_discarded_by_binary_threshold(self):
        self.f.soil()
        self.f.tables['surface_geochemistry'][4]['result_value']=.0024
        self.f.tables['outcrop_observations']=[{'observation_id':'O-1','x_m':112.5,'y_m':37.5,
             'surface_elevation_m':0,'observed_rock_id':'granite','confidence':'high'}]
        result=recognize_deposits(self.f.bundle,self.f.catalog,assessment_settings=self.settings)
        self.assertEqual(result['summary']['soil_anomalies'],0)
        self.assertTrue(result['reconstructed_map']['prospective_areas'])
        self.assertFalse(result['reconstructed_map']['mineral_zones'])

    def test_failed_samples_not_used(self):
        self.f.soil()
        self.f.tables['surface_geochemistry'][4]['qc_flag']='fail'
        model=self.run_model()
        self.assertFalse(model['prospective_areas'])

    def test_subsurface_hypothesis_requires_colocated_geology(self):
        self.f.well(dip=-60)
        rule=next(r for r in self.f.catalog['minerals'] if r['id']=='copper')
        self.f.tables['borehole_assays']=[{'hole_id':'BH-1','sample_id':'weak','from_m':20,'to_m':25,
              'analyte':'Cu','unit':'% Cu','result_value':rule['grade']['display_threshold']*.9,
              'result_qualifier':None,'qc_flag':'pass'}]
        self.f.tables['borehole_lithology']=[{'hole_id':'BH-1','observation_id':'L-1','from_m':20,'to_m':25,
                 'observed_rock_id':'granite','confidence':'high'}]
        model=self.run_model()
        hypotheses=model['prospect_fusion']['subsurface_hypotheses']
        self.assertTrue(hypotheses)
        self.assertTrue(all(h['from_m']==20 and h['to_m']==25 and h['sample_id']=='weak' for h in hypotheses))
        self.assertFalse(model['mineral_zones'])
        self.assertFalse(model['mineral_deposit_estimates'])
        self.f.tables['borehole_lithology'][0].update(from_m=65,to_m=70)
        self.assertFalse(self.run_model()['prospect_fusion']['subsurface_hypotheses'])

    def test_each_configured_profile_uses_its_own_analyte_and_host(self):
        from geo_map.recognition.prospect_profiles import ORDINARY_COMPONENTS
        self.f.well(dip=-60)
        profiles=self.settings['prospect_fusion']['profiles']
        self.assertEqual(set(profiles),set(ORDINARY_COMPONENTS))
        for mid in profiles:
            with self.subTest(mineral=mid):
                rule=next(r for r in self.f.catalog['minerals'] if r['id']==mid)
                self.f.tables['borehole_assays']=[{'hole_id':'BH-1','sample_id':'weak','from_m':20,'to_m':25,
                    'analyte':rule['mineral'],'unit':rule['grade']['unit'],'result_value':rule['grade']['display_threshold']*.9,
                    'result_qualifier':'eq','qc_flag':'pass'}]
                self.f.tables['borehole_lithology']=[{'hole_id':'BH-1','observation_id':'L-1','from_m':20,'to_m':25,
                    'observed_rock_id':rule['geological_model']['host_rock_ids'][0],'confidence':'high'}]
                model=self.run_model(); hypotheses=model['prospect_fusion']['subsurface_hypotheses']
                self.assertTrue(any(h['mineral_id']==mid for h in hypotheses))
                self.assertFalse(model['mineral_zones'])
                self.assertFalse(model['mineral_deposit_estimates'])
                self.assertTrue(all(h['mineral_id']==mid for h in hypotheses))

    def test_new_surface_profile_requires_data_in_its_own_units_and_geology(self):
        rule=next(r for r in self.f.catalog['minerals'] if r['id']=='manganese')
        self.f.soil()
        for row in self.f.tables['surface_geochemistry']:
            row.update(analyte=rule['mineral'],unit=rule['grade']['unit'])
        self.f.tables['outcrop_observations']=[{'observation_id':'O-1','x_m':112.5,'y_m':37.5,
            'surface_elevation_m':0,'observed_rock_id':rule['geological_model']['host_rock_ids'][0],'confidence':'high'}]
        model=self.run_model()
        self.assertTrue(any(a['hypothesis']['mineral_id']=='manganese' for a in model['prospective_areas']))
        self.assertFalse(model['mineral_zones'])
        self.f.tables['outcrop_observations']=[]
        self.assertFalse(self.run_model()['prospective_areas'])

    def test_invalid_profiles_are_rejected(self):
        self.settings['prospect_fusion']['profiles']['copper']['surface']['weights']['geology']=100
        with self.assertRaises(ValueError):load_settings(self.settings)

    def test_legacy_profile_configuration_remains_compatible(self):
        self.settings['prospect_fusion'].pop('profiles')
        self.assertEqual(set(self.run_model()['prospect_fusion']['supported_mineral_ids']),{'copper','iron','gold'})

    def test_mode_does_not_change_confirmed_zones(self):
        self.f.well();self.f.soil();self.f.tables['borehole_assays']=[{'hole_id':'BH-1','sample_id':'positive',
            'from_m':5,'to_m':15,'analyte':'Cu','unit':'% Cu','result_value':1.,'result_qualifier':None}]
        new=self.run_model()
        self.settings['prospect_fusion']['mode']='legacy';old=self.run_model()
        self.assertEqual(new['mineral_zones'],old['mineral_zones'])
        self.assertEqual(new['mineral_deposit_estimates'],old['mineral_deposit_estimates'])


if __name__=='__main__':unittest.main()
